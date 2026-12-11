"""OpenAI-compatible chat client used by the eval harness.

Talks to llama.cpp, vLLM or the AgenticGate gateway over POST /v1/chat/completions. Streaming is
the default so TTFT can be measured from the first content or reasoning delta.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from eval_harness.models import ToolCallRec


class ClientError(RuntimeError):
    """Raised when the upstream chat endpoint fails or speaks invalid JSON."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class ChatResponse:
    text: str
    think: str
    tool_calls: list[ToolCallRec]
    usage: dict[str, Any]
    finish_reason: str | None
    started_at: float
    first_token_at: float | None
    finished_at: float
    raw: dict[str, Any] = field(default_factory=dict)


_THINK_OPEN = re.compile(r"<\s*(?:think|thinking|reasoning)\b[^>]*>", re.IGNORECASE)
_THINK_CLOSE = re.compile(r"<\s*/\s*(?:think|thinking|reasoning)\s*>", re.IGNORECASE)
_TOOL_CALL_BLOCK = re.compile(r"<\s*tool_call\s*>\s*(.*?)\s*<\s*/\s*tool_call\s*>", re.IGNORECASE | re.DOTALL)


def local_split_think(text: str) -> tuple[str, str]:
    """Split inline think blocks out of an answer: returns (answer, think)."""
    if not text:
        return "", ""
    answer_parts: list[str] = []
    think_parts: list[str] = []
    position = 0
    length = len(text)
    while position < length:
        match = _THINK_OPEN.search(text, position)
        if match is None:
            answer_parts.append(text[position:])
            break
        answer_parts.append(text[position:match.start()])
        close = _THINK_CLOSE.search(text, match.end())
        if close is None:
            think_parts.append(text[match.end():])
            break
        think_parts.append(text[match.end():close.start()])
        position = close.end()
    answer = "".join(answer_parts)
    think = "".join(think_parts)
    if think:
        return answer.strip(), think.strip()
    return answer, ""


_THINK_IMPL = None


def split_think(text: str) -> tuple[str, str]:
    """Split think blocks using the gateway helper when available, else a local fallback."""
    global _THINK_IMPL
    if _THINK_IMPL is None:
        try:
            from gateway.guards.think_split import split_think as impl  # type: ignore

            _THINK_IMPL = impl
        except Exception:
            _THINK_IMPL = None
    impl = _THINK_IMPL or local_split_think
    try:
        result = impl(text)
        if isinstance(result, tuple) and len(result) == 2 and all(isinstance(item, str) for item in result):
            return result
    except Exception:
        pass
    return local_split_think(text)


def _decode_json_object(raw: str) -> dict[str, Any] | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        if start < 0:
            return None
        try:
            data, _ = json.JSONDecoder().raw_decode(raw[start:])
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def _arguments_json(arguments: Any) -> tuple[str, dict[str, Any] | None]:
    if isinstance(arguments, dict):
        return json.dumps(arguments, ensure_ascii=False), arguments
    if isinstance(arguments, str):
        raw = arguments if arguments.strip() else "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return raw, None
        return raw, parsed if isinstance(parsed, dict) else None
    if arguments is None:
        return "{}", {}
    return json.dumps(arguments, ensure_ascii=False), None


def _tool_call_from_payload(payload: dict[str, Any], index: int) -> ToolCallRec:
    function = payload.get("function") if isinstance(payload.get("function"), dict) else {}
    name = payload.get("name") or payload.get("tool") or function.get("name") or ""
    arguments = payload.get("arguments", function.get("arguments", {}))
    args_json, parsed = _arguments_json(arguments)
    return ToolCallRec(
        id=str(payload.get("id") or f"call_{index}"),
        name=str(name),
        arguments=args_json,
        parsed_arguments=parsed,
    )


def parse_textual_tool_calls(text: str) -> tuple[list[ToolCallRec], str]:
    """Extract <tool_call>{json}</tool_call> blocks from plain text."""
    if not text or "<tool_call" not in text.lower():
        return [], text
    calls: list[ToolCallRec] = []
    for match in _TOOL_CALL_BLOCK.finditer(text):
        payload = _decode_json_object(match.group(1))
        if payload is None:
            continue
        calls.append(_tool_call_from_payload(payload, len(calls)))
    cleaned = _TOOL_CALL_BLOCK.sub("", text).strip()
    return calls, cleaned


