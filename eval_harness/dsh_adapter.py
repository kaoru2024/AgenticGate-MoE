"""Adapter for dsh (DeepSeek Harness) trajectories.

dsh appends to 'session.v4.jsonl.zstd' by *concatenating* zstd frames; each frame carries UTF-8
JSONL records of the shape '{"type", "seq", "time" (epoch ms), "data"}'.  Record types include
'session', 'turn/start', 'turn/end', 'step/start', 'step/end', 'user/message',
'assistant/message', 'tool/call', 'tool/result', 'request/context', 'system/message',
'job/registered' and more.  Assistant content blocks are '{"type": "text"}',
'{"type": "reasoning"}' (hidden thinking) and '{"type": "tool-call", "id", "name",
"arguments" (JSON string)}'; tool results live in 'data.message' with 'toolCallId' and a
'content' block list, plus 'isError' / 'data.error'.

Mapping onto the shared harness models (eval_harness/models.py):

* one dsh **turn** -> one 'EpisodeRecord' (episode boundary; parse_session returns one record per
  turn that contains at least one model step),
* one dsh **step** -> one 'TurnRecord' (a step is exactly one model request/response, which is the
  harness's turn granularity), with that step's tool calls and tool results attached,
* 'assistant/message' 'reasoning' blocks -> 'TurnRecord.think', 'text' blocks -> '.text',
* token usage ('data.usage') -> 'prompt_tokens' / 'completion_tokens' / 'usage',
* per-stream 'time0' (epoch ms) timestamps -> 'first_token_at' so TTFT can be derived.

Files here also expose the replay/observability surface used by 'agx replay dsh' and
'agx export langfuse': decode_frames, export_openai_messages, analyze and push_langfuse.
Everything degrades gracefully: unknown record types are skipped, truncated frames keep the valid
prefix and records with no 'time' are still parsed.

The adapter is read-only with respect to the trajectory; it never imports 'gateway'.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import zstandard as zstd

from eval_harness.models import (
    EpisodeRecord,
    ToolCallRec,
    ToolResultRec,
    TurnRecord,
)

# User-visible message sources exported into the replay corpus.  Runtime injections
# (time-context, tool-jobs, subagent-settled, skill-catalog) are harness bookkeeping.
USER_MESSAGE_SOURCES = frozenset({"user", "user-approval"})

# Tests inject an httpx.MockTransport here; production keeps None (default transport).
_TRANSPORT: Any = None


class DshAdapterError(ValueError):
    """Raised when a dsh trajectory file cannot be read at all."""


class LangfuseError(RuntimeError):
    """Raised when the Langfuse ingestion request fails."""


class DshEpisode(EpisodeRecord):
    """EpisodeRecord for a dsh turn (suite is not a data-trap/code-repair suite)."""

    suite: str = "dsh"
    session_id: str = ""


# --------------------------------------------------------------------------- decoding


def _parse_jsonl(chunk: bytes) -> list[dict]:
    """Parse one decompressed chunk into JSON objects, silently dropping malformed lines."""
    if not chunk:
        return []
    records: list[dict] = []
    for raw in chunk.decode("utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def decode_frames(path: str | Path) -> list[dict]:
    """Decode all concatenated zstd frames of a dsh session file into records.

    Truncated or corrupt trailing frames are tolerated: the valid prefix is returned.
    """
    data = Path(path).read_bytes()
    if not data:
        return []
    records: list[dict] = []
    rest = data
    dctx = zstd.ZstdDecompressor()
    while rest:
        decompressor = dctx.decompressobj()
        try:
            chunk = decompressor.decompress(rest)
        except zstd.ZstdError:
            break  # corrupt/truncated tail: keep the valid prefix
        records.extend(_parse_jsonl(chunk))
        if not decompressor.eof:
            break  # truncated frame: partial line was already skipped if invalid
        rest = decompressor.unused_data
    return records


# --------------------------------------------------------------------------- small helpers


def _ms(value: Any) -> float | None:
    """Epoch milliseconds (int/float/str) -> epoch seconds; None when absent/invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value) / 1000.0
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text_of(content: Any) -> str:
    """Flatten a dsh content list (or string) into plain text."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            text = block.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts)


def _json_str(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "{}"
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _parsed_args(value: Any) -> dict | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _iso_ms(ts: float | None) -> str | None:
    """Epoch seconds -> ISO-8601 UTC with millisecond precision (Langfuse format)."""
    if ts is None:
        return None
    seconds = int(ts)
    millis = int(round((ts - seconds) * 1000.0))
    if millis >= 1000:
        seconds += 1
        millis -= 1000
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds)) + f".{millis:03d}Z"


# --------------------------------------------------------------------------- session parsing


@dataclass
class _StepBuilder:
    number: int
    start_s: float | None = None
    end_s: float | None = None
    first_token_s: float | None = None
    touched_s: float | None = None
    texts: list[str] = field(default_factory=list)
    thinks: list[str] = field(default_factory=list)
    calls: dict[str, ToolCallRec] = field(default_factory=dict)
    call_times: dict[str, float] = field(default_factory=dict)
    results: list[ToolResultRec] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str | None = None

    def touch(self, ts: float | None) -> None:
        if ts is not None and (self.touched_s is None or ts > self.touched_s):
            self.touched_s = ts


@dataclass
class _TurnBuilder:
    number: int
    start_s: float | None = None
    end_s: float | None = None
    reason: str | None = None
    touched_s: float | None = None
    record_count: int = 0
    steps: dict[int, _StepBuilder] = field(default_factory=dict)
    user_messages: list[dict] = field(default_factory=list)
    system_messages: list[str] = field(default_factory=list)

    def touch(self, ts: float | None) -> None:
        if ts is not None and (self.touched_s is None or ts > self.touched_s):
            self.touched_s = ts

    def step(self, number: int) -> _StepBuilder:
        builder = self.steps.get(number)
        if builder is None:
            builder = _StepBuilder(number)
            self.steps[number] = builder
        return builder


def _step_number(data: dict, last_step: int | None) -> int:
    value = data.get("step")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return last_step if last_step is not None else 1


def _episode_from_turn(turn: _TurnBuilder, *, path: Path, session_id: str, session_version: Any,
                       cwd: str, agent_preset: str, provider: str, model: str) -> DshEpisode | None:
    turn_records: list[TurnRecord] = []
    position = 0
    for step_no in sorted(turn.steps):
        step = turn.steps[step_no]
        if not (step.texts or step.thinks or step.calls or step.results):
            continue  # in-flight/empty step shell (e.g. a truncated session still writing)
        position += 1
        started = step.start_s if step.start_s is not None else (step.touched_s or turn.start_s or 0.0)
        finished = step.end_s if step.end_s is not None else (step.touched_s or started)
        if finished < started:
            finished = started
        turn_records.append(
            TurnRecord(
                turn=position,
                request_started_at=started,
                first_token_at=step.first_token_s,
                finished_at=finished,
                text="\n".join(text for text in step.texts if text),
                think="\n".join(text for text in step.thinks if text),
                tool_calls=list(step.calls.values()),
                tool_results=list(step.results),
                prompt_tokens=_int_or_none(step.usage.get("inputTokens")),
                completion_tokens=_int_or_none(step.usage.get("outputTokens")),
                finish_reason=step.finish_reason,
                usage={**step.usage, "dsh_turn": turn.number, "dsh_step": step_no},
            )
        )
    if not turn_records and not turn.system_messages and not turn.user_messages:
        return None  # empty turn shell: nothing to replay

    started = turn.start_s
    if started is None and turn_records:
        started = turn_records[0].request_started_at
    if started is None:
        started = turn.touched_s or 0.0
    finished = turn.end_s if turn.end_s is not None else (turn.touched_s or started)
    if finished < started:
        finished = started
    truncated = turn.end_s is None
    error: str | None = None
    if truncated:
        error = "truncated: no turn/end record"
    elif turn.reason and turn.reason != "completed":
        error = "turn ended: " + turn.reason

    tool_calls = sum(len(record.tool_calls) for record in turn_records)
    tool_errors = sum(1 for record in turn_records for result in record.tool_results if not result.ok)
    tags: dict[str, Any] = {
        "source": "dsh",
        "session_id": session_id,
        "session_version": session_version,
        "cwd": cwd,
        "agent_preset": agent_preset,
        "dsh_turn": turn.number,
        "steps": len(turn_records),
        "record_count": turn.record_count,
        "turn_reason": turn.reason,
        "truncated": truncated,
        "user_messages": list(turn.user_messages),
        "system_messages": list(turn.system_messages),
        "provider": provider,
        "model": model,
        "tool_calls": tool_calls,
        "tool_errors": tool_errors,
    }
    return DshEpisode(
        episode_id=f"{session_id}-turn{turn.number:02d}",
        run_id="",
        task_id=session_id,
        arm="dsh",
        engine=provider,
        model=model,
        started_at=started,
        finished_at=finished,
        turns=turn_records,
        error=error,
        trace_path=str(path),
        tags=tags,
        session_id=session_id,
    )


def parse_session(path: str | Path) -> list[EpisodeRecord]:
    """Parse a dsh 'session.v4.jsonl.zstd' into one EpisodeRecord per turn."""
    path = Path(path)
    records = decode_frames(path)
    if not records:
        return []

    session: dict = next((record for record in records if record.get("type") == "session"), {})
    session_id = str(session.get("id") or path.stem)
    session_version = session.get("version")
    cwd = str(session.get("cwd") or "")
    agent_preset = str(session.get("agentPreset") or "")

    provider = ""
    model = ""
    for record in records:
        if record.get("type") == "request/context":
            data = record.get("data") if isinstance(record.get("data"), dict) else {}
            provider = str(data.get("provider") or "")
            model = str(data.get("model") or "")
            break

    turns: dict[int, _TurnBuilder] = {}
    current: int | None = None
    last_step: int | None = None
    for record in records:
        rtype = record.get("type") or ""
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        ts = _ms(record.get("time"))
        turn_no = data.get("turn")
        if rtype == "turn/start":
            if isinstance(turn_no, int) and not isinstance(turn_no, bool):
                current = turn_no
            else:
                current = (max(turns) + 1) if turns else 1
            builder = turns.get(current)
            if builder is None:
                builder = turns[current] = _TurnBuilder(current)
            builder.start_s = ts if ts is not None else builder.start_s
            builder.record_count += 1
            builder.touch(ts)
            last_step = None
            continue
        if isinstance(turn_no, int) and not isinstance(turn_no, bool):
            current = turn_no
        if current is None:
            continue  # records before the first turn belong to the session envelope
        builder = turns.get(current)
        if builder is None:
            builder = turns[current] = _TurnBuilder(current)
        builder.record_count += 1
        builder.touch(ts)

        if rtype == "turn/end":
            builder.end_s = ts if ts is not None else builder.end_s
            reason = data.get("reason")
            if isinstance(reason, dict):
                kind = reason.get("kind")
                builder.reason = str(kind) if kind is not None else None
            elif reason is not None:
                builder.reason = str(reason)
        elif rtype == "user/message":
            source = data.get("source") if isinstance(data.get("source"), dict) else {}
            builder.user_messages.append(
                {"source": str(source.get("kind") or ""), "text": _text_of(data.get("content"))}
            )
        elif rtype == "system/message":
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            text = _text_of(message.get("content"))
            if text:
                builder.system_messages.append(text)
        elif rtype == "assistant/message":
            step_no = _step_number(data, last_step)
            last_step = step_no
            step = builder.step(step_no)
            step.touch(ts)
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text":
                    step.texts.append(str(block.get("text") or ""))
                elif block_type in ("reasoning", "thinking", "think"):
                    step.thinks.append(str(block.get("text") or ""))
                elif block_type == "tool-call":
                    call_id = str(block.get("id") or "")
                    key = call_id or f"_anon{len(step.calls)}"
                    step.calls[key] = ToolCallRec(
                        id=call_id,
                        name=str(block.get("name") or ""),
                        arguments=_json_str(block.get("arguments")),
                        parsed_arguments=_parsed_args(block.get("arguments")),
                    )
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            if usage:
                step.usage.update(usage)
            source = message.get("source") if isinstance(message.get("source"), dict) else {}
            replay = source.get("replayState") if isinstance(source.get("replayState"), dict) else {}
            response = replay.get("response") if isinstance(replay.get("response"), dict) else {}
            if response.get("stopReason") is not None:
                step.finish_reason = str(response.get("stopReason"))
            stream = data.get("stream") if isinstance(data.get("stream"), list) else []
            for chunk in stream:
                if not isinstance(chunk, dict):
                    continue
                token_ts = _ms(chunk.get("time0"))
                if token_ts is not None and (step.first_token_s is None or token_ts < step.first_token_s):
                    step.first_token_s = token_ts
        elif rtype == "tool/call":
            step_no = _step_number(data, last_step)
            last_step = step_no
            step = builder.step(step_no)
            step.touch(ts)
            call_id = str(data.get("callId") or "")
            key = call_id or f"_anon{len(step.calls)}"
            existing = step.calls.get(key)
            arguments = _json_str(data.get("arguments"))
            step.calls[key] = ToolCallRec(
                id=call_id,
                name=str(data.get("name") or (existing.name if existing else "")),
                arguments=arguments,
                parsed_arguments=_parsed_args(data.get("arguments")),
            )
            if ts is not None:
                step.call_times[call_id] = ts
        elif rtype == "tool/result":
            step_no = _step_number(data, last_step)
            last_step = step_no
            step = builder.step(step_no)
            step.touch(ts)
            message = data.get("message") if isinstance(data.get("message"), dict) else {}
            source = message.get("source") if isinstance(message.get("source"), dict) else {}
            call_id = str(message.get("toolCallId") or source.get("callId") or "")
            error = data.get("error") if isinstance(data.get("error"), dict) else None
            is_error = bool(message.get("isError")) or bool(error)
            call = step.calls.get(call_id)
            call_time = step.call_times.get(call_id)
            duration_ms = round((ts - call_time) * 1000.0, 2) if (ts is not None and call_time is not None) else 0.0
            error_kind: str | None = None
            if is_error:
                error_kind = str((error or {}).get("name") or (error or {}).get("code") or "tool_error")
            step.results.append(
                ToolResultRec(
                    call_id=call_id,
                    name=call.name if call else "",
                    ok=not is_error,
                    content=_text_of(message.get("content")),
                    duration_ms=duration_ms,
                    error_kind=error_kind,
                )
            )
        elif rtype == "step/start":
            step_no = _step_number(data, last_step)
            last_step = step_no
            step = builder.step(step_no)
            if ts is not None:
                step.start_s = ts
            step.touch(ts)
        elif rtype == "step/end":
            step_no = _step_number(data, last_step)
            step = builder.step(step_no)
            if ts is not None:
                step.end_s = ts
            step.touch(ts)
        # every other record type is intentionally ignored

    episodes: list[EpisodeRecord] = []
    for turn_no in sorted(turns):
        episode = _episode_from_turn(
            turns[turn_no],
            path=path,
            session_id=session_id,
            session_version=session_version,
            cwd=cwd,
            agent_preset=agent_preset,
            provider=provider,
            model=model,
        )
        if episode is not None:
            episodes.append(episode)
    return episodes


# --------------------------------------------------------------------------- replay export


def _episode_messages(episode: EpisodeRecord) -> list[dict]:
    messages: list[dict] = []
    for text in episode.tags.get("system_messages") or []:
        if text:
            messages.append({"role": "system", "content": text})
    for item in episode.tags.get("user_messages") or []:
        if not isinstance(item, dict):
            continue
        if item.get("source") in USER_MESSAGE_SOURCES and item.get("text"):
            messages.append({"role": "user", "content": item["text"]})
    for index, turn in enumerate(episode.turns, start=1):
        assistant: dict[str, Any] = {"role": "assistant", "content": turn.text or None}
        if turn.think:
            assistant["reasoning_content"] = turn.think
        if turn.tool_calls:
            assistant["tool_calls"] = [
                {
                    "id": call.id or f"call-{index}-{position}",
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for position, call in enumerate(turn.tool_calls, start=1)
            ]
        messages.append(assistant)
        for result in turn.tool_results:
            tool_message: dict[str, Any] = {
                "role": "tool",
                "tool_call_id": result.call_id,
                "content": result.content,
            }
            if result.name:
                tool_message["name"] = result.name
            messages.append(tool_message)
    return messages


def export_openai_messages(episodes: list[EpisodeRecord], path: Path) -> Path:
    """Write a JSONL replay corpus: one self-contained OpenAI-style conversation per episode."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for episode in episodes:
        payload = {
            "episode_id": episode.episode_id,
            "session_id": episode.tags.get("session_id") or episode.task_id,
            "task_id": episode.task_id,
            "turn": episode.tags.get("dsh_turn"),
            "model": episode.model,
            "engine": episode.engine,
            "started_at": episode.started_at,
            "finished_at": episode.finished_at,
            "messages": _episode_messages(episode),
        }
        lines.append(json.dumps(payload, ensure_ascii=False))
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- analysis


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    position = (len(ordered) - 1) * (pct / 100.0)
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return round(ordered[low], 3)
    fraction = position - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * fraction, 3)


