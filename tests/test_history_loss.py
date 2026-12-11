"""Unit tests for the history-loss guard."""

from __future__ import annotations

import hashlib

from gateway.config import HistoryLossConfig
from gateway.guards.history_loss import HistoryLossGuard


def make_guard(**overrides) -> HistoryLossGuard:
    values = {"min_turns": 3, "max_anchor_chars": 6000}
    values.update(overrides)
    return HistoryLossGuard(HistoryLossConfig(**values))


def base_messages(tool_contents=("total=10",)):
    messages = [
        {"role": "system", "content": "Keep totals in USD. Never double count reversals."},
        {"role": "user", "content": "compute the refund total"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "exec_python", "arguments": "{}"}}
            ],
        },
    ]
    for index, content in enumerate(tool_contents, start=1):
        messages.append({"role": "tool", "tool_call_id": "c" + str(index), "content": content})
    messages.append({"role": "user", "content": "final answer?"})
    return messages


def test_is_effort_off():
    guard = make_guard()
    for off in ("off", "none", "NONE", "false", "0", False, 0):
        assert guard.is_effort_off({"reasoning_effort": off}), off
    assert not guard.is_effort_off({})
    assert not guard.is_effort_off({"reasoning_effort": "low"})
    assert guard.is_effort_off({"reasoning": {"effort": "none"}})
    assert guard.is_effort_off({"chat_template_kwargs": {"enable_thinking": False}})
    assert not guard.is_effort_off({"chat_template_kwargs": {"enable_thinking": True}})


def test_noop_when_effort_not_off():
    guard = make_guard()
    messages = base_messages()
    out, actions = guard.apply(messages, {"reasoning_effort": "low"})
    assert out == messages
    assert actions["anchor_injected"] is False
    assert actions["skipped"] == "effort-not-off"


def test_noop_when_disabled_or_short():
    guard = make_guard()
    messages = base_messages()
    out, actions = guard.apply(messages, {"reasoning_effort": "none"})
    assert actions["anchor_injected"] is True

    disabled = make_guard(enabled=False)
    out, actions = disabled.apply(messages, {"reasoning_effort": "none"})
    assert out == messages
    assert actions["anchor_injected"] is False
    assert actions["skipped"] == "disabled"

    short = [{"role": "user", "content": "only one turn"}]
    out, actions = guard.apply(short, {"reasoning_effort": "none"})
    assert actions["anchor_injected"] is False
    assert actions["skipped"] == "history-too-short"


def test_injects_deterministic_anchor_before_last_user():
    guard = make_guard()
    messages = base_messages()
    out, actions = guard.apply(messages, {"reasoning_effort": "none"})
    assert actions["anchor_injected"] is True
    assert actions["anchor_index"] == len(messages) - 1
    assert len(out) == len(messages) + 1
    assert out[-1] == messages[-1]
    anchor = out[-2]["content"]
    assert anchor.startswith("[AGX-STATE-ANCHOR]")
    assert "Never double count reversals." in anchor
    assert len(messages) == 5  # input not mutated
    first, _ = guard.build_anchor(messages)
    second, _ = guard.build_anchor(messages)
    assert first == second == anchor


def test_tool_digest_is_content_addressed():
    guard = make_guard()
    anchor_a, _ = guard.build_anchor(base_messages(("total=10",)))
    anchor_b, _ = guard.build_anchor(base_messages(("total=11",)))
    expected = hashlib.sha256(b"total=10").hexdigest()[:16]
    assert expected in anchor_a
    assert anchor_a != anchor_b


def test_existing_anchor_is_not_duplicated():
    guard = make_guard()
    messages = base_messages()
    messages.append({"role": "user", "content": "[AGX-STATE-ANCHOR] already injected"})
    out, actions = guard.apply(messages, {"reasoning_effort": "none"})
    assert actions["anchor_exists"] is True
    assert actions["anchor_injected"] is False
    assert len(out) == len(messages)


def test_anchor_is_capped():
    guard = make_guard(max_anchor_chars=300)
    messages = [{"role": "system", "content": "S" * 5000}, {"role": "user", "content": "u"}]
    for index in range(8):
        messages.append({"role": "tool", "tool_call_id": "c" + str(index), "content": "T" * 500})
    messages.append({"role": "user", "content": "final"})
    anchor, digested = guard.build_anchor(messages)
    assert len(anchor) <= 300
    assert "[AGX-ANCHOR-TRUNCATED]" in anchor or digested < 8


def test_reanchor_disabled_and_tool_limit():
    messages = base_messages(("RESULT-1", "RESULT-2", "RESULT-3"))
    no_tools = make_guard(reanchor_tool_results=False)
    anchor, digested = no_tools.build_anchor(messages)
    assert digested == 0
    assert "sha256=" not in anchor

    limited = make_guard(last_tool_results=2)
    anchor, digested = limited.build_anchor(messages)
    assert digested == 2
    assert "[#2]" in anchor and "[#3]" in anchor
    assert "[#1]" not in anchor


def test_history_turns_ignores_system():
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    assert HistoryLossGuard.history_turns(messages) == 1


def test_marker_is_configurable():
    guard = make_guard(marker="[CUSTOM-ANCHOR]")
    anchor, _ = guard.build_anchor(base_messages())
    assert anchor.startswith("[CUSTOM-ANCHOR]")
