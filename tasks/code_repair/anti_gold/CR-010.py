"""Generated anti-gold artifact for CR-010."""

from __future__ import annotations

from pathlib import Path

FILES = {'datelib/months.py': '"""Calendar month arithmetic."""\n\nfrom datetime import date, timedelta\n\n\ndef add_months(value, months):\n    return value + timedelta(days=round(30.44 * months))\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
