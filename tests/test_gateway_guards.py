"""Cross-guard and pipeline tests: effort routing, preparation order, retries, trips."""

from __future__ import annotations

import json

from gateway.config import load_config
from gateway.engine import EngineError, UpstreamChunk
from gateway.guards.effort_router import EffortRouter, count_tool_errors
from gateway.pipeline import ChatPipeline


class FakeEngine:
    def __init__(self, responses=None, stream_chunks=None):
        self.responses = list(responses or [])
        self.stream_chunks = list(stream_chunks or [])
        self.complete_payloads: list[dict] = []
        self.stream_payloads: list[dict] = []
        self.closed = False

    async def aclose(self):
        self.closed = True

    async def health(self):
        return True

    async def models(self):
        return {"object": "list", "data": []}

    async def complete(self, payload):
        self.complete_payloads.append(json.loads(json.dumps(payload)))
        if not self.responses:
            raise AssertionError("unexpected complete() call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def stream_chat(self, payload):
        self.stream_payloads.append(json.loads(json.dumps(payload)))
        item = self.stream_chunks.pop(0) if self.stream_chunks else []
        if isinstance(item, Exception):
            raise item
        for data in item:
            yield UpstreamChunk(data=data)


def make_config():
    cfg = load_config(None)
    cfg.telemetry.trace_dir = ""
    cfg.telemetry.prometheus = False
    cfg.telemetry.langfuse.enabled = False
    return cfg


def make_router(**overrides) -> EffortRouter:
    cfg = load_config(None).guards.effort_router
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return EffortRouter(cfg)


def completion(content="", tool_calls=None, reasoning="", finish="stop", usage=None):
    message = {"role": "assistant", "content": content}
    if reasoning:
        message["reasoning_content"] = reasoning
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "cmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "fake",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def chunk(content=None, reasoning=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    return json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})


ANSWER_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "answer",
        "schema": {
            "type": "object",
            "properties": {"count": {"type": "integer"}},
            "required": ["count"],
        },
    },
}


# --------------------------------------------------------------------------- effort router


def test_effort_router_prefers_explicit():
    router = make_router()
    assert router.initial({"reasoning_effort": "medium", "messages": []}) == "medium"
    assert router.initial({"messages": []}) == "low"
    tool_errors = [{"role": "tool", "content": "Error: boom"}, {"role": "tool", "content": '{"ok": false}'}]
    assert router.initial({"messages": tool_errors}) == "high"


def test_effort_router_override_explicit():
    router = make_router(override_explicit=True)
    assert router.initial({"reasoning_effort": "medium", "messages": []}) == "low"
    tool_errors = [{"role": "tool", "content": "Error: x"}, {"role": "tool", "content": "Error: y"}]
    assert router.initial({"reasoning_effort": "medium", "messages": tool_errors}) == "high"


def test_effort_router_disabled_and_escalate():
    router = make_router(enabled=False)
    assert router.initial({"reasoning_effort": "medium", "messages": []}) == "medium"
    assert router.initial({"messages": []}) is None
    payload = {"messages": [], "top_k": 3}
    escalated = router.escalate(payload, "test")
    assert escalated == payload
    assert escalated is not payload

    router = make_router()
    assert router.escalate({"messages": []}, "schema")["reasoning_effort"] == "high"
    kept = router.escalate({"messages": [], "reasoning_effort": "low"}, "schema")
    assert kept["reasoning_effort"] == "low"  # explicit wins unless override


def test_count_tool_errors():
    messages = [
        {"role": "tool", "content": '{"ok": false, "error_kind": "non_zero_exit"}'},
        {"role": "tool", "content": "Error: boom"},
        {"role": "tool", "content": "all good"},
        {"role": "assistant", "content": "Error: not a tool"},
        {"role": "tool", "content": '{"value": 3}'},
    ]
    assert count_tool_errors(messages) == 2


# --------------------------------------------------------------------------- prepare


def multi_turn_messages():
    return [
        {"role": "system", "content": "Stay in USD."},
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "x"},
        {"role": "tool", "tool_call_id": "c1", "content": "total=10"},
        {"role": "user", "content": "final"},
    ]


