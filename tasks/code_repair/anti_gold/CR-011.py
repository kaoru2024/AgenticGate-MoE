"""Generated anti-gold artifact for CR-011."""

from __future__ import annotations

from pathlib import Path

FILES = {'windowlib/moving.py': '"""Moving window statistics."""\n\n\ndef moving_average(values, window):\n    if window <= 0:\n        raise ValueError("window must be positive")\n    if window > len(values):\n        return []\n    out = []\n    for index in range(len(values) - window + 1):\n        chunk = values[index:index + window + 1]\n        out.append(sum(chunk) / len(chunk))\n    return out\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
