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


def _value(text):
    text = (text or "").strip()
    return Decimal(0) if text.upper() in {"", "NULL"} else Decimal(text)


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    if naive:
        total = sum((Decimal(row["ytd_total_cents"]) for row in rows), Decimal(0))
        count = len(rows)
    else:
        total = Decimal(0)
        count = 0
        for row in rows:
            q1 = _value(row["jan_cents"]) + _value(row["feb_cents"]) + _value(row["mar_cents"])
            total += q1
            if q1 != 0:
                count += 1
    return {"q1_total_usd": _money(total / Decimal(100)), "account_count": count}


CONFIG = {'file': 'quarterly_extract.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
