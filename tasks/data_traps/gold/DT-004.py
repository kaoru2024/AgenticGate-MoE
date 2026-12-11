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
    by_id = {row[cfg["id_col"]]: row for row in rows}
    cache = {}

    def is_final(row):
        return row[cfg["state_col"]].strip().upper() == "FINAL"

    def effective(line_id):
        if line_id in cache:
            return cache[line_id]
        row = by_id[line_id]
        magnitude = _dec(row[cfg["amount_col"]]) / Decimal(100)
        kind = row[cfg["type_col"]].strip().upper()
        if not is_final(row):
            value = Decimal(0)
        elif kind == "BOOK":
            value = magnitude
        elif kind in {"REFUND", "CHARGEBACK"}:
            value = -magnitude
        elif kind == "REVERSAL":
            reference = (row.get(cfg["ref_col"]) or "").strip()
            if naive:
                value = -magnitude
            elif not reference or reference not in by_id or not is_final(by_id[reference]):
                value = Decimal(0)
            else:
                ref_value = effective(reference)
                value = magnitude if ref_value < 0 else -magnitude
        else:
            value = Decimal(0)
        cache[line_id] = value
        return value

    net = sum((effective(line_id) for line_id in by_id), Decimal(0))
    applied = sum(1 for line_id in by_id if effective(line_id) != 0)
    return {"net_usd": _money(net), "applied_lines": applied}


CONFIG = {'file': 'adjustments.csv', 'id_col': 'line_id', 'type_col': 'txn_type', 'amount_col': 'amount_minor', 'state_col': 'state', 'ref_col': 'reversed_line_id'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
