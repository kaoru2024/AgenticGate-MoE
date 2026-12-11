"""Task-bank discovery, JSON-Schema validation and integrity hashing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

import jsonschema
import yaml

from common.paths import repo_path, tasks_root
from eval_harness.models import TaskSpec

SCHEMA_PATH = repo_path("tasks", "schema", "task.schema.json")
SUITE_DIRS = {"data_trap": "data_traps", "code_repair": "code_repair"}


def task_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_task(path: str | Path) -> TaskSpec:
    path = Path(path).resolve()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: task YAML must be a mapping")
    jsonschema.validate(data, task_schema())
    task = TaskSpec(**data)
    task.task_dir = str(path.parent)
    return task


def discover_task_files(root: Path | None = None) -> list[Path]:
    root = Path(root) if root else tasks_root()
    files: list[Path] = []
    for suite_dir in SUITE_DIRS.values():
        files.extend(sorted((root / suite_dir).glob("*.yaml")))
    return files


def load_bank(
    root: str | Path | None = None,
    suites: Iterable[str] | None = None,
    ids: Iterable[str] | None = None,
) -> list[TaskSpec]:
    wanted_suites = set(suites) if suites else None
    wanted_ids = set(ids) if ids else None
    tasks: list[TaskSpec] = []
    for path in discover_task_files(Path(root) if root else None):
        task = load_task(path)
        if wanted_suites and task.suite not in wanted_suites:
            continue
        if wanted_ids and task.id not in wanted_ids:
            continue
        tasks.append(task)
    return tasks


def fixture_dir(task: TaskSpec) -> Path:
    return (Path(task.task_dir) / task.fixture).resolve()


def sidecar(task: TaskSpec, relative: str | None) -> Path | None:
    if not relative:
        return None
    path = (Path(task.task_dir) / relative).resolve()
    return path if path.exists() else None


def _hash_tree(path: Path) -> str:
    digest = hashlib.sha256()
    if path.is_file():
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
        return digest.hexdigest()
    for file in sorted(path.rglob("*")):
        if file.is_dir():
            continue
        digest.update(file.relative_to(path).as_posix().encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()


def bank_hash(tasks: list[TaskSpec]) -> str:
    """Stable hash over task specs *and* fixture contents (trap datasets included)."""
    digest = hashlib.sha256()
    for task in sorted(tasks, key=lambda t: t.id):
        payload = task.model_dump(exclude={"task_dir"})
        digest.update(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode())
        fixture = fixture_dir(task)
        if fixture.exists():
            digest.update(_hash_tree(fixture).encode())
    return digest.hexdigest()


def integrity_issues(tasks: list[TaskSpec]) -> list[str]:
    issues: list[str] = []
    seen: set[str] = set()
    for task in tasks:
        if task.id in seen:
            issues.append(f"{task.id}: duplicate id")
        seen.add(task.id)
        if not fixture_dir(task).exists():
            issues.append(f"{task.id}: fixture missing: {task.fixture}")
        if not task.verify.command:
            issues.append(f"{task.id}: verify.command empty")
        if task.suite == "data_trap" and "exec_python" not in task.tools:
            issues.append(f"{task.id}: data_trap task should expose exec_python")
        if task.suite == "code_repair" and "run_pytest" not in task.tools:
            issues.append(f"{task.id}: code_repair task should expose run_pytest")
        if task.gold and not sidecar(task, task.gold):
            issues.append(f"{task.id}: gold script missing: {task.gold}")
        if task.anti_gold and not sidecar(task, task.anti_gold):
            issues.append(f"{task.id}: anti_gold script missing: {task.anti_gold}")
        if not (Path(task.task_dir) / "verify" / task.id).is_dir():
            issues.append(f"{task.id}: verify/<id>/ directory missing (grader protocol)")
    return issues
