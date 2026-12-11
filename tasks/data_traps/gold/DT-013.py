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


def _parse_processed(text):
    text = text.strip()
    if not text:
        return None
    if text.endswith("Z"):
        return datetime.fromisoformat(text[:-1] + "+00:00")
    if "T" in text:
        return datetime.fromisoformat(text)
    return datetime.strptime(text, "%m/%d/%Y %H:%M").replace(tzinfo=UTC)


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    year, month = (int(part) for part in cfg["target_month"].split("-"))
    total = Decimal(0)
    count = 0
    for row in rows:
        raw = row[cfg["time_col"]].strip()
        if naive:
            keep = raw.startswith(cfg["target_month"])
        else:
            moment = _parse_processed(raw)
            if moment is None:
                keep = False
            else:
                moment = moment.astimezone(UTC)
                keep = moment.year == year and moment.month == month
        if keep:
            total += _dec(row[cfg["amount_col"]])
            count += 1
    return {cfg["total_key"]: _money(total / Decimal(100)), cfg["count_key"]: count}


CONFIG = {'file': 'refunds_processed.csv', 'time_col': 'processed_at', 'amount_col': 'amount_cents', 'target_month': '2026-10', 'total_key': 'october_refunds_usd', 'count_key': 'refund_count'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
