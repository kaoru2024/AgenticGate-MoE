"""Self-healing guards for the AgenticGate gateway (CONTRACT section 4.4)."""

from __future__ import annotations

from .effort_router import EffortRouter, count_tool_errors
from .history_loss import HistoryLossGuard
from .loop_breaker import LoopBreaker, Trip
from .schema_guard import RETRY_MARKER, SchemaGuard
from .think_split import ThinkStreamSplitter, split_think, strip_think

__all__ = [
    "EffortRouter",
    "HistoryLossGuard",
    "LoopBreaker",
    "RETRY_MARKER",
    "SchemaGuard",
    "ThinkStreamSplitter",
    "Trip",
    "count_tool_errors",
    "split_think",
    "strip_think",
]
