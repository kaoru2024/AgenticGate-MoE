"""HTTP-level tests for the gateway app (FakeEngine, no network)."""

from __future__ import annotations

import json
from urllib.parse import unquote

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from gateway.app import create_app
from gateway.config import load_config
from gateway.engine import EngineError, UpstreamChunk


class FakeEngine:
    def __init__(self, responses=None, stream_chunks=None, models=None, healthy=True):
        self.responses = list(responses or [])
        self.stream_chunks = list(stream_chunks or [])
        self.models_payload = models
        self.healthy = healthy
        self.models_error: Exception | None = None
        self.complete_error: Exception | None = None
        self.complete_payloads: list[dict] = []
        self.stream_payloads: list[dict] = []
        self.closed = False

    async def aclose(self):
        self.closed = True

    async def health(self):
        return self.healthy

    async def models(self):
        if self.models_error is not None:
            raise self.models_error
        return self.models_payload or {"object": "list", "data": [{"id": "fake-model", "object": "model"}]}

    async def complete(self, payload):
        self.complete_payloads.append(json.loads(json.dumps(payload)))
        if self.complete_error is not None:
            raise self.complete_error
        if not self.responses:
            raise AssertionError("unexpected complete() call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def stream_chat(self, payload):
        self.stream_payloads.append(json.loads(json.dumps(payload)))
        chunks = self.stream_chunks.pop(0) if self.stream_chunks else []
        for data in chunks:
            yield UpstreamChunk(data=data)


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


def make_config(tmp_path):
    cfg = load_config(None)
    cfg.telemetry.trace_dir = str(tmp_path / "traces")
    cfg.telemetry.prometheus = True
    cfg.telemetry.langfuse.enabled = False
    return cfg


def build_app(tmp_path, fake=None, cfg=None):
    configuration = cfg or make_config(tmp_path)
    engine = fake if fake is not None else FakeEngine()
    return create_app(configuration, engine), engine, configuration


def http_client(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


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


def loop_config(tmp_path, degraded=True):
    cfg = make_config(tmp_path)
    cfg.guards.loop_breaker.ngram_size = 3
    cfg.guards.loop_breaker.repeat_threshold = 3
    cfg.guards.loop_breaker.window_chars = 100
    cfg.guards.loop_breaker.thinking_budget_chars = 0
    cfg.guards.loop_breaker.max_chars = 0
    cfg.guards.loop_breaker.degraded_retry.enabled = degraded
    return cfg


async def test_basic_endpoints_and_metrics(tmp_path):
    fake = FakeEngine(responses=[completion("hello")])
    app, _, _ = build_app(tmp_path, fake)
    async with http_client(app) as client:
        assert (await client.get("/healthz")).json()["status"] == "ok"
        assert (await client.get("/readyz")).status_code == 200
        models = await client.get("/v1/models")
        assert models.json()["data"][0]["id"] == "fake-model"
        await client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]})
        metrics = await client.get("/metrics")
        assert metrics.status_code == 200
        assert "agx_requests_total" in metrics.text


async def test_non_stream_completion_headers_and_passthrough(tmp_path):
    fake = FakeEngine(responses=[completion("hello")])
    app, _, _ = build_app(tmp_path, fake)
    payload = {
        "model": "m",
        "messages": [{"role": "user", "content": "hi"}],
        "top_k": 7,
        "min_p": 0.05,
    }
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions", json=payload, headers={"x-agx-request-id": "req-abc"}
        )
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "hello"
    assert response.headers["x-agx-request-id"] == "req-abc"
    assert response.headers["x-agx-trips"] == "0"
    assert response.headers["x-agx-schema-retries"] == "0"
    assert response.headers["x-agx-effort"] == "low"
    actions = json.loads(unquote(response.headers["x-agx-guard-actions"]))
    assert "history_loss" in actions and "schema_guard" in actions
    upstream = fake.complete_payloads[0]
    assert upstream["top_k"] == 7
    assert upstream["min_p"] == 0.05
    assert upstream["reasoning_effort"] == "low"


async def test_history_anchor_is_applied_upstream(tmp_path):
    fake = FakeEngine(responses=[completion("ok")])
    app, _, _ = build_app(tmp_path, fake)
    messages = [
        {"role": "system", "content": "Stay in USD."},
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "x"},
        {"role": "tool", "tool_call_id": "c1", "content": "total=10"},
        {"role": "user", "content": "final"},
    ]
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={"messages": messages, "reasoning_effort": "none"},
            headers={"x-agx-arm": "baseline"},
        )
    actions = json.loads(unquote(response.headers["x-agx-guard-actions"]))
    assert actions["history_loss"]["anchor_injected"] is True
    upstream_messages = fake.complete_payloads[0]["messages"]
    assert any("[AGX-STATE-ANCHOR]" in (m.get("content") or "") for m in upstream_messages)


