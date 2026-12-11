"""Tests for report aggregation and deterministic artifacts (synthetic run artifacts only)."""

from __future__ import annotations

import csv
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from eval_harness.models import (
    EpisodeRecord,
    GroupRecord,
    RunRecord,
    ToolCallRec,
    ToolResultRec,
    TurnRecord,
    iso,
)
from eval_harness.report import (
    CSV_COLUMNS,
    compare_runs,
    gantt_svg,
    summarize_run,
    write_csv,
    write_markdown,
)


def _turn(*, started: float, first_token: float | None, finished: float, text: str = "",
          think: str = "", tool_calls: list[ToolCallRec] | None = None,
          tool_results: list[ToolResultRec] | None = None,
          prompt_tokens: int | None = None,
          completion_tokens: int | None = None,
          turn: int = 1) -> TurnRecord:
    return TurnRecord(
        turn=turn,
        request_started_at=started,
        first_token_at=first_token,
        finished_at=finished,
        text=text,
        think=think,
        tool_calls=tool_calls or [],
        tool_results=tool_results or [],
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


def _episode(episode_id: str, task_id: str, suite: str, passed: bool, started: float,
             finished: float, turns: list[TurnRecord], *, error: str | None = None,
             trips: list[str] | None = None) -> EpisodeRecord:
    episode = EpisodeRecord(
        episode_id=episode_id,
        task_id=task_id,
        suite=suite,
        arm="baseline",
        started_at=started,
        finished_at=finished,
        turns=turns,
        error=error,
    )
    episode.verify.passed = passed
    if trips:
        episode.turns[0].trips = list(trips)
    return episode


def _two_episodes() -> list[EpisodeRecord]:
    first = _episode(
        "ep-1", "DT-001", "data_trap", True, 1000.0, 1010.0,
        [
            _turn(
                started=1000.0, first_token=1000.5, finished=1005.0, text="answer one",
                tool_calls=[ToolCallRec(id="c1", name="read_file")],
                tool_results=[
                    ToolResultRec(call_id="c1", name="read_file", ok=True, content="ok"),
                    ToolResultRec(call_id="c2", name="exec_python", ok=False,
                                  error_kind="exception", content="boom"),
                ],
                prompt_tokens=10, completion_tokens=100,
            )
        ],
        trips=["ngram-repeat"],
    )
    second = _episode(
        "ep-2", "DT-002", "data_trap", False, 1020.0, 1060.0,
        [
            _turn(
                started=1020.0, first_token=1022.0, finished=1030.0, text="answer two",
                tool_results=[ToolResultRec(call_id="c3", name="read_file", ok=True)],
                prompt_tokens=20, completion_tokens=200,
            )
        ],
    )
    return [first, second]


def _run(episodes: list[EpisodeRecord], *, run_id: str = "run-test",
         started_at: str | None = None, finished_at: str | None = None,
         fingerprint_path: str = "") -> RunRecord:
    return RunRecord(
        run_id=run_id,
        experiment="A",
        arm="baseline",
        engine="mock-engine",
        model="mock-model",
        fingerprint_path=fingerprint_path,
        started_at=started_at if started_at is not None else iso(1000),
        finished_at=finished_at if finished_at is not None else iso(1060),
        episodes=episodes,
        notes="synthetic test artifact",
    )


def test_summarize_run_computes_contract_metrics() -> None:
    summary = summarize_run(_run(_two_episodes()))

    assert summary["episodes"] == 2
    assert summary["passed"] == 1
    assert summary["failed"] == 1
    assert summary["tsr"] == 0.5
    assert summary["wall_s"] == 60.0
    assert summary["verified_passes_per_hour"] == 60.0
    assert summary["tool_calls"] == 1
    assert summary["tool_results"] == 3
    assert summary["tool_errors"] == 1
    assert summary["tool_error_rate"] == 0.3333
    assert summary["trips"] == 1
    assert summary["trips_per_episode"] == 0.5
    assert summary["p50_episode_s"] == 25.0
    assert summary["p95_episode_s"] == 38.5
    assert summary["p50_ttft_ms"] == 1250.0
    assert summary["p95_ttft_ms"] == 1925.0
    assert summary["prompt_tokens"] == 30
    assert summary["completion_tokens"] == 300
    assert summary["generation_s"] == 15.0
    assert summary["tokens_per_second"] == 20.0
    assert summary["avg_turns"] == 1.0
    assert summary["error_episodes"] == 0
    assert list(summary["by_suite"]) == ["data_trap"]
    assert summary["by_suite"]["data_trap"]["episodes"] == 2
    assert summary["by_suite"]["data_trap"]["passed"] == 1
    assert summary["by_suite"]["data_trap"]["tsr"] == 0.5
    assert list(summary["by_task"]) == ["DT-001", "DT-002"]
    assert summary["by_task"]["DT-001"]["passed"] == 1
    assert summary["by_task"]["DT-002"]["p50_episode_s"] == 40.0
    json.dumps(summary)  # report-ready: JSON safe


def test_summarize_run_groups_suites_and_uses_episode_span_fallback() -> None:
    third = _episode(
        "ep-3", "CR-001", "code_repair", True, 1070.0, 1090.0,
        [_turn(started=1070.0, first_token=None, finished=1075.0, text="fixed",
               completion_tokens=50, turn=1)],
        error="client error",
    )
    run = _run(_two_episodes() + [third], started_at="", finished_at="")

    summary = summarize_run(run)

    assert summary["episodes"] == 3
    assert summary["passed"] == 2
    assert summary["tsr"] == 0.6667
    assert summary["wall_s"] == 90.0
    assert summary["verified_passes_per_hour"] == 80.0
    assert summary["error_episodes"] == 1
    assert sorted(summary["by_suite"]) == ["code_repair", "data_trap"]
    assert summary["by_suite"]["code_repair"]["episodes"] == 1
    assert summary["by_suite"]["code_repair"]["tsr"] == 1.0
    assert summary["by_task"]["CR-001"]["suite"] == "code_repair"


def test_summarize_run_handles_empty_run() -> None:
    summary = summarize_run(RunRecord(run_id="empty", started_at="", finished_at=""))

    assert summary["episodes"] == 0
    assert summary["tsr"] == 0.0
    assert summary["verified_passes_per_hour"] == 0.0
    assert summary["tool_error_rate"] == 0.0
    assert summary["trips_per_episode"] == 0.0
    assert summary["p50_episode_s"] == 0.0
    assert summary["p95_ttft_ms"] == 0.0
    assert summary["tokens_per_second"] == 0.0
    assert summary["by_suite"] == {}
    assert summary["by_task"] == {}


def test_compare_runs_returns_markdown_ready_rows() -> None:
    second = RunRecord(
        run_id="run-empty", arm="gateway", engine="mock-engine", model="mock-model",
        started_at="", finished_at="",
    )

    rows = compare_runs([_run(_two_episodes()), second])

    assert len(rows) == 2
    assert list(rows[0]) == [
        "run_id", "experiment", "arm", "engine", "model", "episodes", "tsr",
        "verified_passes_per_hour", "tool_error_rate", "trips_per_episode",
        "p50_episode_s", "p95_episode_s", "p50_ttft_ms", "p95_ttft_ms",
        "tokens_per_second",
    ]
    assert rows[0]["run_id"] == "run-test"
    assert rows[0]["tsr"] == 0.5
    assert rows[0]["verified_passes_per_hour"] == 60.0
    assert rows[1]["run_id"] == "run-empty"
    assert rows[1]["arm"] == "gateway"
    assert rows[1]["tsr"] == 0.0
    assert rows[1]["episodes"] == 0


def test_write_markdown_has_header_tables_and_provenance(tmp_path: Path) -> None:
    fingerprint_path = tmp_path / "fingerprint.json"
    fingerprint_path.write_text('{"schema_version": "agx-fingerprint/1"}\n', encoding="utf-8")
    digest = hashlib.sha256(fingerprint_path.read_bytes()).hexdigest()
    run = _run(_two_episodes(), fingerprint_path=str(fingerprint_path))
    out = tmp_path / "reports" / "run.md"

    returned = write_markdown(run, out)

    assert returned == out
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# Run report: run-test")
    assert "| engine | mock-engine |" in text
    assert "| model | mock-model |" in text
    assert "sha256:" + digest[:16] in text
    assert "## Aggregates" in text
    assert "| tsr | 50.0% |" in text
    assert "| verified passes / hour | 60.000 |" in text
    assert "| tool error rate | 0.3333 |" in text
    assert "| p50 ttft (ms) | 1250.0 |" in text
    assert "## Per task" in text
    assert "\u2713" in text and "\u2717" in text
    assert "DT-001" in text and "DT-002" in text
    assert "## Data provenance" in text
    assert "no value is simulated" in text
    assert "synthetic test artifact" in text

    before = out.read_bytes()
    write_markdown(run, out)
    assert out.read_bytes() == before


def test_write_markdown_handles_empty_run_and_missing_fingerprint(tmp_path: Path) -> None:
    run = RunRecord(run_id="", started_at="", finished_at="", fingerprint_path="missing.json")
    out = tmp_path / "empty.md"

    write_markdown(run, out)

    text = out.read_text(encoding="utf-8")
    assert "# Run report: <unnamed>" in text
    assert "| fingerprint | n/a |" in text
    assert "| tsr | 0.0% |" in text
    assert "| verified passes / hour | 0.000 |" in text
    assert "## Data provenance" in text


def test_write_csv_is_sorted_and_parsable(tmp_path: Path) -> None:
    out = tmp_path / "task_summary.csv"

    returned = write_csv(_run(_two_episodes()), out)

    assert returned == out
    with out.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == list(CSV_COLUMNS)
    assert [row[0] for row in rows[1:]] == ["DT-001", "DT-002"]
    header = {name: index for index, name in enumerate(rows[0])}
    first = rows[1]
    assert first[header["suite"]] == "data_trap"
    assert first[header["episodes"]] == "1"
    assert first[header["passed"]] == "1"
    assert first[header["tsr"]] == "1.0"
    assert first[header["tool_errors"]] == "1"
    assert first[header["trips"]] == "1"
    assert first[header["p50_episode_s"]] == "10.0"
    assert first[header["completion_tokens"]] == "100"
    assert first[header["tokens_per_second"]] == "20.0"
    assert len(rows) == 3


def test_write_csv_empty_run(tmp_path: Path) -> None:
    out = tmp_path / "empty.csv"

    write_csv(RunRecord(run_id="empty", started_at="", finished_at=""), out)

    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines == [",".join(CSV_COLUMNS)]


def _groups() -> list[GroupRecord]:
    return [
        GroupRecord(
            group_id="g1",
            task_id="DT-001",
            episode_ids=["e1", "e2"],
            turn_timeline=[
                {"episode_id": "e1", "turn": 1, "channel": "think",
                 "start": 100.0, "end": 101.5, "ttft_ms": 100.0},
                {"episode_id": "e1", "turn": 1, "channel": "answer",
                 "start": 101.5, "end": 102.0, "ttft_ms": 100.0},
                {"episode_id": "e2", "turn": 1, "channel": "tool",
                 "start": 100.5, "end": 103.0, "ttft_ms": None},
            ],
        ),
        GroupRecord(
            group_id="g2",
            task_id="DT-002",
            episode_ids=["e3"],
            turn_timeline=[
                {"episode_id": "e3", "turn": 1, "channel": "answer",
                 "start": 100.2, "end": 100.9, "ttft_ms": 50.0},
                {"episode_id": "e3", "turn": 2, "channel": "bogus-channel",
                 "start": 101.0, "end": 101.2, "ttft_ms": None},
                {"episode_id": "e3", "turn": 2},  # missing start/end -> skipped
            ],
        ),
    ]


def test_gantt_svg_is_self_contained_valid_and_deterministic(tmp_path: Path) -> None:
    out = tmp_path / "charts" / "groups.svg"

    returned = gantt_svg(_groups(), out)

    assert returned == out
    text = out.read_text(encoding="utf-8")
    assert text.startswith("<svg")
    assert 'xmlns="http://www.w3.org/2000/svg"' in text
    assert "<script" not in text and "href=" not in text
    root = ET.fromstring(text)
    bars = root.findall(".//{http://www.w3.org/2000/svg}rect")
    assert len(bars) >= 5  # 5 timeline rows + legend swatches
    assert "e1" in text and "e3" in text

    before = out.read_bytes()
    gantt_svg(_groups(), out)
    assert out.read_bytes() == before


def test_gantt_svg_handles_empty_groups(tmp_path: Path) -> None:
    out = tmp_path / "empty.svg"

    gantt_svg([], out)

    text = out.read_text(encoding="utf-8")
    assert text.startswith("<svg")
    assert "no timeline data" in text
    ET.fromstring(text)
