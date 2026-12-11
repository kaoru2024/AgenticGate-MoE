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
    payments = _load(ws, "payments.csv")
    shipments = _load(ws, "shipments.csv")
    shipped = {row["order_id"].strip() for row in shipments}
    good = [
        row
        for row in payments
        if row["payment_status"].strip().upper() == "SETTLED" and row["order_id"].strip() in shipped
    ]
    if naive:
        multiplicity = {}
        for row in shipments:
            key = row["order_id"].strip()
            multiplicity[key] = multiplicity.get(key, 0) + 1
        total = sum((_dec(row["amount_cents"]) * multiplicity.get(row["order_id"].strip(), 1) for row in good), Decimal(0))
    else:
        total = sum((_dec(row["amount_cents"]) for row in good), Decimal(0))
    count = len({row["order_id"].strip() for row in good})
    return {"collected_usd": _money(total / Decimal(100)), "paid_shipped_orders": count}


CONFIG = {'orders': 'orders.csv', 'payments': 'payments.csv', 'shipments': 'shipments.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
