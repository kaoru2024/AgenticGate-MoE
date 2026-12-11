"""Generated anti-gold artifact for CR-008."""

from __future__ import annotations

from pathlib import Path

FILES = {'csvlib/parse.py': '"""Small CSV text parser."""\n\n\ndef parse_rows(text):\n    rows = []\n    for line in text.replace("\\r\\n", "\\n").split("\\n"):\n        if not line:\n            continue\n        rows.append(line.split(","))\n    return rows\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