def ngram_repeats(text: str, *, n: int = 12, threshold: int = 6,
                  window_chars: int = 20_000) -> list[tuple[str, int]]:
    """Local loop detector: word n-grams occurring at least 'threshold' times.

    Only the tail 'window_chars' characters are scanned, mirroring the gateway's bounded loop
    breaker window.  Returns '(ngram, occurrences)' sorted by decreasing count then ngram.
    """
    if not text or n <= 0 or threshold <= 1:
        return []
    window = text[-window_chars:] if window_chars and len(text) > window_chars else text
    tokens = window.split()
    if len(tokens) < n:
        return []
    counts: Counter[tuple[str, ...]] = Counter(
        tuple(tokens[index:index + n]) for index in range(len(tokens) - n + 1)
    )
    repeated = [(" ".join(gram), count) for gram, count in counts.items() if count >= threshold]
    repeated.sort(key=lambda item: (-item[1], item[0]))
    return repeated


def analyze(episodes: list[EpisodeRecord]) -> dict:
    """Offline quality signals for a parsed dsh session (deterministic, JSON-safe)."""
    turns = [turn for episode in episodes for turn in episode.turns]
    results = [result for turn in turns for result in turn.tool_results]
    errors = [result for result in results if not result.ok]
    think_chars = sum(len(turn.think) for turn in turns)
    answer_chars = sum(len(turn.text) for turn in turns)
    total_chars = think_chars + answer_chars
    turn_ms = [turn.total_ms for turn in turns]

    detections = 0
    examples: Counter[tuple[str, str]] = Counter()
    for turn in turns:
        for channel, text in (("think", turn.think), ("answer", turn.text)):
            for ngram, count in ngram_repeats(text):
                detections += 1
                examples[(ngram, channel)] = max(examples[(ngram, channel)], count)
    example_rows = [
        {"ngram": ngram, "count": count, "channel": channel}
        for (ngram, channel), count in sorted(
            examples.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
        )[:5]
    ]

    p50 = _percentile(turn_ms, 50)
    p95 = _percentile(turn_ms, 95)
    think_ratio = round(think_chars / total_chars, 4) if total_chars else 0.0
    return {
        "episodes": len(episodes),
        "turns": len(turns),
        "episodes_with_tool_calls": sum(1 for episode in episodes if episode.tool_calls),
        "tool_calls": sum(len(turn.tool_calls) for turn in turns),
        "tool_results": len(results),
        "tool_errors": len(errors),
        "tool_error_rate": round(len(errors) / len(results), 4) if results else 0.0,
        "think_chars": think_chars,
        "answer_chars": answer_chars,
        "think_char_ratio": think_ratio,
        "think_ratio": think_ratio,
        "ngram_repeats_detected": detections,
        "ngram_examples": example_rows,
        "p50_turn_ms": p50,
        "p95_turn_ms": p95,
        "p50_turn_latency_s": round(p50 / 1000.0, 3),
        "p95_turn_latency_s": round(p95 / 1000.0, 3),
        "total_turn_s": round(sum(turn_ms) / 1000.0, 3),
        "truncated_episodes": sum(
            1 for episode in episodes if str(episode.error or "").startswith("truncated")
        ),
    }


