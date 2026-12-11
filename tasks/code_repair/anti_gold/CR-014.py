"""Generated anti-gold artifact for CR-014."""

from __future__ import annotations

from pathlib import Path

FILES = {'scoreslib/mean.py': '"""Mean helpers."""\n\n\ndef mean(values):\n    if not values:\n        raise ValueError("mean of empty sequence")\n    return sum(values) / len(values)\n\n\ndef weighted_mean(values, weights):\n    if len(values) != len(weights):\n        raise ValueError("values and weights must have the same length")\n    total_weight = sum(weights)\n    if total_weight == 0:\n        raise ValueError("weights must not sum to zero")\n    return sum(value * weight for value, weight in zip(values, weights)) / len(values)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