def normalize_tool_calls(raw_calls: list[dict] | None) -> list[ToolCallRec]:
    result: list[ToolCallRec] = []
    for index, item in enumerate(raw_calls or []):
        if not isinstance(item, dict):
            continue
        function = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = function.get("name") or item.get("name") or ""
        arguments = function.get("arguments", item.get("arguments", "{}"))
        args_json, parsed = _arguments_json(arguments)
        result.append(
            ToolCallRec(
                id=str(item.get("id") or f"call_{index}"),
                name=str(name),
                arguments=args_json,
                parsed_arguments=parsed,
            )
        )
    return result


def _finalize(
    *,
    started_at: float,
    finished_at: float,
    first_token_at: float | None,
    content: str,
    reasoning: str,
    structured_calls: list[dict] | None,
    usage: dict[str, Any],
    finish_reason: str | None,
    raw: dict[str, Any],
) -> ChatResponse:
    answer, inline_think = split_think(content or "")
    think_parts = [part.strip() for part in (reasoning or "", inline_think or "") if part and part.strip()]
    think = "\n".join(think_parts)
    calls = normalize_tool_calls(structured_calls)
    if not calls:
        parsed_calls, cleaned = parse_textual_tool_calls(answer)
        if parsed_calls:
            calls = parsed_calls
            answer = cleaned
    return ChatResponse(
        text=answer,
        think=think,
        tool_calls=calls,
        usage=usage or {},
        finish_reason=finish_reason,
        started_at=started_at,
        first_token_at=first_token_at,
        finished_at=finished_at,
        raw=raw,
    )


