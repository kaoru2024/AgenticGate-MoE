"""ChatClient tests against a real in-process OpenAI-compatible uvicorn server."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from eval_harness.client import (
    ChatClient,
    ClientError,
    local_split_think,
    parse_textual_tool_calls,
    reset_gateway,
)

USAGE = {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}


def _chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> str:
    body: dict[str, Any] = {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "fake",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    if usage is not None:
        body["choices"] = []
        body["usage"] = usage
    return "data: " + json.dumps(body) + "\n\n"


def _stream(pieces: list[dict], finish: str) -> Iterator[str]:
    for piece in pieces:
        yield _chunk(piece)
    yield _chunk({}, finish)
    yield _chunk({}, usage=USAGE)
    yield "data: [DONE]\n\n"


def _tool_chunks() -> Iterator[str]:
    yield _chunk({"role": "assistant", "reasoning_content": "thinking "})
    yield _chunk({"reasoning_content": "hard"})
    yield _chunk({"content": "Let me check "})
    yield _chunk({"content": "the file."})
    yield _chunk(
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "a'},
                }
            ]
        }
    )
    yield _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '.txt"}'}}]})
    yield _chunk({}, "tool_calls")
    yield _chunk({}, usage=USAGE)
    yield "data: [DONE]\n\n"


def make_app() -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        payload = await request.json()
        model = payload.get("model")
        if model == "error500":
            return JSONResponse({"error": "boom"}, status_code=500)
        if model == "stream-tools":
            return StreamingResponse(_tool_chunks(), media_type="text/event-stream")
        if model == "gateway-error":
            async def events():
                yield "event: agx.error\n"
                yield 'data: {"error": {"message": "upstream exploded", "type": "upstream_error"}}\n\n'
                yield "data: [DONE]\n\n"

            return StreamingResponse(events(), media_type="text/event-stream")
        if model == "requires-usage":
            options = payload.get("stream_options") or {}
            if not options.get("include_usage"):
                return JSONResponse({"error": "include_usage is required"}, status_code=400)
            return StreamingResponse(
                _stream([{"content": "usage ok"}], "stop"), media_type="text/event-stream"
            )
        if model == "stream-plain":
            return StreamingResponse(_stream([{"content": "hello "}, {"content": "world"}], "stop"), media_type="text/event-stream")
        if model == "textual":
            return JSONResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '<tool_call>{"name": "read_file", "arguments": {"path": "notes.txt"}}</tool_call> done',
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": USAGE,
                }
            )
        if model == "reasoning":
            return JSONResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "reasoning_content": "separate reasoning",
                                "content": "<think >internal monologue</think >final answer",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": USAGE,
                }
            )
        if model == "unclosed-think":
            return JSONResponse(
                {"choices": [{"message": {"role": "assistant", "content": "<think>never closed"}, "finish_reason": "stop"}]}
            )
        return JSONResponse(
            {"choices": [{"message": {"role": "assistant", "content": "plain reply"}, "finish_reason": "stop"}]}
        )

    return app


@contextlib.contextmanager
def run_server(app: FastAPI) -> Iterator[str]:
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started and time.time() < deadline:
        if not thread.is_alive():
            raise RuntimeError("uvicorn thread died before startup")
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("uvicorn server did not start")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    with run_server(make_app()) as url:
        yield url


@pytest.mark.asyncio
async def test_stream_structured_tool_calls_and_ttft(base_url: str) -> None:
    client = ChatClient(base_url, "stream-tools")
    try:
        response = await client.chat(
            [{"role": "user", "content": "read a.txt"}],
            [{"type": "function", "function": {"name": "read_file", "parameters": {}}}],
        )
    finally:
        await client.aclose()
    assert response.text == "Let me check the file."
    assert response.think == "thinking hard"
    assert [call.name for call in response.tool_calls] == ["read_file"]
    call = response.tool_calls[0]
    assert call.id == "call_1"
    assert call.parsed_arguments == {"path": "a.txt"}
    assert call.arguments == '{"path": "a.txt"}'
    assert response.usage == USAGE
    assert response.finish_reason == "tool_calls"
    assert response.first_token_at is not None
    assert response.started_at <= response.first_token_at <= response.finished_at
    assert response.raw["stream"] is True


@pytest.mark.asyncio
async def test_stream_plain_ttft(base_url: str) -> None:
    client = ChatClient(base_url, "stream-plain")
    try:
        response = await client.chat([{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()
    assert response.text == "hello world"
    assert response.think == ""
    assert response.tool_calls == []
    assert response.finish_reason == "stop"
    assert response.first_token_at is not None
    assert response.first_token_at <= response.finished_at
    assert response.usage == USAGE


@pytest.mark.asyncio
async def test_include_usage_sets_stream_options(base_url: str) -> None:
    client = ChatClient(base_url, "requires-usage")
    try:
        response = await client.chat(
            [{"role": "user", "content": "hi"}], include_usage=True
        )
    finally:
        await client.aclose()
    assert response.text == "usage ok"
    assert response.usage == USAGE

    without = ChatClient(base_url, "requires-usage")
    try:
        with pytest.raises(ClientError) as error:
            await without.chat([{"role": "user", "content": "hi"}])
        assert error.value.status == 400
    finally:
        await without.aclose()


@pytest.mark.asyncio
async def test_textual_tool_call_fallback(base_url: str) -> None:
    client = ChatClient(base_url, "textual")
    try:
        response = await client.chat([{"role": "user", "content": "read notes"}], stream=False)
    finally:
        await client.aclose()
    assert [call.name for call in response.tool_calls] == ["read_file"]
    assert response.tool_calls[0].parsed_arguments == {"path": "notes.txt"}
    assert "<tool_call>" not in response.text
    assert response.text == "done"
    assert response.first_token_at is None


@pytest.mark.asyncio
async def test_reasoning_and_inline_think_split(base_url: str) -> None:
    client = ChatClient(base_url, "reasoning")
    try:
        response = await client.chat([{"role": "user", "content": "think"}], stream=False)
    finally:
        await client.aclose()
    assert response.text == "final answer"
    assert "separate reasoning" in response.think
    assert "internal monologue" in response.think


@pytest.mark.asyncio
async def test_unclosed_think(base_url: str) -> None:
    client = ChatClient(base_url, "unclosed-think")
    try:
        response = await client.chat([{"role": "user", "content": "think"}], stream=False)
    finally:
        await client.aclose()
    assert response.text == ""
    assert response.think == "never closed"


@pytest.mark.asyncio
async def test_gateway_error_event_raises_client_error(base_url: str) -> None:
    client = ChatClient(base_url, "gateway-error")
    try:
        with pytest.raises(ClientError) as error:
            await client.chat([{"role": "user", "content": "hi"}])
        assert "upstream exploded" in str(error.value)
    finally:
        await client.aclose()


async def test_http_error_raises_client_error(base_url: str) -> None:
    client = ChatClient(base_url, "error500")
    try:
        with pytest.raises(ClientError) as excinfo:
            await client.chat([{"role": "user", "content": "boom"}])
    finally:
        await client.aclose()
    error = excinfo.value
    assert error.status == 500
    assert "HTTP 500" in str(error)
    assert "boom" in error.body


@pytest.mark.asyncio
async def test_mock_transport_non_stream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "from transport"}, "finish_reason": "stop"}],
                "usage": USAGE,
            },
        )

    client = ChatClient("http://mock.local", "mock-model", headers={"X-Test": "1"}, transport=httpx.MockTransport(handler))
    try:
        response = await client.chat([{"role": "user", "content": "hi"}], stream=False)
    finally:
        await client.aclose()
    assert response.text == "from transport"
    assert response.usage == USAGE


@pytest.mark.asyncio
async def test_reset_gateway_ignores_failures() -> None:
    failure = httpx.MockTransport(lambda request: httpx.Response(503, text="down"))
    assert await reset_gateway("http://127.0.0.1:9", transport=failure) is False
    success = httpx.MockTransport(lambda request: httpx.Response(200))
    assert await reset_gateway("http://127.0.0.1:9", transport=success) is True


def test_local_split_think_variants() -> None:
    assert local_split_think("plain") == ("plain", "")
    assert local_split_think("<think>a</think>b") == ("b", "a")
    assert local_split_think("<think >a</think > b") == ("b", "a")
    assert local_split_think("x<THINKING>y</THINKING>z") == ("xz", "y")
    assert local_split_think("<think>unclosed") == ("", "unclosed")


def test_parse_textual_tool_calls() -> None:
    calls, cleaned = parse_textual_tool_calls('<tool_call>{"name": "write_file", "arguments": "{\\"path\\": \\"a\\"}"}</tool_call>done')
    assert len(calls) == 1
    assert calls[0].name == "write_file"
    assert calls[0].parsed_arguments == {"path": "a"}
    assert cleaned == "done"
    empty_calls, untouched = parse_textual_tool_calls("no tools here")
    assert empty_calls == [] and untouched == "no tools here"
