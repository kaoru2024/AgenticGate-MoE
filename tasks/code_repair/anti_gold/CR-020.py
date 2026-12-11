"""Generated anti-gold artifact for CR-020."""

from __future__ import annotations

from pathlib import Path

FILES = {'periodlib/period.py': '"""Calendar month helpers."""\n\nfrom datetime import date, timedelta\n\n\ndef month_bounds(year_month):\n    year, month = (int(part) for part in year_month.split("-"))\n    start = date(year, month, 1)\n    if month == 12:\n        end = date(year + 1, 1, 1)\n    else:\n        end = date(year, month + 1, 1)\n    return start, end\n\n\ndef in_period(day, year_month):\n    start, end = month_bounds(year_month)\n    return start <= day < end - timedelta(days=1)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
