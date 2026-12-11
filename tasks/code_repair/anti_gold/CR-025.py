"""Generated anti-gold artifact for CR-025."""

from __future__ import annotations

from pathlib import Path

FILES = {'tzlib/convert.py': '"""Fixed-offset timezone helpers."""\n\nfrom datetime import datetime, timedelta\n\n\ndef to_utc(local_dt, offset_minutes):\n    """Convert a naive local datetime to UTC given the local offset in minutes."""\n    return local_dt - timedelta(minutes=offset_minutes)\n\n\ndef parse_offset(text):\n    """Parse \'+05:30\' / \'-08:00\' into signed minutes."""\n    sign = -1 if text[0] == "-" else 1\n    hours = int(text[1:3])\n    minutes = int(text[4:6])\n    return sign * hours * 60 + minutes\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
