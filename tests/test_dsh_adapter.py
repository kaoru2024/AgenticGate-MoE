"""Tests for the dsh trajectory adapter (no network, no GPU, synthetic fixtures)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
import zstandard as zstd

from eval_harness import dsh_adapter
from eval_harness.dsh_adapter import (
    DshAdapterError,
    LangfuseError,
    _iso_ms,
    analyze,
    decode_frames,
    export_openai_messages,
    ngram_repeats,
    parse_session,
    push_langfuse,
)
from eval_harness.models import EpisodeRecord

BASE_MS = 1_700_000_000_000

REPEATED_THINK = " ".join(["alpha beta gamma delta epsilon zeta eta theta iota kappa lam mu"] * 7)


def _record(rtype: str, seq: int, time_ms: int | None, data: dict | None = None) -> dict:
    record: dict = {"type": rtype, "seq": seq}
    if time_ms is not None:
        record["time"] = time_ms
    if data is not None:
        record["data"] = data
    return record


def _frame(records: list[dict]) -> bytes:
    payload = "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"
    return zstd.ZstdCompressor().compress(payload.encode("utf-8"))


def _session_records() -> list[dict]:
    return [
        {
            "type": "session",
            "version": 4,
            "id": "session-test",
            "createdAt": BASE_MS - 1000,
            "cwd": "C:\\work",
            "agentPreset": "standard",
        },
        _record("request/context", 1, BASE_MS + 0, {"provider": "mock-provider", "model": "test-model-1"}),
        _record("turn/start", 2, BASE_MS + 1000, {"turn": 1}),
        _record("system/message", 3, BASE_MS + 1001, {
            "turn": 1, "step": 1,
            "message": {"role": "system", "content": [{"type": "text", "text": "You are a test agent."}]},
        }),
        _record("step/start", 4, BASE_MS + 1002, {"turn": 1, "step": 1}),
        _record("user/message", 5, BASE_MS + 1003, {
            "role": "user", "source": {"kind": "user"},
            "content": [{"type": "text", "text": "find the bug"}],
        }),
        _record("user/message", 6, BASE_MS + 1004, {
            "role": "user", "source": {"kind": "time-context"},
            "content": [{"type": "text", "text": "Current time is 2026-12-09T08:00:00Z"}],
        }),
        _record("assistant/message", 7, BASE_MS + 3000, {
            "turn": 1, "step": 1,
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "reasoning", "text": "I should inspect the file first."},
                    {"type": "text", "text": "Let me look."},
                    {"type": "tool-call", "id": "c1", "name": "read_file",
                     "arguments": "{\"path\": \"a.py\"}"},
                ],
                "source": {"kind": "model", "replayState": {"response": {"stopReason": "toolUse"}}},
            },
            "usage": {"inputTokens": 11, "outputTokens": 7, "totalTokens": 18},
            "stream": [
                {"type": "chunk", "time": BASE_MS + 1500, "chunk": {"type": "block-start", "index": 0}},
                {"type": "reasoning-chunks", "time0": BASE_MS + 1600, "index": 0, "texts": ["I should"]},
                {"type": "text-chunks", "time0": BASE_MS + 2000, "index": 1, "texts": ["Let me look."]},
            ],
        }),
        _record("tool/call", 8, BASE_MS + 3001, {
            "turn": 1, "step": 1, "callId": "c1", "name": "read_file",
            "arguments": "{\"path\": \"a.py\"}",
        }),
        _record("tool/result", 9, BASE_MS + 4000, {
            "turn": 1, "step": 1,
            "message": {"role": "tool", "toolCallId": "c1", "isError": False,
                        "content": [{"type": "text", "text": "print(1)"}]},
        }),
        _record("step/end", 10, BASE_MS + 5000, {"turn": 1, "step": 1}),
        {"type": "mystery/event", "seq": 11, "time": BASE_MS + 5200, "data": {"unknown": True}},
        {"type": "noise"},
    ]


def _session_records_tail() -> list[dict]:
    return [
        _record("step/start", 12, BASE_MS + 10000, {"turn": 1, "step": 2}),
        _record("assistant/message", 13, BASE_MS + 13000, {
            "turn": 1, "step": 2,
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "reasoning", "text": REPEATED_THINK},
                    {"type": "text", "text": "The bug is on line 1."},
                ],
                "source": {"kind": "model", "replayState": {"response": {"stopReason": "stop"}}},
            },
            "usage": {"inputTokens": 5, "outputTokens": 3},
        }),
        _record("step/end", 14, BASE_MS + 14000, {"turn": 1, "step": 2}),
        "this is not json",
        _record("turn/end", 15, BASE_MS + 15000, {"turn": 1, "reason": {"kind": "completed"}}),
        _record("turn/start", 16, BASE_MS + 20000, {"turn": 2}),
        _record("step/start", 17, BASE_MS + 20001, {"turn": 2, "step": 1}),
        _record("user/message", 18, BASE_MS + 20002, {
            "role": "user", "source": {"kind": "user"},
            "content": [{"type": "text", "text": "now fix it"}],
        }),
        _record("assistant/message", 19, BASE_MS + 22000, {
            "turn": 2, "step": 1,
            "message": {
                "role": "assistant",
                "content": [{"type": "tool-call", "id": "c2", "name": "write_file",
                             "arguments": "{\"path\": \"a.py\", \"content\": \"print(2)\"}"}],
                "source": {"kind": "model", "replayState": {"response": {"stopReason": "toolUse"}}},
            },
            "usage": {"inputTokens": 20, "outputTokens": 9},
        }),
        _record("tool/call", 20, BASE_MS + 22001, {
            "turn": 2, "step": 1, "callId": "c2", "name": "write_file",
            "arguments": "{\"path\": \"a.py\", \"content\": \"print(2)\"}",
        }),
        _record("tool/result", 21, BASE_MS + 23000, {
            "turn": 2, "step": 1, "error": {"name": "WriteDeniedError", "code": "WRITE_DENIED"},
            "message": {"role": "tool", "toolCallId": "c2", "isError": True,
                        "content": [{"type": "text", "text": "Error: write denied"}]},
        }),
        _record("step/end", 22, BASE_MS + 24000, {"turn": 2, "step": 1}),
        _record("step/start", 23, BASE_MS + 30000, {"turn": 2, "step": 2}),
    ]


def _write_session(path: Path, *, truncate_tail: bool = True) -> Path:
    first = _frame(_session_records())
    second = _frame(_session_records_tail())
    tail = _frame([_record("user/message", 24, BASE_MS + 31000, {
        "role": "user", "source": {"kind": "user"}, "content": [{"type": "text", "text": "partial"}]},
    )])
    if truncate_tail:
        tail = tail[: max(1, len(tail) // 3)]
    path.write_bytes(first + second + tail)
    return path


def test_decode_frames_reads_concatenated_frames_and_tolerates_truncation(tmp_path: Path) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")

    records = decode_frames(path)

    assert len(records) >= 25
    assert all(isinstance(record, dict) for record in records)
    assert any(record.get("type") == "session" for record in records)
    assert not any(record.get("type") == "noise" and "time" in record for record in records)


def test_decode_frames_missing_and_empty_files(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        decode_frames(tmp_path / "missing.zstd")

    empty = tmp_path / "empty.zstd"
    empty.write_bytes(b"")
    assert decode_frames(empty) == []


def test_parse_session_maps_dsh_turns_and_steps(tmp_path: Path) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")

    episodes = parse_session(path)

    assert len(episodes) == 2
    first, second = episodes
    assert isinstance(first, EpisodeRecord)
    assert first.suite == "dsh"
    assert first.session_id == "session-test"
    assert first.episode_id == "session-test-turn01"
    assert first.engine == "mock-provider"
    assert first.model == "test-model-1"
    assert first.arm == "dsh"
    assert first.error is None
    assert len(first.turns) == 2
    assert len(second.turns) == 1
    # the empty in-flight step shell of the truncated turn is not a turn record
    assert second.tags["steps"] == 1
    assert second.tags["truncated"] is True
    assert second.error == "truncated: no turn/end record"

    first_turn, second_turn = first.turns
    assert first_turn.turn == 1
    assert second_turn.turn == 2
    assert first_turn.text == "Let me look."
    assert first_turn.think == "I should inspect the file first."
    assert first_turn.finish_reason == "toolUse"
    assert first_turn.prompt_tokens == 11
    assert first_turn.completion_tokens == 7
    assert first_turn.ttft_ms == 598.0
    assert first_turn.total_ms == 3998.0
    assert [call.id for call in first_turn.tool_calls] == ["c1"]
    assert first_turn.tool_calls[0].name == "read_file"
    assert first_turn.tool_calls[0].parsed_arguments == {"path": "a.py"}
    assert len(first_turn.tool_results) == 1
    assert first_turn.tool_results[0].ok is True
    assert first_turn.tool_results[0].duration_ms == 999.0
    assert second_turn.total_ms == 4000.0
    assert second_turn.tool_calls == []
    assert first.duration_s == 14.0
    assert second.duration_s == 10.0
    assert first.tags["user_messages"] == [
        {"source": "user", "text": "find the bug"},
        {"source": "time-context", "text": "Current time is 2026-12-09T08:00:00Z"},
    ]
    assert first.tags["system_messages"] == ["You are a test agent."]
    assert second.tags["user_messages"] == [{"source": "user", "text": "now fix it"}]

    error_result = second.turns[0].tool_results[0]
    assert error_result.ok is False
    assert error_result.error_kind == "WriteDeniedError"
    assert second.tool_errors == 1


def test_parse_session_with_no_turn_records_returns_empty(tmp_path: Path) -> None:
    path = tmp_path / "session.v4.jsonl.zstd"
    path.write_bytes(_frame([{"type": "session", "version": 4, "id": "session-empty"}]))

    assert parse_session(path) == []


def test_export_openai_messages_builds_replay_corpus(tmp_path: Path) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")
    episodes = parse_session(path)
    out = tmp_path / "replay" / "corpus.jsonl"

    returned = export_openai_messages(episodes, out)

    assert returned == out
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    corpus = [json.loads(line) for line in lines]
    assert corpus[0]["episode_id"] == "session-test-turn01"
    assert corpus[0]["turn"] == 1
    messages = corpus[0]["messages"]
    assert [message["role"] for message in messages[:4]] == ["system", "user", "assistant", "tool"]
    assert messages[0]["content"] == "You are a test agent."
    assert messages[1]["content"] == "find the bug"
    assert "Current time is" not in json.dumps(corpus[0])
    assistant = messages[2]
    assert assistant["content"] == "Let me look."
    assert assistant["reasoning_content"] == "I should inspect the file first."
    assert assistant["tool_calls"][0]["id"] == "c1"
    assert assistant["tool_calls"][0]["function"]["name"] == "read_file"
    assert messages[3]["tool_call_id"] == "c1"
    assert corpus[1]["messages"][-1]["role"] == "tool"

    before = out.read_bytes()
    export_openai_messages(episodes, out)
    assert out.read_bytes() == before


def test_analyze_reports_rates_latency_and_repetition(tmp_path: Path) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")
    episodes = parse_session(path)

    stats = analyze(episodes)

    assert stats["episodes"] == 2
    assert stats["turns"] == 3
    assert stats["tool_calls"] == 2
    assert stats["tool_results"] == 2
    assert stats["tool_errors"] == 1
    assert stats["tool_error_rate"] == 0.5
    assert stats["truncated_episodes"] == 1
    assert stats["ngram_repeats_detected"] >= 1
    assert stats["ngram_examples"]
    think_chars = sum(len(turn.think) for turn in (turn for ep in episodes for turn in ep.turns))
    answer_chars = sum(len(turn.text) for turn in (turn for ep in episodes for turn in ep.turns))
    assert stats["think_chars"] == think_chars
    assert stats["answer_chars"] == answer_chars
    assert stats["think_char_ratio"] == stats["think_ratio"]
    assert stats["think_char_ratio"] == round(think_chars / (think_chars + answer_chars), 4)
    assert stats["p50_turn_ms"] == 3999.0
    assert stats["p95_turn_ms"] == 3999.9
    assert stats["total_turn_s"] == 11.997
    assert stats["p50_turn_latency_s"] == 3.999
    json.dumps(stats)  # JSON-safe


def test_analyze_handles_empty_input() -> None:
    stats = analyze([])

    assert stats["episodes"] == 0
    assert stats["tool_error_rate"] == 0.0
    assert stats["think_char_ratio"] == 0.0
    assert stats["p50_turn_ms"] == 0.0
    assert stats["ngram_repeats_detected"] == 0


def test_ngram_repeats_detects_threshold_and_honours_window() -> None:
    text = " ".join(["one two three four five six seven eight nine ten eleven twelve"] * 6)

    detections = ngram_repeats(text, n=12, threshold=6)

    assert detections
    assert detections[0][1] >= 6
    assert "one two three" in detections[0][0]
    assert ngram_repeats(text, n=12, threshold=7) == []
    assert ngram_repeats(text, n=12, threshold=6, window_chars=10) == []
    assert ngram_repeats("short text", n=12) == []
    assert ngram_repeats("", n=12) == []


def test_iso_ms_formats_utc_milliseconds() -> None:
    assert _iso_ms(1_700_000_000.123) == "2023-11-14T22:13:20.123Z"
    assert _iso_ms(None) is None


def test_push_langfuse_sends_batched_events_via_rest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")
    episodes = parse_session(path)
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(207, json={"errors": []})

    monkeypatch.setattr(dsh_adapter, "_TRANSPORT", httpx.MockTransport(handler))

    result = push_langfuse(episodes, "http://langfuse.local/", "pk-test", "sk-test")

    assert result["traces"] == 2
    assert result["generations"] == 3
    assert result["events"] == 5
    assert result["status_code"] == 207
    assert result["ok"] is True
    assert captured["method"] == "POST"
    assert captured["url"] == "http://langfuse.local/api/public/ingestion"
    expected = "Basic " + base64.b64encode(b"pk-test:sk-test").decode("ascii")
    assert captured["auth"] == expected
    batch = captured["body"]["batch"]
    assert [event["type"] for event in batch].count("trace-create") == 2
    assert [event["type"] for event in batch].count("generation-create") == 3
    assert all("id" in event and "body" in event for event in batch)
    generation = next(event for event in batch if event["type"] == "generation-create")
    assert generation["body"]["traceId"] == "session-test-turn01"
    assert generation["body"]["startTime"].endswith("Z")
    assert generation["body"]["usage"]["input"] == 11


def test_push_langfuse_requires_credentials_and_host(tmp_path: Path) -> None:
    with pytest.raises(LangfuseError):
        push_langfuse([], "", "pk", "sk")
    with pytest.raises(LangfuseError):
        push_langfuse([], "http://langfuse.local", "", "sk")

    result = push_langfuse([], "http://langfuse.local", "pk", "sk")
    assert result == {"traces": 0, "generations": 0, "events": 0, "ok": True,
                      "status_code": 0, "errors": []}


def test_push_langfuse_raises_on_http_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write_session(tmp_path / "session.v4.jsonl.zstd")
    episodes = parse_session(path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    monkeypatch.setattr(dsh_adapter, "_TRANSPORT", httpx.MockTransport(handler))

    with pytest.raises(LangfuseError, match="HTTP 503"):
        push_langfuse(episodes, "http://langfuse.local", "pk", "sk")


def test_dsh_adapter_error_is_a_value_error() -> None:
    assert issubclass(DshAdapterError, ValueError)