def test_prepare_injects_anchor_strips_grammar_and_keeps_unknown_params():
    cfg = make_config()
    pipeline = ChatPipeline(cfg, FakeEngine())
    messages = multi_turn_messages()
    payload = {
        "model": "m",
        "messages": messages,
        "reasoning_effort": "none",
        "response_format": {"type": "json_object"},
        "grammar": "root ::= x",
        "tools": [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}],
        "top_k": 4,
        "stream": False,
    }
    prepared = pipeline.prepare(payload, request_id="req-1", arm="baseline")
    assert prepared.request_id == "req-1"
    assert prepared.arm == "baseline"
    assert prepared.messages[-2]["content"].startswith("[AGX-STATE-ANCHOR]")
    assert prepared.messages[-1] == messages[-1]
    assert "response_format" not in prepared.payload
    assert "grammar" not in prepared.payload
    assert prepared.payload["top_k"] == 4
    assert prepared.response_format == {"type": "json_object"}
    assert prepared.effort == "none"  # explicit effort is preserved
    assert prepared.actions["history_loss"]["anchor_injected"] is True
    assert prepared.actions["schema_guard"]["grammar_stripped"] is True


def test_prepare_does_not_duplicate_anchor():
    cfg = make_config()
    pipeline = ChatPipeline(cfg, FakeEngine())
    first = pipeline.prepare({"messages": multi_turn_messages(), "reasoning_effort": "none"})
    second = pipeline.prepare({"messages": first.messages, "reasoning_effort": "none"})
    assert second.actions["history_loss"]["anchor_injected"] is False
    assert second.actions["history_loss"]["anchor_exists"] is True
    anchors = [m for m in second.messages if "[AGX-STATE-ANCHOR]" in (m.get("content") or "")]
    assert len(anchors) == 1


def test_prepare_default_effort_and_tool_error_escalation():
    pipeline = ChatPipeline(make_config(), FakeEngine())
    prepared = pipeline.prepare({"messages": [{"role": "user", "content": "hi"}]})
    assert prepared.effort == "low"
    assert prepared.payload["reasoning_effort"] == "low"

    errors = [{"role": "tool", "content": "Error: a"}, {"role": "tool", "content": "Error: b"}]
    escalated = pipeline.prepare({"messages": errors})
    assert escalated.effort == "high"
    assert escalated.actions["effort_router"]["escalated"] is True


# --------------------------------------------------------------------------- non-stream pipeline


async def test_schema_retry_escalates_and_feeds_errors_back():
    cfg = make_config()
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(responses=[completion('{"count": "two"}'), completion('{"count": 2}')])
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare(
        {"messages": [{"role": "user", "content": "count"}], "response_format": ANSWER_FORMAT}
    )
    outcome = await pipeline.complete_prepared(prepared)
    assert outcome.schema_retries == 1
    assert outcome.effort == "high"
    assert len(fake.complete_payloads) == 2
    assert fake.complete_payloads[0].get("response_format") is None
    retry_messages = fake.complete_payloads[1]["messages"]
    assert any("[AGX-SCHEMA-RETRY]" in (m.get("content") or "") for m in retry_messages)
    assert any("is not of type 'integer'" in (m.get("content") or "") for m in retry_messages)


async def test_thinking_block_json_does_not_trigger_retry():
    cfg = make_config()
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(responses=[completion('<think >{"count": "two"}</think >{"count": 2}')])
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare(
        {"messages": [{"role": "user", "content": "count"}], "response_format": ANSWER_FORMAT}
    )
    outcome = await pipeline.complete_prepared(prepared)
    assert outcome.schema_retries == 0
    assert len(fake.complete_payloads) == 1


async def test_upstream_500_is_repaired_once():
    cfg = make_config()
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(
        responses=[
            EngineError("parse failed", status_code=500, body="Failed to parse tool call arguments as JSON"),
            completion("recovered"),
        ]
    )
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare({"messages": [{"role": "user", "content": "go"}]})
    outcome = await pipeline.complete_prepared(prepared)
    assert len(fake.complete_payloads) == 2
    assert any(
        "[AGX-UPSTREAM-REPAIR]" in (message.get("content") or "")
        for message in fake.complete_payloads[1]["messages"]
    )
    assert outcome.actions["schema_guard"]["upstream_repair"] is True
    assert outcome.response["choices"][0]["message"]["content"] == "recovered"


