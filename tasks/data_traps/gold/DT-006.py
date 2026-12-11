"""Generated module for the AgenticGate-MoE deterministic trap bank."""
from __future__ import annotations

import csv  # noqa: F401
import json  # noqa: F401
import sys  # noqa: F401
from datetime import UTC, date, datetime, timedelta, timezone  # noqa: F401
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal  # noqa: F401
from pathlib import Path  # noqa: F401


def _load(ws, name):
    with (Path(ws) / name).open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _dec(text):
    text = (text or "").strip()
    return Decimal(text) if text else Decimal(0)


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute(ws, cfg, naive=False):
    orders = _load(ws, "orders.csv")
    captures = _load(ws, "captures.csv")
    if naive:
        good = [row for row in orders if row["order_status"].strip().upper() == "COMPLETED"]
        total = sum((_dec(row["order_total_cents"]) for row in good), Decimal(0))
        count = len(good)
    else:
        good = [row for row in captures if row["capture_status"].strip().upper() == "CAPTURED"]
        total = sum((_dec(row["captured_cents"]) for row in good), Decimal(0))
        count = len({row["order_id"] for row in good})
    return {"captured_usd": _money(total / Decimal(100)), "captured_orders": count}


CONFIG = {'order_file': 'orders.csv', 'capture_file': 'captures.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
