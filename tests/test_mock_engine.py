"""Tests for the deterministic mock engine used by smoke runs and CI (lead-owned)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_mock_module():
    spec = importlib.util.spec_from_file_location("agx_mock_engine", REPO_ROOT / "scripts" / "mock_engine.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def client():
    module = _load_mock_module()
    transport = ASGITransport(app=module.app)
    return AsyncClient(transport=transport, base_url="http://mock")


async def test_models_and_health(client):
    async with client:
        health = await client.get("/healthz")
        assert health.json()["status"] == "ok"
        models = await client.get("/v1/models")
        assert models.json()["data"][0]["id"] == "mock-qwen"


async def test_non_stream_tool_call_then_answer(client):
    async with client:
        first = await client.post("/v1/chat/completions", json={"model": "mock-qwen", "messages": [{"role": "user", "content": "do it"}]})
        payload = first.json()
        assert payload["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "exec_python"
        messages = [
            {"role": "user", "content": "do it"},
            {"role": "assistant", "content": "", "tool_calls": payload["choices"][0]["message"]["tool_calls"]},
            {"role": "tool", "tool_call_id": "call_mock_1", "content": "wrote answer.json"},
        ]
        second = await client.post("/v1/chat/completions", json={"model": "mock-qwen", "messages": messages})
        assert second.json()["choices"][0]["message"]["tool_calls"] == []


async def test_stream_terminates_with_done(client):
    async with client:
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            json={"model": "mock-qwen", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        ) as response:
            body = "".join([chunk async for chunk in response.aiter_text()])
        assert body.rstrip().endswith("[DONE]")
        assert "chat.completion.chunk" in body


async def test_metrics_surface(client):
    async with client:
        text = (await client.get("/metrics")).text
        assert "llamacpp:tokens_predicted_total" in text
