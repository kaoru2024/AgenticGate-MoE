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


def _money(value):
    return float(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _allocate(lines, discount, naive):
    total = sum((cents for _line_no, cents in lines), 0)
    allocations = []
    allocated = 0
    for line_no, cents in lines:
        exact = Decimal(discount) * Decimal(cents) / Decimal(total)
        if naive:
            value = int(exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            allocations.append([line_no, value])
        else:
            value = int(exact.to_integral_value(rounding=ROUND_FLOOR))
            allocations.append([line_no, value, exact - value])
            allocated += value
    if naive:
        return allocations
    remaining = discount - allocated
    allocations.sort(key=lambda item: (-item[2], item[0]))
    for index in range(remaining):
        allocations[index % len(allocations)][1] += 1
    allocations.sort(key=lambda item: item[0])
    return [[line_no, value] for line_no, value, _remainder in allocations]


def compute(ws, cfg, naive=False):
    lines = _load(ws, "invoice_lines.csv")
    discounts = _load(ws, "invoice_discounts.csv")
    target = cfg["target_invoice"]
    target_lines = [
        (int(row["line_no"]), int(row["line_amount_cents"]))
        for row in lines
        if row["invoice_id"].strip() == target
    ]
    target_lines.sort(key=lambda item: item[0])
    discount = next(
        int(row["discount_cents"]) for row in discounts if row["invoice_id"].strip() == target
    )
    allocation = _allocate(target_lines, discount, naive)
    total_cents = sum(cents for _line_no, cents in allocation)
    result = {
        "allocated_total_usd": _money(Decimal(total_cents) / Decimal(100)),
        "allocations": [
            {"line_no": line_no, "amount_usd": float(Decimal(cents) / Decimal(100))}
            for line_no, cents in allocation
        ],
    }
    return result


CONFIG = {'target_invoice': 'INV-0147'}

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
