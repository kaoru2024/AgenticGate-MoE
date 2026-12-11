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
    sales = _load(ws, "multi_currency_sales.csv")
    rates = _load(ws, "fx_monthly.csv")
    rate_map = {
        (row["month"].strip(), row["currency"].strip()): Decimal(row["rate_to_eur"].strip())
        for row in rates
    }
    decimals = {"JPY": 0, "USD": 2, "EUR": 2, "GBP": 2}
    total = Decimal(0)
    for sale in sales:
        currency = sale["currency"].strip()
        raw = Decimal(sale["amount_minor"].strip())
        if naive:
            major = raw / Decimal(100)
        else:
            major = raw / (Decimal(10) ** decimals[currency])
        rate = rate_map[(sale["sold_month"].strip(), currency)]
        total += (major * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"total_eur": _money(total), "sale_count": len(sales)}


CONFIG = {'sales': 'multi_currency_sales.csv', 'rates': 'fx_monthly.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
