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
    invoices = _load(ws, "invoices.csv")
    payments = _load(ws, "payments.csv")
    paid = {}
    for payment in payments:
        if payment["payment_status"].strip().upper() == "SUCCESS":
            key = payment["invoice_id"].strip()
            paid[key] = paid.get(key, Decimal(0)) + _dec(payment["paid_cents"])
    total = Decimal(0)
    count = 0
    for invoice in invoices:
        status = invoice["invoice_status"].strip().upper()
        if status not in {"OPEN", "SENT"}:
            continue
        total_cents = _dec(invoice["invoice_total_cents"])
        if naive:
            total += total_cents
            count += 1
            continue
        remaining = total_cents - paid.get(invoice["invoice_id"].strip(), Decimal(0))
        if remaining > 0:
            total += remaining
            count += 1
    return {"outstanding_usd": _money(total / Decimal(100)), "open_invoices": count}


CONFIG = {'invoice_file': 'invoices.csv', 'payment_file': 'payments.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
