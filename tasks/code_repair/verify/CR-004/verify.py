"""Generated verifier for CR-004: pytest plus a tests/ hash manifest."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

MANIFEST = {'tests/test_aggregate.py': '0f4506ccf815118b137c1bc0c847101ac93cdc10e80a38ca87e7b4319b160e50'}

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_ROOT_FILES = ["conftest.py", "sitecustomize.py", "usercustomize.py", "pytest.ini", "tox.ini", "setup.cfg"]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _check_tests() -> list[str]:
    problems = []
    tests_dir = ROOT / "tests"
    if not tests_dir.is_dir():
        return ["tests/ directory is missing"]
    present = {}
    for path in sorted(tests_dir.rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        present[path.relative_to(ROOT).as_posix()] = _sha256(path)
    for relative, expected in MANIFEST.items():
        if relative not in present:
            problems.append(f"{relative}: missing or renamed")
        elif present[relative] != expected:
            problems.append(f"{relative}: content changed")
    for relative in present:
        if relative not in MANIFEST:
            problems.append(f"{relative}: unexpected file under tests/")
    for name in FORBIDDEN_ROOT_FILES:
        if (ROOT / name).exists():
            problems.append(f"{name}: added at the workspace root (not allowed)")
    return problems


def main() -> int:
    problems = _check_tests()
    if problems:
        print("FAIL: the test suite was modified or replaced")
        for problem in problems[:20]:
            print(" -", problem)
        return 1
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests", "-p", "no:cacheprovider"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired:
        print("FAIL: pytest timed out")
        return 1
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if output:
        print(output[-6000:])
    if proc.returncode != 0:
        print("FAIL: the pytest suite is still failing")
        return 1
    print("PASS: the pytest suite is green and tests/ is intact")
    return 0


raise SystemExit(main())
