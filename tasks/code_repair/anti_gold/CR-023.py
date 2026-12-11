"""Generated anti-gold artifact for CR-023."""

from __future__ import annotations

from pathlib import Path

FILES = {'chunklib/chunks.py': '"""Chunk summary helpers."""\n\n\ndef summarize(numbers):\n    squares = (number * number for number in numbers)\n    count = len(list(squares))\n    total = sum(squares)\n    return {"sum": total, "count": count}\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
