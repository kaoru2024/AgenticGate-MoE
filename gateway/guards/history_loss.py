"""History-loss guard: re-anchor constraints and tool results when thinking is disabled (CONTRACT 4.4)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..config import HistoryLossConfig

_TRUNC_NOTE = "\n[AGX-ANCHOR-TRUNCATED]"


def _content_text(content: Any) -> str:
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


def message_has_marker(message: dict[str, Any], marker: str) -> bool:
    return marker in _content_text(message.get("content"))


class HistoryLossGuard:
    """Detects reasoning-off multi-turn requests and injects one deterministic state anchor.

    The anchor restates the original system constraints and a deterministic digest (preview plus
    SHA-256 prefix) of the most recent tool results. It is inserted right before the latest user
    turn so the user request stays last while the recovered state is fresh.
    """

    def __init__(self, cfg: HistoryLossConfig) -> None:
        self.cfg = cfg

    def _off_values(self) -> set[str]:
        return {str(value).strip().lower() for value in self.cfg.effort_off_values}

    def _effort_candidates(self, payload: dict[str, Any]) -> list[Any]:
        candidates: list[Any] = [payload.get("reasoning_effort")]
        reasoning = payload.get("reasoning")
        if isinstance(reasoning, dict):
            candidates.append(reasoning.get("effort"))
        extra = payload.get("extra_body")
        if isinstance(extra, dict):
            candidates.append(extra.get("reasoning_effort"))
        return candidates

    def is_effort_off(self, payload: dict[str, Any]) -> bool:
        off_values = self._off_values()
        for candidate in self._effort_candidates(payload):
            if candidate is None:
                continue
            if isinstance(candidate, bool):
                if candidate is False:
                    return True
                continue
            if isinstance(candidate, (int, float)) and candidate == 0:
                return True
            if str(candidate).strip().lower() in off_values:
                return True
        for container in (payload, payload.get("chat_template_kwargs")):
            if isinstance(container, dict) and container.get("enable_thinking") is False:
                return True
        return False

    @staticmethod
    def history_turns(messages: list[dict[str, Any]]) -> int:
        return sum(
            1 for message in messages if isinstance(message, dict) and message.get("role") != "system"
        )

    def apply(
        self, messages: list[dict[str, Any]], payload: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        copied = [dict(message) for message in messages if isinstance(message, dict)]
        actions: dict[str, Any] = {
            "effort_off": self.is_effort_off(payload),
            "history_turns": self.history_turns(copied),
            "anchor_injected": False,
            "anchor_exists": False,
            "marker": self.cfg.marker,
        }
        if not self.cfg.enabled:
            actions["skipped"] = "disabled"
            return copied, actions
        if not actions["effort_off"]:
            actions["skipped"] = "effort-not-off"
            return copied, actions
        if actions["history_turns"] < self.cfg.min_turns:
            actions["skipped"] = "history-too-short"
            return copied, actions
        if any(message_has_marker(message, self.cfg.marker) for message in copied):
            actions["anchor_exists"] = True
            actions["skipped"] = "anchor-present"
            return copied, actions
        anchor, digested = self.build_anchor(copied)
        index = len(copied)
        if copied and copied[-1].get("role") == "user":
            index = len(copied) - 1
        copied.insert(index, {"role": "user", "content": anchor})
        actions.update(
            anchor_injected=True,
            anchor_chars=len(anchor),
            tool_results_digested=digested,
            anchor_index=index,
        )
        return copied, actions

    def build_anchor(self, messages: list[dict[str, Any]]) -> tuple[str, int]:
        cfg = self.cfg
        system_texts = [
            _content_text(message.get("content")).strip()
            for message in messages
            if message.get("role") == "system"
        ]
        system_texts = [text for text in system_texts if text]
        constraints = (
            "\n".join(system_texts)
            if system_texts
            else "(no system prompt was provided; follow the latest user request.)"
        )
        constraint_budget = max(200, cfg.max_anchor_chars // 2)
        if len(constraints) > constraint_budget:
            constraints = constraints[:constraint_budget].rstrip() + " ..."

        tool_lines: list[str] = []
        if cfg.reanchor_tool_results and cfg.last_tool_results > 0:
            tool_messages = [message for message in messages if message.get("role") == "tool"]
            selected = tool_messages[-cfg.last_tool_results :]
            first_index = len(tool_messages) - len(selected) + 1
            for offset, message in enumerate(selected):
                tool_lines.append(self._digest_line(first_index + offset, message))

        head = (
            f"{cfg.marker} Reasoning effort was disabled for this multi-turn request, so earlier turn "
            "state may be lost. Restated state follows. Honor these constraints and do not redo "
            "completed work.\n\n"
            f"Original constraints:\n{constraints}\n"
        )
        footer = (
            "\nContinue the pending task. Verify current state before acting; do not repeat an action "
            "whose digest is listed above."
        )
        if not tool_lines:
            return self._truncate(head + "\n" + footer), 0

        header = "\nTool result digests (deterministic; most recent last):\n"
        budget = cfg.max_anchor_chars - len(head) - len(header) - len(footer)
        selected_lines: list[str] = []
        used = 0
        for line in reversed(tool_lines):
            cost = len(line) + 1
            if used + cost > budget:
                break
            selected_lines.append(line)
            used += cost
        selected_lines.reverse()
        if not selected_lines:
            return self._truncate(head + "\n" + footer), 0
        anchor = head + header + "\n".join(selected_lines) + footer
        return self._truncate(anchor), len(selected_lines)

    def _digest_line(self, ordinal: int, message: dict[str, Any]) -> str:
        text = _content_text(message.get("content"))
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        snippet = " ".join(text.split())[: self.cfg.tool_snippet_chars]
        identifier = message.get("tool_call_id") or message.get("name") or "-"
        return (
            f"- [#{ordinal}] id={identifier} sha256={digest} chars={len(text)} "
            f"snippet={json.dumps(snippet, ensure_ascii=False)}"
        )

    def _truncate(self, text: str) -> str:
        limit = self.cfg.max_anchor_chars
        if len(text) <= limit:
            return text
        keep = max(0, limit - len(_TRUNC_NOTE))
        return text[:keep].rstrip() + _TRUNC_NOTE
