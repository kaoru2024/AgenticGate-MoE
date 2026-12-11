"""Generated anti-gold artifact for CR-024."""

from __future__ import annotations

from pathlib import Path

FILES = {'matrixlib/ops.py': '"""Small matrix helpers for list-of-lists matrices."""\n\n\ndef flatten(matrix):\n    return [value for row in matrix for value in row]\n\n\ndef transpose(matrix):\n    transposed = [list(row) for row in zip(*matrix)]\n    transposed.reverse()\n    return transposed\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