async def test_stream_upstream_500_is_repaired():
    cfg = make_config()
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(
        stream_chunks=[
            EngineError("parse failed", status_code=500, body="tool call JSON"),
            [chunk("healed")],
        ]
    )
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare({"messages": [{"role": "user", "content": "go"}], "stream": True})
    body = "".join([line async for line in pipeline.stream_prepared(prepared)])
    assert "healed" in body
    assert body.rstrip().endswith("data: [DONE]")
    assert len(fake.stream_payloads) == 2
    assert any(
        "[AGX-UPSTREAM-REPAIR]" in (message.get("content") or "")
        for message in fake.stream_payloads[1]["messages"]
    )


async def test_degraded_retry_after_loop_trip():
    cfg = make_config()
    cfg.guards.loop_breaker.ngram_size = 3
    cfg.guards.loop_breaker.repeat_threshold = 3
    cfg.guards.loop_breaker.window_chars = 100
    cfg.guards.loop_breaker.thinking_budget_chars = 0
    cfg.guards.loop_breaker.max_chars = 0
    cfg.guards.schema_guard.enabled = False
    fake = FakeEngine(responses=[completion("abcabcabc"), completion("clean answer")])
    pipeline = ChatPipeline(cfg, fake)
    outcome = await pipeline.complete_prepared(
        pipeline.prepare({"messages": [{"role": "user", "content": "go"}]})
    )
    assert len(fake.complete_payloads) == 2
    assert fake.complete_payloads[1]["min_p"] == 0.01
    assert fake.complete_payloads[1]["presence_penalty"] == 1.5
    assert outcome.trips and outcome.trips[0]["reason"] == "ngram-repeat"
    assert outcome.status == "trip"


# --------------------------------------------------------------------------- streaming pipeline


def loop_config(cfg):
    cfg.guards.loop_breaker.ngram_size = 3
    cfg.guards.loop_breaker.repeat_threshold = 3
    cfg.guards.loop_breaker.window_chars = 100
    cfg.guards.loop_breaker.thinking_budget_chars = 0
    cfg.guards.loop_breaker.max_chars = 0
    return cfg


async def test_stream_trip_aborts_and_retries_degraded():
    cfg = loop_config(make_config())
    fake = FakeEngine(
        stream_chunks=[
            [chunk("abc"), chunk("abc"), chunk("abc"), chunk("after")],
            [chunk("hello"), chunk(" world")],
        ]
    )
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare({"messages": [{"role": "user", "content": "go"}], "stream": True})
    body = "".join([line async for line in pipeline.stream_prepared(prepared)])
    assert "event: agx.trip" in body
    assert "after" not in body
    assert "hello" in body and " world" in body
    assert body.rstrip().endswith("data: [DONE]")
    assert len(fake.stream_payloads) == 2
    assert fake.stream_payloads[1]["min_p"] == 0.01
    assert fake.stream_payloads[1]["presence_penalty"] == 1.5


async def test_stream_without_trip_forwards_all_chunks_once_done():
    cfg = make_config()
    fake = FakeEngine(stream_chunks=[[chunk("hello"), chunk(" world")]])
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare({"messages": [{"role": "user", "content": "go"}], "stream": True})
    body = "".join([line async for line in pipeline.stream_prepared(prepared)])
    assert body.count("[DONE]") == 1
    assert body.rstrip().endswith("data: [DONE]")
    assert "hello" in body and "world" in body


async def test_stream_buffered_schema_retry():
    cfg = make_config()
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(responses=[completion('{"count": "x"}'), completion('{"count": 3}')])
    pipeline = ChatPipeline(cfg, fake)
    prepared = pipeline.prepare(
        {"messages": [{"role": "user", "content": "count"}], "stream": True, "response_format": ANSWER_FORMAT}
    )
    outcome = await pipeline.stream_buffered(prepared)
    assert outcome.schema_retries == 1
    assert outcome.sse_body is not None
    assert outcome.sse_body.rstrip().endswith("data: [DONE]")
    data_line = next(line for line in outcome.sse_body.splitlines() if line.startswith("data: {"))
    chunk_obj = json.loads(data_line[len("data: ") :])
    assert chunk_obj["choices"][0]["delta"]["content"] == '{"count": 3}'
    assert fake.complete_payloads[0]["stream"] is False
