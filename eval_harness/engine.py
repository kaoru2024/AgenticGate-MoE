"""Inference engine lifecycle management with the 16 GB single-engine VRAM rule."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from common.config import expand_env, load_yaml
from common.paths import results_root
from eval_harness.models import EngineFingerprint

DEFAULT_MIN_FREE_VRAM_MIB = 5120
BACKENDS = {"llama_server", "vllm", "openai_compat", "strata", "mock"}
_VERSION_RE = re.compile(r"(?:version[: ]+)?v?(\d{3,6})")
_COMMIT_RE = re.compile(r"(?:commit[: ]+)?\(?([0-9a-f]{7,40})\)?")


class EngineError(RuntimeError):
    """Base class for engine lifecycle failures."""


class EngineConflict(EngineError):
    """Another process already holds GPU memory or another engine is managed."""


class EngineUnavailable(EngineError):
    """The engine binary, config or health endpoint is not usable."""


def parse_engine_version(text: str) -> tuple[str, str | None]:
    """Extract a llama.cpp-style version string and commit hash from --version output."""
    text = text or ""
    version = ""
    commit: str | None = None
    version_match = _VERSION_RE.search(text)
    if version_match:
        version = version_match.group(1)
    commit_match = _COMMIT_RE.search(text)
    if commit_match:
        candidate = commit_match.group(1)
        if candidate != version:
            commit = candidate
    return version, commit


class EngineManager:
    """Loads configs/engine/*.yaml and manages one engine at a time."""

    def __init__(self, config: dict | str | Path) -> None:
        if isinstance(config, (str, Path)):
            path = Path(config)
            if not path.exists():
                raise EngineUnavailable(f"engine config not found: {path}")
            data = load_yaml(path)
            self.config_path = str(path)
        elif isinstance(config, dict):
            data = expand_env(dict(config))
            self.config_path = ""
        else:
            raise TypeError(f"engine config must be a mapping or a path, got {type(config).__name__}")
        if not isinstance(data, dict) or not data:
            raise EngineUnavailable("engine config is empty")
        self.raw = data
        self.engine_id = str(data.get("id") or data.get("name") or "engine")
        self.backend = str(data.get("backend") or "llama_server")
        if self.backend not in BACKENDS:
            raise EngineUnavailable(f"unsupported engine backend: {self.backend!r}")
        self.binary = str(data.get("binary") or "")
        self.host = str(data.get("host") or "127.0.0.1")
        self.port = int(data.get("port") or 8080)
        self.args = [str(item) for item in (data.get("args") or [])]
        self.model = data.get("model") or {}
        if not isinstance(self.model, dict):
            self.model = {}
        self.model_path = str(self.model.get("path") or "")
        self.model_alias = str(self.model.get("alias") or self.engine_id)
        self.metrics = data.get("metrics") or {}
        if not isinstance(self.metrics, dict):
            self.metrics = {}
        self.metrics_enabled = bool(self.metrics.get("enabled", True))
        self.metrics_path = str(self.metrics.get("path") or "/metrics")
        self.startup_timeout_s = float(data.get("startup_timeout_s") or 900)
        self.env = {str(k): str(v) for k, v in (data.get("env") or {}).items()}
        self.external = bool(data.get("external", False))
        self.tags = data.get("tags") or {}
        guard = data.get("guard") or {}
        if not isinstance(guard, dict):
            guard = {}
        self.min_free_vram_mib = int(guard.get("min_free_vram_mib", DEFAULT_MIN_FREE_VRAM_MIB))
        self.force = bool(guard.get("force", data.get("force", False)))
        self._pid: int | None = None
        self._log_path: Path | None = None
        self._proc: subprocess.Popen | None = None

    # ------------------------------------------------------------------ config helpers

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def build_argv(self) -> list[str]:
        if self.backend == "strata":
            return list(self.args)
        if self.backend in {"openai_compat", "mock"}:
            return list(self.args)
        argv = [self.binary] + list(self.args)
        if self.backend == "llama_server":
            if self.model_path:
                argv.extend(["--model", self.model_path])
            argv.extend(["--alias", self.model_alias, "--host", self.host, "--port", str(self.port)])
            if self.metrics_enabled:
                argv.append("--metrics")
            return argv
        if self.model_path:
            argv.extend(["--model", self.model_path])
        argv.extend(["--host", self.host, "--port", str(self.port)])
        return argv

    # ------------------------------------------------------------------ state

    def _state_dir(self) -> Path:
        path = results_root() / "engine"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _pid_file(self) -> Path:
        return self._state_dir() / f"{self.engine_id}.pid"

    def _write_state(self, pid: int, started_at: float) -> None:
        self._pid_file().write_text(
            json.dumps({"pid": pid, "started_at": started_at, "config": self.config_path}, ensure_ascii=False),
            encoding="utf-8",
        )

    def _read_state(self) -> dict[str, Any]:
        path = self._pid_file()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _clear_state(self) -> None:
        try:
            self._pid_file().unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _pid_alive(pid: int | None) -> bool:
        if not pid:
            return False
        try:
            import psutil

            return psutil.pid_exists(int(pid))
        except Exception:
            return False

    def _managed_pid(self) -> int | None:
        data = self._read_state()
        pid = data.get("pid")
        if isinstance(pid, int) and self._pid_alive(pid):
            return pid
        if data:
            self._clear_state()
        return None

    def _other_managed_pids(self) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        for state_file in self._state_dir().glob("*.pid"):
            if state_file.stem == self.engine_id:
                continue
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            pid = data.get("pid")
            if isinstance(pid, int) and self._pid_alive(pid):
                found.append((state_file.stem, pid))
        return found

    # ------------------------------------------------------------------ GPU guard

    def _query_compute_apps(self) -> list[tuple[int, int]]:
        try:
            proc = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if proc.returncode != 0:
            return []
        apps: list[tuple[int, int]] = []
        for line in (proc.stdout or "").splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 2:
                continue
            try:
                pid = int(parts[0])
                used = int(re.sub(r"[^0-9]", "", parts[1]) or 0)
            except ValueError:
                continue
            apps.append((pid, used))
        return apps

    def _vram_for_pid(self, pid: int | None) -> int | None:
        if not pid:
            return None
        for app_pid, used in self._query_compute_apps():
            if app_pid == int(pid):
                return used
        return None

    def guard(self) -> None:
        """Refuse to start when another process already holds GPU memory."""
        if self.force:
            return
        own = self._managed_pid()
        if own is not None and own == self._pid:
            return
        others = self._other_managed_pids()
        if others:
            names = ", ".join(f"{name} (pid {pid})" for name, pid in others)
            raise EngineConflict(
                f"refusing to start {self.engine_id}: another managed engine is running: {names}. Stop it first (16 GB rule)."
            )
        apps = self._query_compute_apps()
        if not apps:
            return
        own_pids = {pid for pid in (own, self._pid) if pid}
        foreign_mib = sum(used for pid, used in apps if pid not in own_pids)
        if foreign_mib > self.min_free_vram_mib:
            raise EngineConflict(
                f"refusing to start {self.engine_id}: {foreign_mib} MiB of VRAM held by another process exceeds the {self.min_free_vram_mib} MiB guard. "
                "Stop the other engine or set guard.force=true."
            )

    # ------------------------------------------------------------------ health

    def _health_ok(self) -> bool:
        import httpx

        try:
            with httpx.Client(timeout=3.0) as client:
                response = client.get(self.url + "/health")
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    def _port_open(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            return sock.connect_ex((self.host, self.port)) == 0

    def wait_ready(self, timeout_s: float | None = None) -> bool:
        deadline = time.time() + (timeout_s if timeout_s is not None else self.startup_timeout_s)
        while time.time() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                return False
            if self._health_ok():
                return True
            time.sleep(0.25)
        return False

    def probe_version(self) -> tuple[str, str | None]:
        """Best-effort (version, commit) for the configured binary; never starts the engine."""
        return self._probe_version()

    def _probe_version(self) -> tuple[str, str | None]:
        if not self.binary:
            return "", None
        try:
            from eval_harness.fingerprint import engine_version  # type: ignore

            try:
                return engine_version(self.binary)
            except Exception:
                pass
        except Exception:
            pass
        binary_path = Path(self.binary)
        if not binary_path.exists():
            return "", None
        try:
            proc = subprocess.run(
                [str(binary_path), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
        except (OSError, subprocess.SubprocessError):
            return "", None
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return parse_engine_version(text)

    # ------------------------------------------------------------------ lifecycle

    def status(self) -> dict:
        state = self._read_state()
        pid = state.get("pid") if isinstance(state.get("pid"), int) else self._pid
        alive = self._pid_alive(pid)
        health = self._health_ok()
        started_at = state.get("started_at")
        uptime = round(time.time() - float(started_at), 1) if started_at and alive else 0.0
        return {
            "id": self.engine_id,
            "backend": self.backend,
            "external": self.external,
            "running": bool(alive or (self.external and health)),
            "pid": pid if alive else None,
            "host": self.host,
            "port": self.port,
            "url": self.url,
            "health": health,
            "vram_mib": self._vram_for_pid(pid if alive else None),
            "uptime_s": uptime,
            "model": self.model_alias,
            "model_path": self.model_path,
        }

    def _spawn(self, argv: list[str]) -> subprocess.Popen:
        log_dir = results_root() / "engine-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = log_dir / "{}-{}.log".format(self.engine_id, time.strftime("%Y%m%dT%H%M%S", time.gmtime()))
        env = {key: value for key, value in os.environ.items()}
        env.update(self.env)
        kwargs: dict[str, Any] = {
            "cwd": str(Path(argv[0]).resolve().parent) if argv and Path(argv[0]).parent.exists() else None,
            "stdin": subprocess.DEVNULL,
            "stdout": open(self._log_path, "wb"),
            "stderr": subprocess.STDOUT,
            "env": env,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(argv, **kwargs)

    def start(self) -> EngineFingerprint:
        if self.external:
            if not self._health_ok():
                raise EngineUnavailable(
                    f"external engine {self.engine_id} is not healthy at {self.url}. Start it yourself first (never spawned by agx)."
                )
            version, commit = self._probe_version()
            return EngineFingerprint(
                name=self.engine_id,
                backend=self.backend,  # type: ignore[arg-type]
                binary=self.binary,
                version=version,
                commit=commit,
                flags=self.build_argv(),
                host=self.host,
                port=self.port,
                started_at=time.time(),
                startup_s=0.0,
            )
        existing = self._managed_pid()
        if existing and self._health_ok():
            self._pid = existing
            version, commit = self._probe_version()
            return EngineFingerprint(
                name=self.engine_id,
                backend=self.backend,  # type: ignore[arg-type]
                binary=self.binary,
                version=version,
                commit=commit,
                flags=self.build_argv(),
                host=self.host,
                port=self.port,
                started_at=float(self._read_state().get("started_at") or time.time()),
                startup_s=0.0,
            )
        self.guard()
        argv = self.build_argv()
        if not argv:
            raise EngineUnavailable(f"engine {self.engine_id} has no argv to run")
        binary_path = Path(argv[0])
        if self.backend not in {"strata", "openai_compat", "mock"} and not binary_path.exists():
            raise EngineUnavailable(
                f"engine binary not found: {self.binary} (check configs/engine/{self.engine_id}.yaml)"
            )
        if self._port_open():
            raise EngineConflict(
                "refusing to start {}: {}:{} is already in use by another process (check docker/wslrelay squatters). "
                "Pick a free port in the engine config.".format(self.engine_id, self.host, self.port)
            )
        started_wall = time.time()
        started_mono = time.monotonic()
        try:
            proc = self._spawn(argv)
        except (OSError, subprocess.SubprocessError) as exc:
            raise EngineUnavailable(f"failed to spawn {self.engine_id}: {exc}") from exc
        self._proc = proc
        self._pid = proc.pid
        self._write_state(proc.pid, started_wall)
        if not self.wait_ready():
            self.stop()
            log_hint = f" (see {self._log_path})" if self._log_path else ""
            raise EngineUnavailable(
                f"engine {self.engine_id} did not become healthy at {self.url} within {self.startup_timeout_s}s{log_hint}"
            )
        startup_s = round(time.monotonic() - started_mono, 3)
        version, commit = self._probe_version()
        return EngineFingerprint(
            name=self.engine_id,
            backend=self.backend,  # type: ignore[arg-type]
            binary=self.binary,
            version=version,
            commit=commit,
            flags=argv,
            host=self.host,
            port=self.port,
            started_at=started_wall,
            startup_s=startup_s,
        )

    def stop(self) -> None:
        pid = self._managed_pid() or self._pid
        proc = self._proc
        self._proc = None
        self._pid = None
        if not pid:
            self._clear_state()
            return
        if self._pid_alive(pid):
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
            else:
                try:
                    os.killpg(os.getpgid(pid), 15)  # type: ignore[attr-defined]
                except (OSError, AttributeError):
                    pass
            if proc is not None:
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
        deadline = time.time() + 20
        while time.time() < deadline and self._port_open():
            time.sleep(0.25)
        self._clear_state()

    # ------------------------------------------------------------------ metrics

    def _fetch_metrics_text(self) -> str:
        import httpx

        with httpx.Client(timeout=5.0) as client:
            response = client.get(self.url + self.metrics_path)
        if response.status_code >= 400:
            return ""
        return response.text

    def metrics_snapshot(self) -> dict:
        try:
            text = self._fetch_metrics_text()
        except Exception:
            return {}
        try:
            from eval_harness.metrics import parse_prometheus_text  # type: ignore

            parsed = parse_prometheus_text(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return _parse_prometheus_simple(text)


def _parse_prometheus_simple(text: str) -> dict:
    values: dict[str, float] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) != 2:
            continue
        name, raw = parts[0].strip(), parts[1].strip()
        try:
            values[name] = float(raw)
        except ValueError:
            continue
    return values