# --------------------------------------------------------------------------- Langfuse export


def _langfuse_events(episodes: list[EpisodeRecord]) -> list[dict]:
    events: list[dict] = []
    for episode in episodes:
        trace_id = episode.episode_id
        session_id = str(episode.tags.get("session_id") or episode.task_id)
        turn_number = episode.tags.get("dsh_turn")
        metadata = {
            "source": "dsh",
            "session_id": session_id,
            "turn": turn_number,
            "arm": episode.arm,
            "engine": episode.engine,
            "model": episode.model,
            "steps": len(episode.turns),
            "tool_calls": episode.tool_calls,
            "tool_errors": episode.tool_errors,
            "truncated": bool(episode.tags.get("truncated")),
            "error": episode.error,
        }
        events.append(
            {
                "id": "trace-" + trace_id,
                "type": "trace-create",
                "timestamp": _iso_ms(episode.started_at),
                "body": {
                    "id": trace_id,
                    "name": f"dsh:{session_id}:turn{turn_number}",
                    "timestamp": _iso_ms(episode.started_at),
                    "metadata": metadata,
                    "tags": ["dsh", episode.arm, f"engine:{episode.engine or 'unknown'}"],
                },
            }
        )
        for turn in episode.turns:
            events.append(
                {
                    "id": f"generation-{trace_id}-{turn.turn}",
                    "type": "generation-create",
                    "timestamp": _iso_ms(turn.request_started_at),
                    "body": {
                        "id": f"{trace_id}:turn-{turn.turn}",
                        "traceId": trace_id,
                        "name": f"turn-{turn.turn}",
                        "startTime": _iso_ms(turn.request_started_at),
                        "endTime": _iso_ms(turn.finished_at),
                        "model": episode.model or "unknown",
                        "input": {"turn": turn.turn, "tool_results": len(turn.tool_results)},
                        "output": {
                            "content": turn.text or None,
                            "reasoning_chars": len(turn.think),
                            "tool_calls": [call.name for call in turn.tool_calls],
                        },
                        "usage": {
                            "input": turn.prompt_tokens or 0,
                            "output": turn.completion_tokens or 0,
                            "total": (turn.prompt_tokens or 0) + (turn.completion_tokens or 0),
                            "unit": "TOKENS",
                        },
                        "metadata": {
                            "turn": turn.turn,
                            "first_token_ms": turn.ttft_ms,
                            "finish_reason": turn.finish_reason,
                            "tool_errors": sum(1 for result in turn.tool_results if not result.ok),
                            "trips": list(turn.trips),
                        },
                    },
                }
            )
    return events


