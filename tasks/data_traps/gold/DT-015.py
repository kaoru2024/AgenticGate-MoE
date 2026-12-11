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
    total_cents = Decimal(0)
    estimated = 0
    for row in rows:
        raw = row["fee_cents"].strip()
        gross = Decimal(row["gross_cents"].strip())
        if naive:
            fee = Decimal(0) if raw.upper() in {"", "NULL"} else Decimal(raw)
            total_cents += fee
            if fee == 0:
                estimated += 1
            continue
        if raw.upper() in {"", "NULL"}:
            estimate = (gross * Decimal(cfg["estimate_rate"])).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            total_cents += estimate
            estimated += 1
        else:
            total_cents += Decimal(raw)
    return {"total_fee_usd": _money(total_cents / Decimal(100)), "estimated_rows": estimated}


CONFIG = {'file': 'payout_fees.csv', 'estimate_rate': '0.019'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
