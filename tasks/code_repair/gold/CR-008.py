"""Generated gold artifact for CR-008."""

from __future__ import annotations

from pathlib import Path

FILES = {'csvlib/parse.py': '"""Small CSV text parser."""\n\nimport csv\nimport io\n\n\ndef parse_rows(text):\n    if not text:\n        return []\n    return [row for row in csv.reader(io.StringIO(text)) if row]\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
