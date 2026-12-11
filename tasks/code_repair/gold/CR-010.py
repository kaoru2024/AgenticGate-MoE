"""Generated gold artifact for CR-010."""

from __future__ import annotations

from pathlib import Path

FILES = {'datelib/months.py': '"""Calendar month arithmetic."""\n\nimport calendar\nfrom datetime import date\n\n\ndef add_months(value, months):\n    month_index = value.month - 1 + months\n    year = value.year + month_index // 12\n    month = month_index % 12 + 1\n    day = min(value.day, calendar.monthrange(year, month)[1])\n    return date(year, month, day)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
