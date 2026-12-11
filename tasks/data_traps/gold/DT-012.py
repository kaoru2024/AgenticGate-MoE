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


def compute(ws, cfg, naive=False):
    rows = _load(ws, cfg["file"])
    start = _parse(cfg["window_start"])
    end = _parse(cfg["window_end"])
    naive_start = _parse(cfg["naive_start"])
    naive_end = _parse(cfg["naive_end"])
    units = 0
    count = 0
    for row in rows:
        moment = _parse(row[cfg["time_col"]])
        if naive:
            keep = naive_start <= moment <= naive_end
        else:
            keep = start <= moment < end
        if keep:
            units += int(row[cfg["value_col"]])
            count += 1
    return {cfg["units_key"]: units, cfg["count_key"]: count}


CONFIG = {'file': 'warehouse_scans.csv', 'time_col': 'scanned_at', 'value_col': 'qty', 'window_start': '2026-04-10T22:00:00+08:00', 'window_end': '2026-04-11T06:00:00+08:00', 'naive_start': '2026-04-10T22:00:00+00:00', 'naive_end': '2026-04-11T06:00:00+00:00', 'units_key': 'night_units', 'count_key': 'scan_count'}

def apply(workspace: Path) -> None:
    folder = Path(workspace)
    answer = compute(folder, CONFIG, naive=False)
    (folder / "answer.json").write_text(
        json.dumps(answer, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
