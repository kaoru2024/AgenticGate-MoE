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
    total = Decimal(0)
    count = 0
    for row in rows:
        amount = _dec(row["amount_cents"]) / Decimal(100)
        if naive:
            flag = row["payment_flag"].strip().upper()
            if flag == "Y":
                continue
            total += amount
            count += 1
            continue
        raw_paid = row["paid_amount_usd"].strip()
        paid = Decimal(0) if raw_paid.upper() in {"", "NULL"} else Decimal(raw_paid)
        remaining = amount - paid
        if remaining > 0:
            total += remaining
            count += 1
    return {"outstanding_usd": _money(total), "open_invoices": count}


CONFIG = {'file': 'invoices_dirty.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
