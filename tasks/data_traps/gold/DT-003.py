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
    captures = _load(ws, "captures.csv")
    refunds = _load(ws, "refunds_combined.csv")
    total = sum((_dec(row["amount_cents"]) for row in captures), Decimal(0))
    good = [row for row in refunds if row["status"].strip().lower() == "succeeded"]
    if not naive:
        distinct = {}
        for row in good:
            distinct.setdefault(row["refund_ref"].strip(), row)
        good = list(distinct.values())
    total += sum((_dec(row["amount_cents"]) for row in good), Decimal(0))
    return {"net_usd": _money(total / Decimal(100)), "refund_count": len(good)}


CONFIG = {'file': 'captures.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
