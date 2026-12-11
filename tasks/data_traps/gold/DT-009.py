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


def _parse(text):
    text = text.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def _dec(text):
    text = (text or "").strip()
    return Decimal(text) if text else Decimal(0)


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    offset = timezone(timedelta(minutes=cfg["offset_minutes"]))
    target = date.fromisoformat(cfg["target_date"])
    total = Decimal(0)
    count = 0
    for row in rows:
        raw = row[cfg["time_col"]]
        if naive:
            keep = raw[:10] == cfg["target_date"]
        else:
            keep = _parse(raw).astimezone(offset).date() == target
        if keep:
            total += _dec(row[cfg["amount_col"]])
            count += 1
    return {cfg["total_key"]: _money(total / Decimal(100)), cfg["count_key"]: count}


CONFIG = {'file': 'pos_transactions.csv', 'time_col': 'occurred_at', 'amount_col': 'amount_cents', 'offset_minutes': -300, 'target_date': '2026-03-02', 'total_key': 'business_day_usd', 'count_key': 'txn_count'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
