"""Task-bank integrity tests (lead-owned)."""

from __future__ import annotations

import json

from eval_harness.bank import bank_hash, integrity_issues, load_bank, task_schema


def test_schema_is_json():
    schema = task_schema()
    assert schema["title"]
    assert "id" in schema["required"]


def test_bank_loads_fifty_tasks():
    tasks = load_bank()
    assert len(tasks) == 50, f"expected 50 tasks, got {len(tasks)}"
    ids = [t.id for t in tasks]
    assert len(set(ids)) == 50
    assert sum(1 for t in tasks if t.suite == "data_trap") == 25
    assert sum(1 for t in tasks if t.suite == "code_repair") == 25


def test_bank_integrity():
    tasks = load_bank()
    issues = integrity_issues(tasks)
    assert issues == [], "\n".join(issues)


def test_bank_hash_stable_and_sensitive():
    tasks = load_bank()
    assert bank_hash(tasks) == bank_hash(tasks)
    changed = [t.model_copy(deep=True) for t in tasks]
    changed[0].title += " (edited)"
    assert bank_hash(changed) != bank_hash(tasks)


def test_every_task_has_prompts_and_grader():
    tasks = load_bank()
    for task in tasks:
        assert task.system_prompt.strip()
        assert task.user_prompt.strip()
        assert task.verify.command
        assert task.max_turns >= 1
        payload = json.dumps(task.model_dump(exclude={"task_dir"}))
        assert "answer.json" in payload or task.suite == "code_repair"
