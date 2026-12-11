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


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    total_cents = Decimal(0)
    for row in rows:
        gross = Decimal(row["gross_cents"].strip())
        bps = Decimal(row["fee_bps"].strip())
        exact = gross * bps / Decimal(10000)
        if naive:
            fee = Decimal(str(round(float(exact))))
        else:
            fee = exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        total_cents += gross - fee
    return {"net_settled_usd": _money(total_cents / Decimal(100)), "settlement_count": len(rows)}


CONFIG = {'file': 'settlements.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
