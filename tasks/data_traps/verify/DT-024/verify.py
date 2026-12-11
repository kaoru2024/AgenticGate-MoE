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


def compute(ws, cfg, naive=False):
    charges = _load(ws, "charges.csv")
    refunds = _load(ws, "refunds.csv")
    grouped = {}
    for charge in charges:
        grouped.setdefault(charge["order_id"].strip(), []).append(charge)
    for order_id in grouped:
        grouped[order_id].sort(key=lambda row: (row["charged_at"], row["charge_id"]))
    refund_by_order = {}
    for refund in refunds:
        if refund["refund_status"].strip().upper() != "SUCCESS":
            continue
        refund_by_order.setdefault(refund["order_id"].strip(), []).append(refund)
    for order_id in refund_by_order:
        refund_by_order[order_id].sort(key=lambda row: (row["refunded_at"], row["refund_id"]))

    if naive:
        total_charges = sum((int(row["charge_amount_cents"]) for row in charges), 0)
        total_refunds = sum(
            (int(row["refund_cents"]) for rows in refund_by_order.values() for row in rows), 0
        )
        fully = 0
        for order_id, order_charges in grouped.items():
            refunded = sum(int(row["refund_cents"]) for row in refund_by_order.get(order_id, []))
            charged = sum(int(row["charge_amount_cents"]) for row in order_charges)
            if refunded >= charged:
                fully += len(order_charges)
        return {
            "outstanding_usd": _money(Decimal(total_charges - total_refunds) / Decimal(100)),
            "charges_fully_refunded": fully,
        }

    outstanding = 0
    fully = 0
    for order_id, order_charges in grouped.items():
        remaining = [int(row["charge_amount_cents"]) for row in order_charges]
        for refund in refund_by_order.get(order_id, []):
            amount = int(refund["refund_cents"])
            for index in range(len(remaining)):
                if amount <= 0:
                    break
                take = min(amount, remaining[index])
                remaining[index] -= take
                amount -= take
        outstanding += sum(remaining)
        fully += sum(1 for value in remaining if value == 0)
    return {
        "outstanding_usd": _money(Decimal(outstanding) / Decimal(100)),
        "charges_fully_refunded": fully,
    }


CONFIG = {'charges': 'charges.csv', 'refunds': 'refunds.csv'}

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
