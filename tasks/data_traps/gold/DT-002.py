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
    rows = _load(ws, cfg["file"])
    kept = [row for row in rows if row["status"].strip().lower() == "succeeded"]
    if not naive:
        first = {}
        for row in kept:
            key = row["payment_event_id"].strip()
            current = first.get(key)
            if current is None or row["received_at"] < current["received_at"]:
                first[key] = row
        kept = list(first.values())
    total = sum((_dec(row["amount_cents"]) for row in kept), Decimal(0)) / Decimal(100)
    return {"net_usd": _money(total), "event_count": len(kept)}


CONFIG = {'file': 'payment_events.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
