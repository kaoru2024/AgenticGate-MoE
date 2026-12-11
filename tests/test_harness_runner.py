"""EpisodeRunner tests against a scripted in-process OpenAI-compatible server."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from eval_harness.client import ChatClient
from eval_harness.models import EpisodeRecord, TaskSpec, VerifySpec
from eval_harness.runner import EpisodeRunner

USAGE = {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}

VERIFY_TEMPLATE = '''import json, pathlib, sys

EXPECTED = {expected}
path = pathlib.Path("answer.json")
if not path.exists():
    print("missing answer.json")
    sys.exit(1)
try:
    data = json.loads(path.read_text(encoding="utf-8"))
except Exception as exc:
    print("bad json: " + str(exc))
    sys.exit(1)
if data.get("total") != EXPECTED:
    print("wrong total: " + repr(data.get("total")))
    sys.exit(1)
print("answer ok")
'''


def _call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": 0,
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _decide(messages: list[dict], mode: str) -> dict[str, Any]:
    tool_messages = [message for message in messages if message.get("role") == "tool"]
    if mode == "budget":
        return {"tool_calls": [_call("call_list", "list_files", {"path": "."})], "finish": "tool_calls"}
    if mode == "plain-answer":
        return {"content": "I believe the total is 42.", "finish": "stop"}
    if not tool_messages:
        return {
            "tool_calls": [
                _call("call_write", "write_file", {"path": "answer.json", "content": json.dumps({"total": 42})})
            ],
            "finish": "tool_calls",
        }
    if len(tool_messages) == 1:
        return {"tool_calls": [_call("call_exec", "exec_python", {"code": "print('checked')"})], "finish": "tool_calls"}
    return {"content": "Done: answer.json written.", "finish": "stop"}


def _sse(reply: dict[str, Any]) -> Iterator[str]:
    base = {"id": "chatcmpl-runner", "object": "chat.completion.chunk", "created": 0, "model": "fake"}
    if reply.get("content"):
        body = {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply["content"]}, "finish_reason": None}]}
        yield "data: " + json.dumps(body) + "\n\n"
    if reply.get("tool_calls"):
        body = {**base, "choices": [{"index": 0, "delta": {"tool_calls": reply["tool_calls"]}, "finish_reason": None}]}
        yield "data: " + json.dumps(body) + "\n\n"
    finish = {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": reply.get("finish", "stop")}]}
    yield "data: " + json.dumps(finish) + "\n\n"
    usage = {**base, "choices": [], "usage": USAGE}
    yield "data: " + json.dumps(usage) + "\n\n"
    yield "data: [DONE]\n\n"


def make_app() -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        payload = await request.json()
        mode = payload.get("model", "agent")
        if mode == "fail-model":
            return JSONResponse({"error": "upstream exploded"}, status_code=500)
        reply = _decide(payload.get("messages") or [], mode)
        return StreamingResponse(_sse(reply), media_type="text/event-stream")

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


def make_task(tmp_path: Path, expected_total: int = 42, max_turns: int = 6) -> TaskSpec:
    task_dir = tmp_path / "tasks" / "data_traps"
    fixture = task_dir / "fixtures" / "DT-001"
    fixture.mkdir(parents=True, exist_ok=True)
    (fixture / "data.csv").write_text("id,total\n1,42\n", encoding="utf-8")
    verify_dir = task_dir / "verify" / "DT-001"
    verify_dir.mkdir(parents=True, exist_ok=True)
    (verify_dir / "verify.py").write_text(VERIFY_TEMPLATE.format(expected=expected_total), encoding="utf-8")
    return TaskSpec(
        id="DT-001",
        suite="data_trap",
        title="Runner integration trap",
        difficulty="easy",
        system_prompt="You are an analyst. Use the tools and write answer.json with the total.",
        user_prompt="Read data.csv and write answer.json with the correct total.",
        tools=["exec_python", "read_file", "write_file", "list_files"],
        max_turns=max_turns,
        fixture="fixtures/DT-001",
        verify=VerifySpec(command=["python", "_agx_verify/verify.py"], timeout_s=60),
        task_dir=str(task_dir),
    )


@pytest.mark.asyncio
async def test_episode_runs_tool_loop_and_verifies(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path)
    out_dir = tmp_path / "out"
    trace_dir = tmp_path / "traces"
    sandbox_root = tmp_path / "sandboxes"
    client = ChatClient(base_url, "agent")
    try:
        runner = EpisodeRunner(
            client,
            task,
            "run-test",
            arm="baseline",
            seed=7,
            engine="fake-engine",
            model="agent",
            sandbox_root=sandbox_root,
            trace_dir=trace_dir,
            out_dir=out_dir,
        )
        record = await runner.run()
    finally:
        await client.aclose()

    assert record.verify.passed is True, record.verify.stderr
    assert record.error is None
    assert len(record.turns) == 3
    assert record.tool_calls == 2
    assert record.tool_errors == 0
    assert [call.name for turn in record.turns for call in turn.tool_calls] == ["write_file", "exec_python"]
    assert all(result.ok for turn in record.turns for result in turn.tool_results)
    assert record.turns[-1].finish_reason == "stop"
    for turn in record.turns:
        assert turn.first_token_at is not None
        assert turn.request_started_at <= turn.first_token_at <= turn.finished_at
        assert turn.ttft_ms is not None and turn.ttft_ms >= 0
    assert record.duration_s >= 0
    assert record.task_id == "DT-001"
    assert record.suite == "data_trap"
    assert record.seed == 7

    trace_path = Path(record.trace_path)
    assert trace_path.exists()
    lines = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) >= 8
    assert lines[0]["type"] == "episode_start"
    assert lines[-1]["type"] == "episode_end"
    assert any(line.get("type") == "message" and line["message"]["role"] == "tool" for line in lines)

    episode_file = out_dir / "episodes" / f"{record.episode_id}.json"
    assert episode_file.exists()
    reloaded = EpisodeRecord.model_validate(json.loads(episode_file.read_text(encoding="utf-8")))
    assert reloaded.episode_id == record.episode_id
    assert reloaded.verify.passed is True
    assert not any(sandbox_root.iterdir()) if sandbox_root.exists() else True


@pytest.mark.asyncio
async def test_turn_budget_exhausted(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path, max_turns=2)
    client = ChatClient(base_url, "budget")
    try:
        runner = EpisodeRunner(client, task, "run-budget", sandbox_root=tmp_path / "sb-budget")
        record = await runner.run()
    finally:
        await client.aclose()
    assert len(record.turns) == 2
    assert record.tags.get("turn_budget_exhausted") is True
    assert record.verify.passed is False
    assert record.verify.command == ["python", "_agx_verify/verify.py"]


@pytest.mark.asyncio
async def test_failed_verification_is_recorded(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path, expected_total=43)
    client = ChatClient(base_url, "agent")
    try:
        runner = EpisodeRunner(client, task, "run-fail-verify", sandbox_root=tmp_path / "sb-fail")
        record = await runner.run()
    finally:
        await client.aclose()
    assert record.verify.passed is False
    assert record.verify.returncode == 1
    assert "wrong total" in (record.verify.stdout + record.verify.stderr)
    assert record.verify.detail.get("grader_copied") is True


@pytest.mark.asyncio
async def test_client_error_still_verifies(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path)
    client = ChatClient(base_url, "fail-model")
    try:
        runner = EpisodeRunner(
            client, task, "run-client-error", sandbox_root=tmp_path / "sb-error", trace_dir=tmp_path / "traces-error"
        )
        record = await runner.run()
    finally:
        await client.aclose()
    assert record.error is not None
    assert "ClientError" in record.error
    assert len(record.turns) == 1
    assert record.turns[0].finish_reason == "client_error"
    assert record.verify.passed is False
    assert record.tags.get("client_error") is True
    trace_path = Path(record.trace_path)
    assert trace_path.exists()
    assert "client_error" in trace_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_barrier_awaited_before_first_model_call(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path)
    barrier = asyncio.Barrier(2)
    client = ChatClient(base_url, "agent")
    try:
        runner = EpisodeRunner(
            client, task, "run-barrier", sandbox_root=tmp_path / "sb-barrier", start_barrier=barrier
        )
        task_handle = asyncio.create_task(runner.run())
        await asyncio.wait_for(barrier.wait(), timeout=10)
        record = await asyncio.wait_for(task_handle, timeout=60)
    finally:
        await client.aclose()
    assert record.verify.passed is True


@pytest.mark.asyncio
async def test_no_verify_marks_skipped(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path)
    client = ChatClient(base_url, "plain-answer")
    try:
        runner = EpisodeRunner(
            client, task, "run-skip", sandbox_root=tmp_path / "sb-skip", do_verify=False
        )
        record = await runner.run()
    finally:
        await client.aclose()
    assert record.verify.passed is False
    assert record.verify.detail == {"skipped": True}
    assert record.verify.command == ["python", "_agx_verify/verify.py"]
    assert len(record.turns) == 1
    assert record.tool_calls == 0


@pytest.mark.asyncio
async def test_plain_answer_fails_without_artifact(base_url: str, tmp_path: Path) -> None:
    task = make_task(tmp_path)
    client = ChatClient(base_url, "plain-answer")
    try:
        runner = EpisodeRunner(client, task, "run-plain", sandbox_root=tmp_path / "sb-plain")
        record = await runner.run()
    finally:
        await client.aclose()
    assert len(record.turns) == 1
    assert record.verify.passed is False
    assert "missing answer.json" in (record.verify.stdout + record.verify.stderr)