def push_langfuse(episodes: list[EpisodeRecord], host: str, public_key: str,
                  secret_key: str) -> dict:
    """Push episodes to the Langfuse ingestion API; returns event counts.

    Raises LangfuseError when the host is unreachable or answers with an HTTP error.
    """
    host = (host or "").strip().rstrip("/")
    if not host:
        raise LangfuseError("langfuse host is empty")
    if not public_key or not secret_key:
        raise LangfuseError("langfuse public_key and secret_key are required")
    events = _langfuse_events(episodes)
    if not events:
        return {"traces": 0, "generations": 0, "events": 0, "ok": True,
                "status_code": 0, "errors": []}
    url = host + "/api/public/ingestion"
    try:
        with httpx.Client(transport=_TRANSPORT, timeout=30.0,
                          auth=httpx.BasicAuth(public_key, secret_key)) as client:
            response = client.post(url, json={"batch": events})
    except httpx.HTTPError as exc:  # pragma: no cover - transport failure path
        raise LangfuseError(f"langfuse ingestion request failed for {url}: {exc}") from exc
    if response.status_code >= 400:
        raise LangfuseError(
            f"langfuse ingestion returned HTTP {response.status_code} for {url}: "
            f"{response.text[:200]}"
        )
    payload_errors: list[Any] = []
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if isinstance(payload, dict):
        payload_errors = payload.get("errors") or []
    generations = sum(len(episode.turns) for episode in episodes)
    return {
        "traces": len(episodes),
        "generations": generations,
        "events": len(events),
        "status_code": response.status_code,
        "ok": not payload_errors,
        "errors": payload_errors,
    }