class ChatClient:
    """Minimal async client for an OpenAI-compatible /v1/chat/completions endpoint."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_s: float = 600,
        headers: dict | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = float(timeout_s)
        self.headers = dict(headers or {})
        self._transport = transport
        self._http: httpx.AsyncClient | None = None
        self.url = self.base_url + "/v1/chat/completions"

    def _request_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        headers.update({str(k): str(v) for k, v in self.headers.items()})
        return headers

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            timeout = httpx.Timeout(self.timeout_s, connect=min(10.0, self.timeout_s))
            self._http = httpx.AsyncClient(
                timeout=timeout,
                headers=self._request_headers(),
                transport=self._transport,
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        *,
        temperature: float = 0.2,
        top_p: float = 0.95,
        seed: int | None = None,
        max_tokens: int | None = None,
        extra: dict | None = None,
        stream: bool = True,
        include_usage: bool = False,
    ) -> ChatResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "top_p": top_p,
            "stream": bool(stream),
        }
        if seed is not None:
            payload["seed"] = int(seed)
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        if tools:
            payload["tools"] = tools
            payload.setdefault("tool_choice", "auto")
        if include_usage and stream:
            options = payload.get("stream_options")
            options = dict(options) if isinstance(options, dict) else {}
            options["include_usage"] = True
            payload["stream_options"] = options
        if extra:
            payload.update(extra)
        import os as _os

        if _os.environ.get("AGX_DEBUG_PAYLOAD"):
            print(
                "[agx-payload]",
                {key: payload.get(key) for key in ("stream", "max_tokens", "tool_choice", "chat_template_kwargs")},
                flush=True,
            )
        started_at = time.time()
        client = self._client()
        if stream:
            return await self._chat_stream(client, payload, started_at)
        return await self._chat_once(client, payload, started_at)

    async def _chat_once(self, client: httpx.AsyncClient, payload: dict, started_at: float) -> ChatResponse:
        try:
            response = await client.post(self.url, json=payload)
        except httpx.HTTPError as exc:
            raise ClientError(f"request to {self.url} failed: {exc}") from exc
        body = response.text
        if response.status_code >= 400:
            raise ClientError(
                f"HTTP {response.status_code} from {self.url}: {body[:500]}",
                status=response.status_code,
                body=body[:500],
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ClientError(f"invalid JSON from {self.url}: {exc}", status=response.status_code, body=body[:500]) from exc
        finished_at = time.time()
        choice = (data.get("choices") or [{}])[0] if isinstance(data, dict) else {}
        message = choice.get("message") or {}
        return _finalize(
            started_at=started_at,
            finished_at=finished_at,
            first_token_at=None,
            content=message.get("content") or "",
            reasoning=message.get("reasoning_content") or message.get("reasoning") or "",
            structured_calls=message.get("tool_calls"),
            usage=data.get("usage") or {},
            finish_reason=choice.get("finish_reason"),
            raw=data,
        )

    async def _chat_stream(self, client: httpx.AsyncClient, payload: dict, started_at: float) -> ChatResponse:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        call_order: list[int] = []
        calls: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] = {}
        finish_reason: str | None = None
        first_token_at: float | None = None
        chunks = 0
        last_chunk: dict[str, Any] = {}
        try:
            async with client.stream("POST", self.url, json=payload) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise ClientError(
                        f"HTTP {response.status_code} from {self.url}: {body[:500]}",
                        status=response.status_code,
                        body=body[:500],
                    )
                current_event: str | None = None
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("event:"):
                        current_event = line[6:].strip()
                        continue
                    if line.startswith("data:"):
                        raw = line[5:].strip()
                    elif line.startswith(":"):
                        continue
                    else:
                        raw = line.strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        break
                    try:
                        chunk = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if current_event == "agx.error":
                        error = chunk.get("error")
                        detail = ""
                        if isinstance(error, dict):
                            detail = str(error.get("message") or error)
                        elif error:
                            detail = str(error)
                        raise ClientError(
                            "gateway reported an upstream error: " + (detail or raw[:300])
                        )
                    current_event = None
                    chunks += 1
                    last_chunk = chunk
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0] or {}
                    delta = choice.get("delta") or {}
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if reasoning:
                        reasoning_parts.append(str(reasoning))
                        if first_token_at is None:
                            first_token_at = time.time()
                    content = delta.get("content")
                    if content:
                        content_parts.append(str(content))
                        if first_token_at is None:
                            first_token_at = time.time()
                    tool_deltas = delta.get("tool_calls")
                    if tool_deltas:
                        if first_token_at is None:
                            first_token_at = time.time()
                        _accumulate_tool_deltas(tool_deltas, calls, call_order)
        except httpx.HTTPError as exc:
            raise ClientError(f"stream from {self.url} failed: {exc}") from exc
        finished_at = time.time()
        structured = [calls[index] for index in call_order if calls.get(index)]
        raw = {"stream": True, "chunks": chunks, "finish_reason": finish_reason, "usage": usage, "last_chunk": last_chunk}
        return _finalize(
            started_at=started_at,
            finished_at=finished_at,
            first_token_at=first_token_at,
            content="".join(content_parts),
            reasoning="".join(reasoning_parts),
            structured_calls=structured,
            usage=usage,
            finish_reason=finish_reason,
            raw=raw,
        )


def _accumulate_tool_deltas(
    deltas: list[Any],
    calls: dict[int, dict[str, Any]],
    order: list[int],
) -> None:
    for item in deltas:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if not isinstance(index, int):
            index = len(order)
        entry = calls.get(index)
        if entry is None:
            entry = {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
            calls[index] = entry
            order.append(index)
        if item.get("id"):
            entry["id"] = item["id"]
        function = item.get("function") or {}
        if function.get("name"):
            entry["function"]["name"] = function["name"]
        fragment = function.get("arguments")
        if isinstance(fragment, dict):
            entry["function"]["arguments"] = json.dumps(fragment, ensure_ascii=False)
        elif fragment:
            entry["function"]["arguments"] += str(fragment)


async def reset_gateway(
    base_url: str,
    timeout_s: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    """POST /v1/agx/reset. Best effort: returns False instead of raising."""
    url = (base_url or "").rstrip("/") + "/v1/agx/reset"
    try:
        async with httpx.AsyncClient(timeout=timeout_s, transport=transport) as client:
            response = await client.post(url)
            return response.status_code < 400
    except httpx.HTTPError:
        return False
