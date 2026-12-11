"""GRPO group runner + experiment matrix tests (no model, no network)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from eval_harness.experiment import expand_matrix, matrix_hash
from eval_harness.grpo import GrpoGroupRunner, gantt_rows
from eval_harness.models import (
    EpisodeRecord,
    GroupRecord,
    TaskSpec,
    ToolCallRec,
    TurnRecord,
    VerifyResult,
    VerifySpec,
)


def dummy_task() -> TaskSpec:
    return TaskSpec(
        id="DT-001",
        suite="data_trap",
        title="GRPO dummy trap",
        system_prompt="You are a careful analyst; use tools and write answer.json.",
        user_prompt="Compute the right total and write answer.json.",
        fixture="fx",
        verify=VerifySpec(command=["python", "_agx_verify/verify.py"]),
    )


class StubRunner:
    def __init__(self, seed: int, barrier: asyncio.Barrier, duration: float, passed: bool,
                 group_id: str, events: list) -> None:
        self.seed = seed
        self.barrier = barrier
        self.duration = duration
        self.passed = passed
        self.group_id = group_id
        self.events = events

    async def run(self) -> EpisodeRecord:
        self.events.append(("pre", time.time()))
        await self.barrier.wait()
        started_at = time.time()
        self.events.append(("post", started_at))
        await asyncio.sleep(self.duration)
        finished_at = time.time()
        turn = TurnRecord(
            turn=1,
            request_started_at=started_at,
            first_token_at=started_at + 0.01,
            finished_at=finished_at,
            text="stub answer",
            think="plan" if self.seed % 2 == 0 else "",
            tool_calls=[ToolCallRec(id="call_1", name="list_files", arguments="{}", parsed_arguments={})],
        )
        return EpisodeRecord(
            episode_id=f"ep-{self.seed}",
            task_id="DT-001",
            suite="data_trap",
            seed=self.seed,
            group_id=self.group_id,
            started_at=started_at,
            finished_at=finished_at,
            turns=[turn],
            verify=VerifyResult(
                passed=self.passed,
                score=1.0 if self.passed else 0.0,
                returncode=0 if self.passed else 1,
                command=["python", "_agx_verify/verify.py"],
            ),
        )


def build_group(tmp_path: Path, durations: list[float], outcomes: list[bool], group_id: str = "g-test") -> tuple[GrpoGroupRunner, list]:
    task = dummy_task()
    events: list = []
    group_size = len(durations)

    def make_runner(seed: int, barrier: asyncio.Barrier) -> StubRunner:
        index = seed  # seed_base is 0
        return StubRunner(seed, barrier, durations[index], outcomes[index], group_id, events)

    runner = GrpoGroupRunner(make_runner, task, group_size=group_size, seed_base=0,
                             group_id=group_id, out_dir=tmp_path)
    return runner, events


@pytest.mark.asyncio
async def test_group_metrics_and_persistence(tmp_path: Path) -> None:
    durations = [0.05, 0.06, 0.2, 0.07]
    outcomes = [True, True, False, False]
    runner, events = build_group(tmp_path, durations, outcomes)
    record, episodes = await asyncio.wait_for(runner.run(), timeout=20)

    assert isinstance(record, GroupRecord)
    assert record.group_id == "g-test"
    assert record.task_id == "DT-001"
    assert record.group_size == 4
    assert len(record.episode_ids) == 4
    assert record.outcomes == outcomes
    assert record.mixed_outcome is True
    assert record.group_success_rate == pytest.approx(0.5)
    assert record.makespan_s >= 0.15  # Windows timer granularity can return a 0.2s sleep slightly early
    assert record.median_episode_s == pytest.approx(0.065, abs=0.05)
    assert record.straggler_episode_id == episodes[2].episode_id
    assert record.straggler_slowdown == pytest.approx(record.makespan_s / record.median_episode_s, rel=0.2)
    assert record.turn_timeline
    assert {row["channel"] for row in record.turn_timeline} == {"answer", "think", "tool"}
    for row in record.turn_timeline:
        assert {"episode_id", "turn", "channel", "start", "end", "ttft_ms"} <= set(row)

    after_barrier = [stamp for kind, stamp in events if kind == "post"]
    assert len(after_barrier) == 4
    assert max(after_barrier) - min(after_barrier) < 0.5

    group_file = tmp_path / "groups" / "g-test.json"
    gantt_file = tmp_path / "groups" / "g-test.gantt.json"
    assert group_file.exists() and gantt_file.exists()
    reloaded = GroupRecord.model_validate(json.loads(group_file.read_text(encoding="utf-8")))
    assert reloaded.group_success_rate == pytest.approx(0.5)
    rows = json.loads(gantt_file.read_text(encoding="utf-8"))
    assert rows == record.turn_timeline


@pytest.mark.asyncio
async def test_all_success_and_all_failure_are_not_mixed(tmp_path: Path) -> None:
    runner, _ = build_group(tmp_path, [0.02, 0.02, 0.02, 0.02], [True, True, True, True], group_id="g-ok")
    record, _ = await asyncio.wait_for(runner.run(), timeout=20)
    assert record.mixed_outcome is False
    assert record.group_success_rate == pytest.approx(1.0)

    runner_fail, _ = build_group(tmp_path, [0.01, 0.01, 0.01, 0.01], [False, False, False, False], group_id="g-bad")
    record_fail, _ = await asyncio.wait_for(runner_fail.run(), timeout=20)
    assert record_fail.mixed_outcome is False
    assert record_fail.group_success_rate == pytest.approx(0.0)
    assert record_fail.straggler_episode_id is not None


@pytest.mark.asyncio
async def test_group_size_one_and_invalid(tmp_path: Path) -> None:
    runner, _ = build_group(tmp_path, [0.01], [True], group_id="g-solo")
    record, episodes = await asyncio.wait_for(runner.run(), timeout=20)
    assert record.group_size == 1 and len(episodes) == 1
    assert record.mixed_outcome is False
    with pytest.raises(ValueError):
        GrpoGroupRunner(lambda seed, barrier: None, dummy_task(), group_size=0)


def test_gantt_rows_channels() -> None:
    first = TurnRecord(turn=1, request_started_at=10.0, first_token_at=10.5, finished_at=12.0,
                       text="answer", think="deep thought",
                       tool_calls=[ToolCallRec(id="c", name="list_files", arguments="{}")])
    second = TurnRecord(turn=2, request_started_at=12.0, finished_at=13.0, text="done")
    episode = EpisodeRecord(episode_id="ep", task_id="DT-001", suite="data_trap", started_at=10.0,
                            finished_at=13.0, turns=[first, second])
    rows = gantt_rows([episode])
    channels = [(row["turn"], row["channel"]) for row in rows]
    assert (1, "answer") in channels
    assert (1, "think") in channels
    assert (1, "tool") in channels
    assert (2, "answer") in channels
    think_row = next(row for row in rows if row["channel"] == "think")
    assert think_row["ttft_ms"] == pytest.approx(500.0)
    second_answer = next(row for row in rows if row["turn"] == 2 and row["channel"] == "answer")
    assert second_answer["ttft_ms"] is None


def test_expand_matrix_and_hash() -> None:
    config = {
        "experiment": "a_gateway_ablation",
        "gateway_url": "http://127.0.0.1:7070",
        "seeds": [1, 2],
        "arms": ["baseline", "gateway"],
        "blocks": [
            {
                "name": "b1",
                "engines": [{"id": "llama-iq4xs", "config": "configs/engine/llama-iq4xs.yaml"}],
                "tasks": [{"name": "core", "task_ids": ["DT-001", "DT-002"]}],
            },
            {
                "name": "b2",
                "engine": "configs/engine/vllm.yaml",
                "arms": ["gateway"],
                "seeds": [3],
                "suite": "code_repair",
                "limit": 2,
            },
        ],
    }
    plan = expand_matrix(config)
    assert len(plan) == 3
    required = {"experiment", "block", "arm", "engine_id", "engine_config", "seeds", "task_ids", "gateway_url", "notes"}
    for item in plan:
        assert required <= set(item)
        assert item["index"] >= 1
    assert plan[0]["experiment"] == "a_gateway_ablation"
    assert {item["arm"] for item in plan[:2]} == {"baseline", "gateway"}
    assert plan[0]["engine_id"] == "llama-iq4xs"
    assert plan[0]["task_ids"] == ["DT-001", "DT-002"]
    assert plan[0]["seeds"] == [1, 2]
    assert plan[2]["suite"] == "code_repair"
    assert plan[2]["limit"] == 2
    assert plan[2]["engine_id"] == "vllm"
    digest = matrix_hash(plan)
    assert len(digest) == 64
    assert digest == matrix_hash(expand_matrix(config))
    assert matrix_hash(expand_matrix({**config, "seeds": [9]})) != digest
    with pytest.raises(ValueError):
        expand_matrix("not a mapping")


def test_expand_matrix_subsets() -> None:
    config = {
        "experiment": "exp",
        "engines": ["configs/engine/a.yaml"],
        "blocks": [
            {
                "id": "block-a",
                "arms": ["baseline"],
                "subsets": [
                    {"name": "small", "suite": "data_trap", "limit": 3},
                    {"name": "repair", "suite": "code_repair", "task_ids": ["CR-001"]},
                ],
            }
        ],
    }
    plan = expand_matrix(config)
    assert len(plan) == 2
    assert plan[0]["subset"] == "small"
    assert plan[1]["subset"] == "repair"
    assert plan[1]["task_ids"] == ["CR-001"]
