"""Adaptive reasoning-effort routing (CONTRACT 4.4)."""

from __future__ import annotations

import copy
import json
from typing import Any

from ..config import EffortRouterConfig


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
    return ""


def count_tool_errors(messages: list[dict[str, Any]]) -> int:
    """Count tool results that visibly carry an error.

    Recognises the harness convention ({"ok": false, "error_kind": ...}), an explicit is_error flag,
    and common textual error prefixes. Deliberately heuristic: the router is a cost optimisation,
    not a correctness oracle.
    """
    errors = 0
    for message in messages or []:
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        if message.get("is_error") is True:
            errors += 1
            continue
        text = _content_text(message.get("content")).strip()
        if not text:
            continue
        lowered = text.lower()
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            if parsed.get("ok") is False or parsed.get("error") or parsed.get("error_kind"):
                errors += 1
                continue
        if lowered.startswith(("error", "traceback", "exception")):
            errors += 1
            continue
        if '"error"' in lowered[:300] or "error_kind" in lowered[:300]:
            errors += 1
    return errors


class EffortRouter:
    """Cheap by default, expensive when the evidence says so."""

    def __init__(self, cfg: EffortRouterConfig) -> None:
        self.cfg = cfg

    def explicit(self, payload: dict[str, Any]) -> str | None:
        value = payload.get("reasoning_effort")
        return str(value) if value is not None else None

    def initial(self, payload: dict[str, Any]) -> str | None:
        explicit = self.explicit(payload)
        if not self.cfg.enabled:
            return explicit
        if explicit is not None and not self.cfg.override_explicit:
            return explicit
        threshold = self.cfg.escalate_after_tool_errors
        if threshold > 0:
            messages = payload.get("messages")
            errors = count_tool_errors(messages if isinstance(messages, list) else [])
            if errors >= threshold:
                return self.cfg.escalate_to
        return self.cfg.default_effort

    def escalate(self, payload: dict[str, Any], reason: str = "") -> dict[str, Any]:
        updated = copy.deepcopy(payload)
        if not self.cfg.enabled:
            return updated
        explicit = self.explicit(payload)
        if explicit is not None and not self.cfg.override_explicit and explicit != self.cfg.escalate_to:
            return updated
        updated["reasoning_effort"] = self.cfg.escalate_to
        return updated
