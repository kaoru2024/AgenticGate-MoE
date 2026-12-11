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
    sales = _load(ws, "sales_by_day.csv")
    rates = _load(ws, "fx_rates.csv")
    rate_map = {}
    for row in rates:
        rate_map[(row["rate_date"].strip(), row["currency"].strip())] = Decimal(row["rate_to_usd"].strip())
    latest = {}
    if naive:
        for row in rates:
            currency = row["currency"].strip()
            if currency not in latest or row["rate_date"] > latest[currency][0]:
                latest[currency] = (row["rate_date"], Decimal(row["rate_to_usd"].strip()))
    total = Decimal(0)
    for sale in sales:
        currency = sale["currency"].strip()
        if naive:
            rate = latest[currency][1]
        else:
            rate = rate_map[(sale["sold_on"].strip(), currency)]
        amount = Decimal(sale["amount_minor"].strip()) / Decimal(100)
        total += (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"total_usd": _money(total), "sale_count": len(sales)}


CONFIG = {'sales': 'sales_by_day.csv', 'rates': 'fx_rates.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
