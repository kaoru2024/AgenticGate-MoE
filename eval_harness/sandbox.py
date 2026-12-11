"""Isolated execution sandboxes for the eval harness.

Two backends are supported.

* local  - copies the task fixture into '<root>/work' and runs host subprocesses with cwd set to
  that workspace. Default backend, used by every offline test and by the laptop evaluation loop.
* docker - optional hardened backend (docker run --rm --network none --memory 2g --pids-limit 256
  -v <workspace>:/work -w /work <image> ...). Docker is a deploy option, not a harness requirement:
  when the daemon is unreachable the constructor raises SandboxUnavailable with an actionable
  message.

Path safety: every workspace-relative path is validated. Absolute paths (including Windows drive
paths) and '..' components are rejected so a tool call can never escape the copied fixture.

Output safety: captured stdout/stderr is capped at 64 KiB and timeouts kill the whole process tree
(Windows: taskkill /PID <pid> /T /F with proc.kill() as fallback).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT_BYTES = 64 * 1024
DOCKER_DEFAULT_IMAGE = "python:3.12-slim"
_PYTHON_NAMES = frozenset({"python", "python3", "py", "python.exe", "python3.exe"})
_ENV_STRIP = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")


@dataclass
class ExecResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    error_kind: str | None = None


class SandboxUnavailable(RuntimeError):
    """Raised when the requested sandbox backend cannot run on this host."""


class SandboxPathError(ValueError):
    """Raised when a path escapes the sandbox workspace."""


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 2)


def cap_output(text: str) -> str:
    """Truncate captured output to MAX_OUTPUT_BYTES (UTF-8 safe)."""
    if not text:
        return ""
    raw = text.encode("utf-8", "replace")
    if len(raw) <= MAX_OUTPUT_BYTES:
        return text
    kept = raw[:MAX_OUTPUT_BYTES].decode("utf-8", "ignore")
    return kept + f"\n...[truncated {len(raw) - MAX_OUTPUT_BYTES} bytes]"


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Kill a child process and every descendant it spawned."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        return
    if hasattr(os, "killpg"):
        try:
            os.killpg(os.getpgid(proc.pid), 9)
            return
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def docker_daemon_problem() -> str | None:
    """Return a human-readable reason when Docker cannot be used, else None."""
    exe = shutil.which("docker")
    if not exe:
        return "docker CLI not found on PATH"
    try:
        proc = subprocess.run(
            [exe, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"docker info failed: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return cap_output(detail)[:400] or "docker daemon not reachable"
    return None


class Sandbox:
    """A disposable workspace plus an executor bound to it."""

    def __init__(
        self,
        fixture: Path,
        root: Path,
        workspace: Path,
        backend: str = "local",
        image: str = DOCKER_DEFAULT_IMAGE,
        timeout_s: float = 60,
    ) -> None:
        self.fixture = Path(fixture)
        self.root = Path(root)
        self._workspace = Path(workspace)
        self.backend = backend
        self.image = image
        self.timeout_s = float(timeout_s)

    @classmethod
    def create(
        cls,
        fixture: Path,
        root: Path,
        backend: str = "local",
        image: str | None = None,
        timeout_s: int = 60,
    ) -> Sandbox:
        backend = (backend or "local").lower()
        if backend not in {"local", "docker"}:
            raise ValueError(f"unknown sandbox backend: {backend!r}")
        if backend == "docker":
            problem = docker_daemon_problem()
            if problem:
                raise SandboxUnavailable(
                    f"docker sandbox backend unavailable: {problem}. Start Docker Desktop or use backend='local'."
                )
        root_path = Path(root).expanduser().resolve()
        fixture_path = Path(fixture).expanduser().resolve()
        if not fixture_path.exists():
            raise FileNotFoundError(f"sandbox fixture not found: {fixture_path}")
        root_path.mkdir(parents=True, exist_ok=True)
        workspace = root_path / "work"
        if workspace.exists():
            shutil.rmtree(workspace)
        if fixture_path.is_dir():
            shutil.copytree(fixture_path, workspace)
        else:
            workspace.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fixture_path, workspace / fixture_path.name)
        return cls(
            fixture_path,
            root_path,
            workspace,
            backend=backend,
            image=image or DOCKER_DEFAULT_IMAGE,
            timeout_s=timeout_s,
        )

    @property
    def workspace(self) -> Path:
        return self._workspace

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _safe_path(self, path: str) -> Path:
        raw = "" if path is None else str(path)
        raw = raw.strip()
        if not raw:
            raise SandboxPathError("path must not be empty")
        candidate = Path(raw)
        windows_absolute = bool(re.match(r"^[A-Za-z]:[\\/]", raw)) or raw.startswith("\\\\") or raw.startswith("//")
        if candidate.is_absolute() or candidate.drive or windows_absolute:
            raise SandboxPathError(f"absolute paths are not allowed in the sandbox: {raw!r}")
        if ".." in candidate.parts:
            raise SandboxPathError(f"parent traversal ('..') is not allowed in the sandbox: {raw!r}")
        workspace = self.workspace.resolve()
        resolved = (workspace / candidate).resolve()
        if resolved != workspace and workspace not in resolved.parents:
            raise SandboxPathError(f"path escapes the sandbox workspace: {raw!r}")
        return resolved

    def _local_env(self, extra: dict[str, str] | None) -> dict[str, str]:
        env = {key: value for key, value in os.environ.items() if key not in _ENV_STRIP}
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra:
            env.update({str(key): str(value) for key, value in extra.items()})
        return env

    def _python_exe(self) -> str:
        return "python" if self.backend == "docker" else sys.executable

    def _run_local(self, argv: list[str], timeout_s: float, env: dict[str, str]) -> ExecResult:
        started = time.perf_counter()
        kwargs: dict = {
            "cwd": str(self.workspace),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except FileNotFoundError as exc:
            return ExecResult(False, 127, "", f"executable not found: {exc}", _elapsed_ms(started), "exception")
        except OSError as exc:
            return ExecResult(False, 126, "", str(exc), _elapsed_ms(started), "exception")
        try:
            out, err = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_process_tree(proc)
            try:
                out, err = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                out, err = "", ""
            message = f"[timeout] command exceeded {timeout_s}s and was killed"
            stderr = (err or "") + ("\n" if err else "") + message
            code = proc.returncode if proc.returncode is not None else -1
            return ExecResult(False, code, cap_output(out or ""), cap_output(stderr), _elapsed_ms(started), "timeout")
        code = int(proc.returncode or 0)
        return ExecResult(
            code == 0,
            code,
            cap_output(out or ""),
            cap_output(err or ""),
            _elapsed_ms(started),
            None if code == 0 else "non_zero_exit",
        )

    def _run_docker(self, argv: list[str], timeout_s: float, env: dict[str, str]) -> ExecResult:
        name = f"agx-sandbox-{uuid.uuid4().hex[:10]}"
        command = [
            "docker", "run", "--rm", "--name", name, "--network", "none",
            "--memory", "2g", "--pids-limit", "256",
            "-v", f"{self.workspace}:/work", "-w", "/work",
        ]
        for key, value in env.items():
            command.extend(["-e", f"{key}={value}"])
        command.append(self.image)
        command.extend(argv)
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
            )
        except FileNotFoundError as exc:
            raise SandboxUnavailable(f"docker CLI disappeared: {exc}") from exc
        except subprocess.TimeoutExpired:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass
            return ExecResult(
                False, -1, "", f"[timeout] docker run exceeded {timeout_s}s",
                _elapsed_ms(started), "timeout",
            )
        code = int(proc.returncode or 0)
        return ExecResult(
            code == 0,
            code,
            cap_output(proc.stdout or ""),
            cap_output(proc.stderr or ""),
            _elapsed_ms(started),
            None if code == 0 else "non_zero_exit",
        )

    def run_command(
        self,
        argv: list[str],
        timeout_s: float | None = None,
        env: dict[str, str] | None = None,
    ) -> ExecResult:
        if not argv:
            return ExecResult(False, -1, "", "empty argv", 0.0, "exception")
        timeout = float(timeout_s) if timeout_s is not None and float(timeout_s) > 0 else self.timeout_s
        resolved = [str(item) for item in argv]
        if self.backend == "docker":
            return self._run_docker(resolved, timeout, {str(k): str(v) for k, v in (env or {}).items()})
        if resolved[0].lower() in _PYTHON_NAMES:
            resolved[0] = sys.executable
        return self._run_local(resolved, timeout, self._local_env(env))

    def read_file(self, path: str, max_bytes: int = 200_000) -> ExecResult:
        started = time.perf_counter()
        try:
            target = self._safe_path(path)
        except SandboxPathError as exc:
            return ExecResult(False, -1, "", str(exc), _elapsed_ms(started), "denied")
        if not target.exists() or not target.is_file():
            return ExecResult(False, 1, "", f"file not found: {path}", _elapsed_ms(started), "missing")
        limit = max(1, int(max_bytes))
        data = target.read_bytes()
        truncated = len(data) > limit
        text = data[:limit].decode("utf-8", "replace")
        if truncated:
            text += f"\n...[truncated at {limit} bytes]"
        return ExecResult(True, 0, text, "", _elapsed_ms(started))

    def write_file(self, path: str, content: str) -> ExecResult:
        started = time.perf_counter()
        try:
            target = self._safe_path(path)
        except SandboxPathError as exc:
            return ExecResult(False, -1, "", str(exc), _elapsed_ms(started), "denied")
        if not isinstance(content, str):
            content = str(content)
        data = content.encode("utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        relative = target.relative_to(self.workspace.resolve()).as_posix()
        return ExecResult(True, 0, f"wrote {len(data)} bytes to {relative}", "", _elapsed_ms(started))

    def list_files(self, path: str = ".", depth: int = 2) -> ExecResult:
        started = time.perf_counter()
        try:
            base = self._safe_path(path)
        except SandboxPathError as exc:
            return ExecResult(False, -1, "", str(exc), _elapsed_ms(started), "denied")
        if not base.exists():
            return ExecResult(False, 1, "", f"path not found: {path}", _elapsed_ms(started), "missing")
        limit = max(1, min(int(depth or 2), 6))
        rows: list[str] = []
        if base.is_file():
            rows.append(base.name)
        else:
            for entry in sorted(base.rglob("*")):
                rel = entry.relative_to(base)
                if len(rel.parts) > limit:
                    continue
                rows.append(rel.as_posix() + ("/" if entry.is_dir() else ""))
        return ExecResult(True, 0, "\n".join(rows), "", _elapsed_ms(started))

    def exec_python(self, code: str, timeout_s: float | None = None) -> ExecResult:
        if not isinstance(code, str) or not code.strip():
            return ExecResult(False, -1, "", "code must be a non-empty string", 0.0, "exception")
        if len(code) > 30000:
            tmp_dir = self.workspace / ".agx_tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            script = tmp_dir / f"exec_{uuid.uuid4().hex}.py"
            script.write_text(code, encoding="utf-8")
            try:
                relative = script.relative_to(self.workspace).as_posix()
                return self.run_command([self._python_exe(), relative], timeout_s=timeout_s)
            finally:
                script.unlink(missing_ok=True)
        return self.run_command([self._python_exe(), "-c", code], timeout_s=timeout_s)

    def run_pytest(self, target: str = "tests", timeout_s: float | None = None) -> ExecResult:
        try:
            self._safe_path(target)
        except SandboxPathError as exc:
            return ExecResult(False, -1, "", str(exc), 0.0, "denied")
        argv = [self._python_exe(), "-m", "pytest", str(target), "-q", "-p", "no:cacheprovider"]
        return self.run_command(argv, timeout_s=timeout_s)
