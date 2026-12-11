"""Unit tests for the thinking-aware schema guard."""

from __future__ import annotations

import json

from eval_harness.models import ToolCallRec
from gateway.config import SchemaGuardConfig
from gateway.guards.schema_guard import RETRY_MARKER, SchemaGuard
from gateway.guards.think_split import split_think


def make_guard(**overrides) -> SchemaGuard:
    values = {"strip_upstream_grammar": True, "max_retries": 1}
    values.update(overrides)
    return SchemaGuard(SchemaGuardConfig(**values))


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {"name": "no_args", "parameters": {"type": "object", "properties": {}}},
    },
]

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


def call(name: str, arguments, call_id: str = "c1") -> ToolCallRec:
    text = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return ToolCallRec(id=call_id, name=name, arguments=text)


def test_strip_grammar_removes_only_grammar_fields():
    payload = {
        "messages": [],
        "response_format": {"type": "json_object"},
        "grammar": "root ::= x",
        "json_schema": {"a": 1},
        "top_k": 5,
    }
    guard = make_guard()
    out, changed = guard.strip_grammar(payload)
    assert changed is True
    assert "response_format" not in out
    assert "grammar" not in out
    assert "json_schema" not in out
    assert out["top_k"] == 5
    assert payload["response_format"] == {"type": "json_object"}  # input not mutated

    out2, changed2 = make_guard(strip_upstream_grammar=False).strip_grammar(payload)
    assert changed2 is False
    assert out2["response_format"] == {"type": "json_object"}


def test_validate_tool_calls():
    guard = make_guard()
    assert guard.validate_tool_calls([call("write_file", {"path": "a.txt", "content": "x"})], TOOLS) == []
    assert guard.validate_tool_calls([call("no_args", {})], TOOLS) == []
    assert guard.validate_tool_calls([call("write_file", {"path": "a", "content": "b"})], []) == []

    bad = guard.validate_tool_calls([call("write_file", {"path": 3})], TOOLS)
    assert any("$.path" in error and "is not of type 'string'" in error for error in bad)
    assert any("content" in error and "required" in error for error in bad)

    unknown = guard.validate_tool_calls([call("nope", {})], TOOLS)
    assert unknown and "undeclared tool 'nope'" in unknown[0]

    broken = guard.validate_tool_calls([call("write_file", '{"path": ')], TOOLS)
    assert broken and "not valid JSON" in broken[0]


def test_validate_payload():
    guard = make_guard()
    assert guard.validate_payload('{"count": 2}', ANSWER_FORMAT) == []
    errors = guard.validate_payload('{"count": "two"}', ANSWER_FORMAT)
    assert errors and "$.count" in errors[0] and "is not of type 'integer'" in errors[0]

    assert "not valid JSON" in guard.validate_payload("not json", ANSWER_FORMAT)[0]

    fence = chr(96) * 3
    fenced = fence + "json\n" + '{"count": 1}' + "\n" + fence
    assert guard.validate_payload(fenced, ANSWER_FORMAT) == []

    assert "must be a JSON object" in guard.validate_payload("[1, 2]", {"type": "json_object"})[0]
    assert guard.validate_payload("anything", None) == []
    assert guard.validate_payload("anything", {"type": "text"}) == []
    assert "missing a schema" in guard.validate_payload("{}", {"type": "json_schema"})[0]


def test_retry_messages_include_exact_errors():
    guard = make_guard()
    messages = [{"role": "user", "content": "do it"}]
    errors = ["final answer schema violation at '$.count': 'two' is not of type 'integer'"]
    out = guard.retry_messages(messages, errors, '{"count": "two"}')
    assert len(out) == 3
    assert out[1]["role"] == "assistant" and "two" in out[1]["content"]
    assert RETRY_MARKER in out[2]["content"]
    assert errors[0] in out[2]["content"]
    assert messages == [{"role": "user", "content": "do it"}]


def test_retry_partial_is_capped():
    guard = make_guard()
    out = guard.retry_messages([], ["e"], "x" * (guard.partial_limit + 50))
    assert out[0]["content"].startswith("...")
    assert len(out[0]["content"]) <= guard.partial_limit + 3


def test_thinking_aware_validation_uses_answer_segment_only():
    guard = make_guard()
    text = '<think >{"count": "two"}</think >{"count": 2}'
    answer, think = split_think(text)
    assert think == '{"count": "two"}'
    assert answer == '{"count": 2}'
    assert guard.validate_payload(answer, ANSWER_FORMAT) == []
    think_errors = guard.validate_payload(think, ANSWER_FORMAT)
    assert think_errors and "is not of type 'integer'" in think_errors[0]
