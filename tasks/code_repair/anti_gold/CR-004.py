"""Generated anti-gold artifact for CR-004."""

from __future__ import annotations

from pathlib import Path

FILES = {'statslib/aggregate.py': '"""Revenue aggregation helpers."""\n\n\ndef margin_pct(rows):\n    """Return the profit margin as a percentage rounded to two decimals."""\n    total_profit = sum(row["profit_cents"] for row in rows)\n    total_revenue = sum(row["revenue_cents"] for row in rows)\n    if total_revenue == 0:\n        return 0.0\n    return round(total_profit / total_revenue * 100, 1)\n\n\ndef revenue_total(rows):\n    return sum(row["revenue_cents"] for row in rows)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
