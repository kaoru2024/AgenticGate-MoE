"""SSE helpers and typed views over raw OpenAI-compatible payloads (CONTRACT sections 4.1-4.3)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from eval_harness.models import ToolCallRec

SSE_DONE = "data: [DONE]\n\n"


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def sse_data(data: str | dict[str, Any]) -> str:
    text = data if isinstance(data, str) else json_dumps(data)
    return f"data: {text}\n\n"


def sse_event(event: str, data: str | dict[str, Any]) -> str:
    text = data if isinstance(data, str) else json_dumps(data)
    return f"event: {event}\ndata: {text}\n\n"


def content_text(content: Any) -> str:
    """Flatten OpenAI message content (string or list of parts) into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return ""


@dataclass(frozen=True, slots=True)
class StreamDelta:
    content: str = ""
    reasoning: str = ""
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    has_tool_calls: bool = False


@dataclass(frozen=True, slots=True)
class CompletionView:
    answer: str
    think: str
    raw_content: str
    finish_reason: str | None
    tool_calls: list[ToolCallRec]
    usage: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SSEEvent:
    data: str
    event: str | None = None

    def encode(self) -> str:
        if self.event:
            return sse_event(self.event, self.data)
        return sse_data(self.data)


def _tool_call_rec(call_id: str, name: str, arguments: Any) -> ToolCallRec:
    if isinstance(arguments, dict):
        return ToolCallRec(id=call_id, name=name, arguments=json_dumps(arguments), parsed_arguments=arguments)
    if isinstance(arguments, str):
        parsed: dict[str, Any] | None = None
        try:
            value = json.loads(arguments)
            if isinstance(value, dict):
                parsed = value
        except ValueError:
            parsed = None
        return ToolCallRec(id=call_id, name=name, arguments=arguments, parsed_arguments=parsed)
    return ToolCallRec(id=call_id, name=name, arguments="{}", parsed_arguments={})


def parse_tool_calls(message: dict[str, Any]) -> list[ToolCallRec]:
    """Normalise structured tool_calls plus the legacy function_call shape."""
    calls: list[ToolCallRec] = []
    raw_calls = message.get("tool_calls")
    if isinstance(raw_calls, list):
        for index, raw in enumerate(raw_calls):
            if not isinstance(raw, dict):
                continue
            function = raw.get("function")
            function = function if isinstance(function, dict) else {}
            name = function.get("name") or raw.get("name") or ""
            arguments = function.get("arguments", raw.get("arguments"))
            calls.append(_tool_call_rec(str(raw.get("id") or f"call_{index}"), str(name), arguments))
    if not calls and isinstance(message.get("function_call"), dict):
        single = message["function_call"]
        calls.append(_tool_call_rec("call_0", str(single.get("name") or ""), single.get("arguments")))
    return calls


def parse_stream_chunk(data: str) -> StreamDelta | None:
    try:
        obj = json.loads(data)
    except (TypeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    choices = obj.get("choices")
    delta: dict[str, Any] = {}
    finish_reason: str | None = None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        first = choices[0]
        raw_delta = first.get("delta")
        if isinstance(raw_delta, dict):
            delta = raw_delta
        value = first.get("finish_reason")
        if isinstance(value, str):
            finish_reason = value
    usage = obj.get("usage")
    return StreamDelta(
        content=content_text(delta.get("content")),
        reasoning=content_text(delta.get("reasoning_content") or delta.get("reasoning")),
        finish_reason=finish_reason,
        usage=usage if isinstance(usage, dict) else None,
        has_tool_calls=bool(delta.get("tool_calls")),
    )


def extract_completion(response: dict[str, Any]) -> CompletionView:
    """Split a non-stream completion into answer / think / tool calls."""
    from .guards.think_split import split_think

    choices = response.get("choices")
    choice: dict[str, Any] = {}
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        choice = choices[0]
    raw_message = choice.get("message")
    message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
    raw_content = content_text(message.get("content"))
    reasoning = content_text(message.get("reasoning_content") or message.get("reasoning"))
    answer, tagged_think = split_think(raw_content)
    if reasoning and tagged_think:
        think = reasoning + "\n" + tagged_think
    else:
        think = reasoning or tagged_think
    finish_reason = choice.get("finish_reason")
    usage = response.get("usage")
    return CompletionView(
        answer=answer,
        think=think,
        raw_content=raw_content,
        finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        tool_calls=parse_tool_calls(message),
        usage=usage if isinstance(usage, dict) else {},
    )


@dataclass
class ChatRequest:
    """Typed accessors over the raw request payload (unknown params stay untouched)."""

    payload: dict[str, Any]

    @property
    def messages(self) -> list[dict[str, Any]]:
        value = self.payload.get("messages")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def stream(self) -> bool:
        return bool(self.payload.get("stream"))

    @property
    def model(self) -> str | None:
        value = self.payload.get("model")
        return str(value) if isinstance(value, str) else None

    @property
    def tools(self) -> list[dict[str, Any]]:
        value = self.payload.get("tools")
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    @property
    def response_format(self) -> dict[str, Any] | None:
        value = self.payload.get("response_format")
        return value if isinstance(value, dict) else None

    @property
    def reasoning_effort(self) -> Any:
        return self.payload.get("reasoning_effort")

    def get(self, key: str, default: Any = None) -> Any:
        return self.payload.get(key, default)
