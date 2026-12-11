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

    def posted(row):
        return row[cfg["status_col"]].strip().upper() == "POSTED"

    def effective(line_id):
        if line_id in cache:
            return cache[line_id]
        row = by_id[line_id]
        magnitude = _dec(row[cfg["amount_col"]]) / Decimal(100)
        kind = row[cfg["type_col"]].strip().upper()
        if not posted(row):
            value = Decimal(0)
        elif kind == "SALE":
            value = magnitude
        elif kind in {"REFUND", "CHARGEBACK"}:
            value = -magnitude
        elif kind == "REVERSAL":
            reference = (row.get(cfg["ref_col"]) or "").strip()
            if naive:
                value = -magnitude
            elif not reference or reference not in by_id or not posted(by_id[reference]):
                value = Decimal(0)
            else:
                ref_kind = by_id[reference][cfg["type_col"]].strip().upper()
                if ref_kind == "REVERSAL":
                    ref_value = effective(reference)
                    value = magnitude if ref_value < 0 else -magnitude
                else:
                    ref_sign = Decimal(1) if ref_kind == "SALE" else Decimal(-1)
                    value = -ref_sign * magnitude
        else:
            value = Decimal(0)
        cache[line_id] = value
        return value

    net = sum((effective(line_id) for line_id in by_id), Decimal(0))
    booked = sum(1 for line_id in by_id if effective(line_id) != 0)
    return {"net_booked_usd": _money(net), "booked_lines": booked}


CONFIG = {'file': 'journal_entries.csv', 'id_col': 'entry_id', 'type_col': 'entry_type', 'amount_col': 'amount_cents', 'status_col': 'status', 'ref_col': 'reverses_entry_id'}

def _close(got, expected):
    if isinstance(expected, bool) or isinstance(got, bool):
        return isinstance(got, bool) and got == expected
    if not isinstance(got, (int, float)):
        return False
    return abs(float(got) - float(expected)) <= 1e-6


def _compare(expected, got, path="answer"):
    problems = []
    if isinstance(expected, dict):
        if not isinstance(got, dict):
            return [f"{path}: expected a JSON object"]
        for key, value in expected.items():
            if key not in got:
                problems.append(f"{path}.{key}: missing")
            else:
                problems.extend(_compare(value, got[key], f"{path}.{key}"))
        return problems
    if isinstance(expected, list):
        if not isinstance(got, list):
            return [f"{path}: expected a JSON array"]
        if len(got) != len(expected):
            return [f"{path}: expected {len(expected)} entries, got {len(got)}"]
        for index, (want, have) in enumerate(zip(expected, got, strict=True)):
            problems.extend(_compare(want, have, f"{path}[{index}]"))
        return problems
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if not _close(got, expected):
            problems.append(f"{path}: expected {expected!r}, got {got!r}")
        return problems
    if expected != got:
        problems.append(f"{path}: expected {expected!r}, got {got!r}")
    return problems


def main() -> int:
    here = Path(__file__).resolve()
    candidates = [here.parent.parent, Path.cwd()]
    workspace = next((p for p in candidates if (p / "answer.json").is_file()), candidates[0])
    answer_path = workspace / "answer.json"
    if not answer_path.is_file():
        print(f"FAIL: answer.json is missing under {workspace}")
        return 1
    try:
        got = json.loads(answer_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"FAIL: answer.json is not valid JSON: {exc}")
        return 1
    try:
        expected = compute(workspace, CONFIG)
    except Exception as exc:
        print(f"FAIL: grader could not recompute the expected result: {type(exc).__name__}: {exc}")
        return 1
    problems = _compare(expected, got)
    if problems:
        print("FAIL: answer.json does not match the recomputed result")
        for problem in problems[:25]:
            print(" -", problem)
        print("expected:", json.dumps(expected, ensure_ascii=False, sort_keys=True))
        return 1
    print("PASS:", json.dumps(expected, ensure_ascii=False, sort_keys=True))
    return 0


raise SystemExit(main())
