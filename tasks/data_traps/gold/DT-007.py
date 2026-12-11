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
    return Decimal(0) if not text else Decimal(text)


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    if naive:
        good = [row for row in rows if row["status"].strip().upper() != "REJECTED"]
        total = sum((_dec(row["requested_cents"]) for row in good), Decimal(0))
    else:
        good = [row for row in rows if row["status"].strip().upper() == "APPROVED"]
        total = sum((_dec(row["approved_cents"]) for row in good), Decimal(0))
    return {"approved_refunds_usd": _money(total / Decimal(100)), "approved_count": len(good)}


CONFIG = {'file': 'refund_requests.csv'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
