"""Deterministic OpenAI-compatible mock engine.

Lets CI, the gateway smoke test and the eval harness run end-to-end without a GPU or model.
It performs one tool call (write answer.json) and then answers - enough to exercise multi-turn
tool plumbing, TTFT measurement and gateway guards.

    python scripts/mock_engine.py --port 8099
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

app = FastAPI(title="agx-mock-engine", version="0.1.0")


def _tool_call(call_id: str = "call_mock_1") -> dict[str, Any]:
    code = "import json\njson.dump({'mock': True, 'total': 42}, open('answer.json', 'w'))\nprint('wrote answer.json')\n"
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "exec_python", "arguments": json.dumps({"code": code})},
    }


def _messages_after_tool(payload: dict[str, Any]) -> bool:
    return any(m.get("role") == "tool" for m in payload.get("messages", []))


def _answer(payload: dict[str, Any]) -> dict[str, Any]:
    if not _messages_after_tool(payload):
        return {
            "role": "assistant",
            "content": "checking the data before answering",
            "reasoning_content": "I should inspect the fixture first.",
            "tool_calls": [_tool_call()],
        }
    return {
        "role": "assistant",
        "content": '{"mock": true, "total": 42}',
        "reasoning_content": "The tool wrote the answer file; I will report it.",
        "tool_calls": [],
    }


def _usage(payload: dict[str, Any]) -> dict[str, int]:
    prompt = sum(len(str(m.get("content") or "")) for m in payload.get("messages", [])) // 4
    return {"prompt_tokens": prompt, "completion_tokens": 24, "total_tokens": prompt + 24}


@app.get("/healthz")
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    return {"object": "list", "data": [{"id": "mock-qwen", "object": "model", "owned_by": "agx"}]}


@app.get("/metrics")
async def metrics() -> PlainTextResponse:
    body = (
        "# HELP llamacpp:tokens_predicted_total Number of generated tokens\n"
        "# TYPE llamacpp:tokens_predicted_total counter\n"
        "llamacpp:tokens_predicted_total 1234\n"
        "# HELP llamacpp:kv_cache_usage_ratio KV cache usage ratio\n"
        "# TYPE llamacpp:kv_cache_usage_ratio gauge\n"
        "llamacpp:kv_cache_usage_ratio 0.37\n"
        "# HELP llamacpp:n_busy_slots_per_decode Busy slots per decode\n"
        "# TYPE llamacpp:n_busy_slots_per_decode gauge\n"
        "llamacpp:n_busy_slots_per_decode 1.0\n"
    )
    return PlainTextResponse(body)


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    payload = await request.json()
    message = _answer(payload)
    model = payload.get("model") or "mock-qwen"
    usage = _usage(payload)

    if not payload.get("stream"):
        return JSONResponse(
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if message["tool_calls"] else "stop",
                    }
                ],
                "usage": usage,
            }
        )

    def sse(obj: dict[str, Any]) -> str:
        return "data: " + json.dumps(obj) + "\n\n"

    async def gen():
        base = {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
        text = message.get("reasoning_content", "") + message.get("content", "")
        for token in text.split(" "):
            chunk = {**base, "choices": [{"index": 0, "delta": {"content": token + " "}, "finish_reason": None}]}
            yield sse(chunk)
            time.sleep(0.002)
        delta = {"tool_calls": message["tool_calls"]} if message["tool_calls"] else {}
        finish = "tool_calls" if message["tool_calls"] else "stop"
        yield sse({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


def main() -> None:
    parser = argparse.ArgumentParser(description="AgenticGate mock OpenAI engine")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    args = parser.parse_args()
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
