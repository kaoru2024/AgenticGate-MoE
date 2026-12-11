r"""Audit the deterministic trap bank.

For every task this script reproduces the grader protocol documented in CONTRACT.md section 7:

  1. copy the agent-visible fixture into a fresh temporary workspace,
  2. import and apply gold.apply(workspace) / anti_gold.apply(workspace),
  3. copy verify/<ID>/* into workspace/_agx_verify/ (the step the runner performs after the
     episode, so the model can never see or edit the grader),
  4. run verify.command with cwd=workspace and check the exit code.

Expected result for every task: gold -> exit 0, anti_gold -> non-zero, untouched fixture -> non-zero
(no task may pass trivially).  YAML schema validation is included through eval_harness.bank.load_task.

Usage:
    .venv\Scripts\python.exe tasks/_audit/audit.py
    .venv\Scripts\python.exe tasks/_audit/audit.py --suite data_trap
    .venv\Scripts\python.exe tasks/_audit/audit.py --ids DT-001,CR-001
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval_harness.bank import (  # noqa: E402
    discover_task_files,
    fixture_dir,
    integrity_issues,
    load_task,
    sidecar,
)
from eval_harness.models import TaskSpec  # noqa: E402

EXPECTED_IDS = {
    "data_trap": {f"DT-{index:03d}" for index in range(1, 26)},
    "code_repair": {f"CR-{index:03d}" for index in range(1, 26)},
}
MAX_FIXTURE_BYTES = 200 * 1024


def _import_apply(path: Path):
    name = "agx_apply_" + path.stem + "_" + str(abs(hash(str(path))))
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply = getattr(module, "apply", None)
    if not callable(apply):
        raise TypeError(f"{path} has no callable apply(workspace)")
    return apply


def _resolve_command(command: list[str]) -> list[str]:
    resolved = list(command)
    if resolved and resolved[0] in {"python", "python3", "py"}:
        resolved[0] = sys.executable
    return resolved


def _copy_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.rglob("*")):
        if not entry.is_file():
            continue
        destination = target / entry.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry, destination)


def _fixture_bytes(task: TaskSpec) -> int:
    root = fixture_dir(task)
    return sum(file.stat().st_size for file in root.rglob("*") if file.is_file())


def _run_case(task: TaskSpec, script: Path | None, expect_pass: bool) -> tuple[bool, str]:
    """Run one verification round in an isolated workspace."""
    work_parent = Path(tempfile.mkdtemp(prefix=f"agx-audit-{task.id}-"))
    try:
        workspace = work_parent / "work"
        shutil.copytree(fixture_dir(task), workspace)
        if script is not None:
            _import_apply(script)(workspace)
            if not (workspace / "answer.json").exists() and task.suite == "data_trap":
                return False, "gold/anti_gold did not write answer.json"
        verify_source = Path(task.task_dir) / "verify" / task.id
        _copy_tree(verify_source, workspace / "_agx_verify")
        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            proc = subprocess.run(
                _resolve_command(task.verify.command),
                cwd=workspace,
                env=env,
                capture_output=True,
                text=True,
                timeout=task.verify.timeout_s,
            )
        except subprocess.TimeoutExpired:
            return False, f"timed out after {task.verify.timeout_s}s"
        output = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        snippet = output[-1] if output else ""
        if len(snippet) > 120:
            snippet = snippet[:117] + "..."
        passed = proc.returncode == 0
        if passed != expect_pass:
            return False, f"rc={proc.returncode} {'PASS' if passed else 'REJECT'} :: {snippet}"
        return True, snippet
    finally:
        shutil.rmtree(work_parent, ignore_errors=True)


def _load_many(files: list[Path]) -> tuple[list[TaskSpec], list[str]]:
    tasks: list[TaskSpec] = []
    errors: list[str] = []
    for path in files:
        try:
            tasks.append(load_task(path))
        except Exception as exc:  # noqa: BLE001 - report every broken YAML instead of stopping
            errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
    return tasks, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit gold/anti_gold behaviour of the trap bank")
    parser.add_argument("--ids", default="", help="comma separated task ids, e.g. DT-001,CR-002")
    parser.add_argument("--suite", choices=["data_trap", "code_repair"], default=None)
    parser.add_argument("--skip-empty", action="store_true", help="skip the untouched-fixture check")
    args = parser.parse_args(argv)

    started = time.perf_counter()
    wanted = {item.strip() for item in args.ids.split(",") if item.strip()}
    suites = {args.suite} if args.suite else None
    files = discover_task_files()
    tasks, yaml_errors = _load_many(files)
    if suites:
        tasks = [task for task in tasks if task.suite in suites]
    if wanted:
        tasks = [task for task in tasks if task.id in wanted]
    tasks.sort(key=lambda task: task.id)

    issues = integrity_issues(tasks) if tasks else []
    rows: list[tuple[str, str, str, str, str, str]] = []
    gold_ok = anti_ok = empty_ok = 0
    failures: list[str] = []
    for task in tasks:
        gold_path = sidecar(task, task.gold)
        anti_path = sidecar(task, task.anti_gold)
        if gold_path is None or anti_path is None:
            rows.append((task.id, task.suite, "FAIL", "FAIL", "FAIL", "missing gold/anti_gold sidecar"))
            failures.append(f"{task.id}: missing gold/anti_gold sidecar")
            continue
        gold_pass, gold_note = _run_case(task, gold_path, expect_pass=True)
        anti_reject, anti_note = _run_case(task, anti_path, expect_pass=False)
        empty_reject, empty_note = (True, "skipped")
        if not args.skip_empty:
            empty_reject, empty_note = _run_case(task, None, expect_pass=False)
        gold_ok += int(gold_pass)
        anti_ok += int(anti_reject)
        empty_ok += int(empty_reject)
        rows.append(
            (
                task.id,
                task.suite,
                "PASS" if gold_pass else "FAIL",
                "REJECT" if anti_reject else "PASS",
                "REJECT" if empty_reject else "PASS",
                "" if (gold_pass and anti_reject and empty_reject) else f"{gold_note} | {anti_note} | {empty_note}",
            )
        )
        if not (gold_pass and anti_reject and empty_reject):
            failures.append(
                f"{task.id}: gold_pass={gold_pass} anti_rejected={anti_reject} empty_rejected={empty_reject}"
            )

    header = f"{'ID':<8} {'SUITE':<12} {'GOLD':<7} {'ANTI':<8} {'EMPTY':<8} NOTE"
    print(header)
    print("-" * len(header))
    for row in rows:
        print(f"{row[0]:<8} {row[1]:<12} {row[2]:<7} {row[3]:<8} {row[4]:<8} {row[5]}")

    print()
    missing_expected: list[str] = []
    if wanted:
        missing_expected = sorted(wanted - {task.id for task in tasks})
        if missing_expected:
            print(f"MISSING requested ids: {', '.join(missing_expected)}")
    else:
        for suite in ([args.suite] if args.suite else list(EXPECTED_IDS)):
            present = {task.id for task in tasks if task.suite == suite}
            missing = sorted(EXPECTED_IDS[suite] - present)
            if missing:
                missing_expected.extend(missing)
                print(f"MISSING {suite}: {', '.join(missing)}")
    oversized = [task.id for task in tasks if _fixture_bytes(task) > MAX_FIXTURE_BYTES]
    if oversized:
        print(f"OVERSIZED fixtures (>200 KiB): {', '.join(oversized)}")
    if yaml_errors:
        print("YAML/schema errors:")
        for error in yaml_errors:
            print(" -", error)
    if issues:
        print("Integrity issues:")
        for issue in issues:
            print(" -", issue)
    if failures:
        print("Failures:")
        for failure in failures:
            print(" -", failure)

    total = len(tasks)
    elapsed = time.perf_counter() - started
    print()
    print(
        f"SUMMARY tasks={total} yaml_ok={total - len(yaml_errors)} "
        f"gold_pass={gold_ok}/{total} anti_gold_rejected={anti_ok}/{total} "
        f"empty_rejected={empty_ok}/{total} integrity_issues={len(issues)} "
        f"time={elapsed:.1f}s"
    )
    ok = (
        total > 0
        and not yaml_errors
        and not issues
        and not failures
        and not oversized
        and not missing_expected
    )
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
