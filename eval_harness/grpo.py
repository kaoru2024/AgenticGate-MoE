"""Simulated GRPO rollout groups (G samples of the same prompt with shared turn-1 pressure)."""

from __future__ import annotations

import asyncio
import json
import statistics
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from eval_harness.models import EpisodeRecord, GroupRecord, TaskSpec


def gantt_rows(episodes: list[EpisodeRecord]) -> list[dict]:
    """Flatten per-turn timing into gantt rows: {episode_id, turn, channel, start, end, ttft_ms}."""
    rows: list[dict] = []
    for episode in episodes:
        for turn in episode.turns:
            rows.append(
                {
                    "episode_id": episode.episode_id,
                    "turn": turn.turn,
                    "channel": "answer",
                    "start": turn.request_started_at,
                    "end": turn.finished_at,
                    "ttft_ms": turn.ttft_ms,
                }
            )
            if turn.think:
                rows.append(
                    {
                        "episode_id": episode.episode_id,
                        "turn": turn.turn,
                        "channel": "think",
                        "start": turn.request_started_at,
                        "end": turn.first_token_at if turn.first_token_at is not None else turn.finished_at,
                        "ttft_ms": turn.ttft_ms,
                    }
                )
            if turn.tool_calls:
                rows.append(
                    {
                        "episode_id": episode.episode_id,
                        "turn": turn.turn,
                        "channel": "tool",
                        "start": turn.request_started_at,
                        "end": turn.finished_at,
                        "ttft_ms": turn.ttft_ms,
                    }
                )
    return rows


class GrpoGroupRunner:
    """Runs G episodes of one task concurrently, synchronized on Turn 1."""

    def __init__(
        self,
        make_runner: Callable[[int, asyncio.Barrier], object],
        task: TaskSpec,
        group_size: int = 4,
        seed_base: int = 0,
        group_id: str | None = None,
        out_dir: Path | None = None,
    ) -> None:
        self.make_runner = make_runner
        self.task = task
        self.group_size = int(group_size)
        if self.group_size < 1:
            raise ValueError("group_size must be >= 1")
        self.seed_base = int(seed_base)
        self.group_id = group_id or f"group-{task.id}-{uuid.uuid4().hex[:8]}"
        self.out_dir = Path(out_dir) if out_dir else None

    async def run(self) -> tuple[GroupRecord, list[EpisodeRecord]]:
        barrier = asyncio.Barrier(self.group_size)
        runners = [self.make_runner(self.seed_base + index, barrier) for index in range(self.group_size)]
        started_at = time.time()
        episodes = list(await asyncio.gather(*(runner.run() for runner in runners)))  # type: ignore[attr-defined]
        finished_at = time.time()
        record = self._build_record(episodes, started_at, finished_at)
        self._persist(record, episodes)
        return record, episodes

    def _build_record(
        self,
        episodes: list[EpisodeRecord],
        started_at: float,
        finished_at: float,
    ) -> GroupRecord:
        outcomes = [bool(episode.verify.passed) for episode in episodes]
        successes = sum(1 for outcome in outcomes if outcome)
        durations = [max(0.0, episode.finished_at - episode.started_at) for episode in episodes]
        episode_started = [episode.started_at for episode in episodes] or [started_at]
        episode_finished = [episode.finished_at for episode in episodes] or [finished_at]
        makespan = max(0.0, max(episode_finished) - min(episode_started))
        median = float(statistics.median(durations)) if durations else 0.0
        straggler = max(episodes, key=lambda episode: episode.finished_at - episode.started_at) if episodes else None
        slowdown = (makespan / median) if median > 0 else 1.0
        return GroupRecord(
            group_id=self.group_id,
            task_id=self.task.id,
            seed_base=self.seed_base,
            group_size=self.group_size,
            started_at=min(episode_started),
            finished_at=max(episode_finished),
            episode_ids=[episode.episode_id for episode in episodes],
            outcomes=outcomes,
            mixed_outcome=0 < successes < len(episodes),
            group_success_rate=(successes / len(episodes)) if episodes else 0.0,
            makespan_s=round(makespan, 3),
            median_episode_s=round(median, 3),
            straggler_slowdown=round(slowdown, 3),
            straggler_episode_id=straggler.episode_id if straggler is not None else None,
            turn_timeline=gantt_rows(episodes),
        )

    def _persist(self, record: GroupRecord, episodes: list[EpisodeRecord]) -> None:
        if self.out_dir is None:
            return
        groups_dir = self.out_dir / "groups"
        groups_dir.mkdir(parents=True, exist_ok=True)
        safe_id = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in record.group_id)
        (groups_dir / f"{safe_id}.json").write_text(
            json.dumps(record.model_dump(mode="json"), indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )
        (groups_dir / f"{safe_id}.gantt.json").write_text(
            json.dumps(record.turn_timeline, indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8",
        )