async def test_stream_trip_aborts_and_always_terminates():
    import tempfile
    from pathlib import Path

    tmp_path = Path(tempfile.mkdtemp())
    cfg = loop_config(tmp_path, degraded=False)
    fake = FakeEngine(stream_chunks=[[chunk("abc"), chunk("abc"), chunk("abc"), chunk("after")]])
    app, _, _ = build_app(tmp_path, fake, cfg)
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "go"}], "stream": True},
        )
    body = response.text
    assert response.status_code == 200
    assert "event: agx.trip" in body
    assert "after" not in body
    lines = [line for line in body.splitlines() if line.strip()]
    assert lines[-1] == "data: [DONE]"
    assert sum(1 for line in lines if line == "data: [DONE]") == 1
    assert response.headers["x-agx-trips"] == "0"  # live streams cannot know trips upfront


async def test_stream_degraded_retry_after_trip():
    import tempfile
    from pathlib import Path

    tmp_path = Path(tempfile.mkdtemp())
    cfg = loop_config(tmp_path, degraded=True)
    fake = FakeEngine(
        stream_chunks=[
            [chunk("abc"), chunk("abc"), chunk("abc")],
            [chunk("hello"), chunk(" world")],
        ]
    )
    app, _, _ = build_app(tmp_path, fake, cfg)
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "go"}], "stream": True},
        )
    body = response.text
    assert "event: agx.trip" in body
    assert "hello" in body and " world" in body
    assert len(fake.stream_payloads) == 2
    assert fake.stream_payloads[1]["min_p"] == 0.01
    assert fake.stream_payloads[1]["presence_penalty"] == 1.5


async def test_buffered_schema_stream_reports_retries_in_headers(tmp_path):
    cfg = make_config(tmp_path)
    cfg.guards.loop_breaker.enabled = False
    fake = FakeEngine(responses=[completion('{"count": "x"}'), completion('{"count": 3}')])
    app, _, _ = build_app(tmp_path, fake, cfg)
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={
                "messages": [{"role": "user", "content": "count"}],
                "stream": True,
                "response_format": ANSWER_FORMAT,
            },
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-agx-schema-retries"] == "1"
    assert response.headers["x-agx-effort"] == "high"
    assert response.text.rstrip().endswith("data: [DONE]")
    assert fake.complete_payloads[0].get("response_format") is None


async def test_models_fallback_when_upstream_fails(tmp_path):
    fake = FakeEngine()
    fake.models_error = EngineError("models unavailable")
    app, _, cfg = build_app(tmp_path, fake)
    async with http_client(app) as client:
        response = await client.get("/v1/models")
    assert response.status_code == 200
    assert response.json()["data"][0]["id"] == cfg.model_alias


async def test_readyz_reports_503_when_upstream_unhealthy(tmp_path):
    app, fake, _ = build_app(tmp_path, FakeEngine(healthy=False))
    async with http_client(app) as client:
        assert (await client.get("/readyz")).status_code == 503
        fake.healthy = True
        assert (await client.get("/readyz")).status_code == 200


async def test_upstream_error_maps_to_502(tmp_path):
    fake = FakeEngine()
    fake.complete_error = EngineError("upstream exploded", status_code=500)
    app, _, _ = build_app(tmp_path, fake)
    async with http_client(app) as client:
        response = await client.post(
            "/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]}
        )
    assert response.status_code == 502
    error = response.json()["error"]
    assert error["type"] == "upstream_error"
    assert error["code"] == 500
    assert response.headers["x-agx-request-id"]


async def test_invalid_bodies(tmp_path):
    app, _, _ = build_app(tmp_path)
    async with http_client(app) as client:
        assert (await client.post("/v1/chat/completions", json={"messages": []})).status_code == 400
        bad = await client.post(
            "/v1/chat/completions", content="not json", headers={"content-type": "application/json"}
        )
        assert bad.status_code == 400


async def test_status_and_reset(tmp_path):
    fake = FakeEngine(responses=[completion("hello")])
    app, _, _ = build_app(tmp_path, fake)
    async with http_client(app) as client:
        await client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]})
        status = (await client.get("/v1/agx/status")).json()
        assert status["counters"]["requests"] >= 1
        assert "api_key" not in json.dumps(status["config"])
        reset = (await client.post("/v1/agx/reset")).json()
        assert reset["reset"] is True
        after = (await client.get("/v1/agx/status")).json()
        assert after["counters"]["requests"] == 0


async def test_trace_is_redacted(tmp_path):
    fake = FakeEngine(responses=[completion("hello")])
    app, _, cfg = build_app(tmp_path, fake)
    async with http_client(app) as client:
        await client.post(
            "/v1/chat/completions", json={"messages": [{"role": "user", "content": "SECRET-PROMPT"}]}
        )
    files = list((tmp_path / "traces").rglob("*.jsonl"))
    assert files, "no trace file written"
    raw = "".join(path.read_text(encoding="utf-8") for path in files)
    assert "SECRET-PROMPT" not in raw
    record = json.loads(raw.splitlines()[0])
    assert record["messages"]
    assert all("content" not in message for message in record["messages"])
    assert any(message.get("role") == "user" for message in record["messages"])


def test_lifespan_closes_engine(tmp_path):
    app, fake, _ = build_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
    assert fake.closed is True
