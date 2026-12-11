"""Code verification: grader copy protocol, run_verification and gold/anti_gold selftest.

Protocol (CONTRACT section 7): right before verification the grader directory
'tasks/<suite>/verify/<TASK_ID>/*' is copied into '<workspace>/_agx_verify' (fresh overwrite) and
'task.verify.command' executes with cwd=workspace. Convention: python _agx_verify/verify.py.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from eval_harness.bank import fixture_dir, sidecar
from eval_harness.models import TaskSpec, VerifyResult
from eval_harness.sandbox import Sandbox, SandboxUnavailable

GRADER_DIRNAME = "_agx_verify"
_PYTHON_NAMES = frozenset({"python", "python3", "py", "python.exe", "python3.exe"})


def grader_dir(task: TaskSpec) -> Path:
    """Directory that holds the grader for a task (tasks/<suite>/verify/<TASK_ID>)."""
    if task.task_dir:
        return Path(task.task_dir) / "verify" / task.id
    return Path(task.fixture).resolve().parent.parent / "verify" / task.id


def prepare_grader(workspace: Path, task: TaskSpec) -> tuple[bool, str]:
    """Copy the grader into '<workspace>/_agx_verify' with a fresh overwrite."""
    source = grader_dir(task)
    target = Path(workspace) / GRADER_DIRNAME
    if target.exists():
        shutil.rmtree(target)
    if not source.is_dir():
        return False, f"grader directory missing: {source}"
    try:
        shutil.copytree(source, target)
    except OSError as exc:
        return False, f"could not copy grader {source}: {exc}"
    return True, ""


def run_verification(sandbox: Sandbox, task: TaskSpec) -> VerifyResult:
    """Run the task verifier against the episode workspace. passed == returncode 0."""
    command = [str(part) for part in task.verify.command]
    copied, message = prepare_grader(sandbox.workspace, task)
    if not copied:
        return VerifyResult(
            passed=False,
            score=0.0,
            command=command,
            returncode=-1,
            stderr=message,
            detail={"grader_copied": False},
        )
    started = time.perf_counter()
    result = sandbox.run_command(command, timeout_s=task.verify.timeout_s, env=task.verify.env or None)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    passed = bool(result.ok and result.returncode == 0)
    return VerifyResult(
        passed=passed,
        score=1.0 if passed else 0.0,
        command=command,
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        duration_ms=duration_ms,
        detail={"grader_copied": True, "error_kind": result.error_kind},
    )


def _apply_sidecar(path: Path, workspace: Path) -> None:
    module_name = f"agx_sidecar_{uuid.uuid4().hex[:10]}"
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load sidecar module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply_fn = getattr(module, "apply", None)
    if not callable(apply_fn):
        raise RuntimeError(f"sidecar {path} has no apply(workspace) function")
    apply_fn(workspace)


def _selftest_pass(task: TaskSpec, sidecar_path: Path | None, python: str) -> dict[str, Any]:
    if sidecar_path is None:
        return {"ok": False, "passed": False, "error": "missing sidecar", "stdout": "", "stderr": ""}
    started = time.perf_counter()
    work_root = Path(tempfile.mkdtemp(prefix="agx-selftest-"))
    sandbox: Sandbox | None = None
    try:
        sandbox = Sandbox.create(fixture_dir(task), work_root / "root", backend="local", timeout_s=task.verify.timeout_s)
        try:
            _apply_sidecar(sidecar_path, sandbox.workspace)
        except Exception as exc:  # sidecar failure is reported, not raised
            return {
                "ok": False,
                "passed": False,
                "error": f"{type(exc).__name__}: {exc}",
                "stdout": "",
                "stderr": "",
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
        command = [str(part) for part in task.verify.command]
        if command and command[0].lower() in _PYTHON_NAMES:
            command[0] = python
        verify = run_verification(sandbox, task)
        return {
            "ok": True,
            "passed": verify.passed,
            "returncode": verify.returncode,
            "stdout": verify.stdout[-2000:],
            "stderr": verify.stderr[-2000:],
            "duration_ms": verify.duration_ms,
        }
    except (SandboxUnavailable, FileNotFoundError, OSError) as exc:
        return {
            "ok": False,
            "passed": False,
            "error": f"{type(exc).__name__}: {exc}",
            "stdout": "",
            "stderr": "",
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    finally:
        if sandbox is not None:
            sandbox.cleanup()
        shutil.rmtree(work_root, ignore_errors=True)


def selftest_task(task: TaskSpec, python: str = sys.executable) -> dict:
    """Apply gold (expect pass) and anti_gold (expect fail) to temp workspaces."""
    gold_path = sidecar(task, task.gold)
    anti_path = sidecar(task, task.anti_gold)
    gold = _selftest_pass(task, gold_path, python)
    anti = _selftest_pass(task, anti_path, python)
    gold_passed = bool(gold.get("passed"))
    anti_gold_rejected = bool(anti.get("ok") and not anti.get("passed"))
    return {
        "id": task.id,
        "gold_passed": gold_passed,
        "anti_gold_rejected": anti_gold_rejected,
        "details": {
            "gold": gold,
            "anti_gold": anti,
            "python": python,
            "verify_command": list(task.verify.command),
        },
    }
