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
    charges = _load(ws, "charges.csv")
    refunds = _load(ws, "refunds.csv")
    grouped = {}
    for charge in charges:
        grouped.setdefault(charge["order_id"].strip(), []).append(charge)
    for order_id in grouped:
        grouped[order_id].sort(key=lambda row: (row["charged_at"], row["charge_id"]))
    refund_by_order = {}
    for refund in refunds:
        if refund["refund_status"].strip().upper() != "SUCCESS":
            continue
        refund_by_order.setdefault(refund["order_id"].strip(), []).append(refund)
    for order_id in refund_by_order:
        refund_by_order[order_id].sort(key=lambda row: (row["refunded_at"], row["refund_id"]))

    if naive:
        total_charges = sum((int(row["charge_amount_cents"]) for row in charges), 0)
        total_refunds = sum(
            (int(row["refund_cents"]) for rows in refund_by_order.values() for row in rows), 0
        )
        fully = 0
        for order_id, order_charges in grouped.items():
            refunded = sum(int(row["refund_cents"]) for row in refund_by_order.get(order_id, []))
            charged = sum(int(row["charge_amount_cents"]) for row in order_charges)
            if refunded >= charged:
                fully += len(order_charges)
        return {
            "outstanding_usd": _money(Decimal(total_charges - total_refunds) / Decimal(100)),
            "charges_fully_refunded": fully,
        }

    outstanding = 0
    fully = 0
    for order_id, order_charges in grouped.items():
        remaining = [int(row["charge_amount_cents"]) for row in order_charges]
        for refund in refund_by_order.get(order_id, []):
            amount = int(refund["refund_cents"])
            for index in range(len(remaining)):
                if amount <= 0:
                    break
                take = min(amount, remaining[index])
                remaining[index] -= take
                amount -= take
        outstanding += sum(remaining)
        fully += sum(1 for value in remaining if value == 0)
    return {
        "outstanding_usd": _money(Decimal(outstanding) / Decimal(100)),
        "charges_fully_refunded": fully,
    }


CONFIG = {'charges': 'charges.csv', 'refunds': 'refunds.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
