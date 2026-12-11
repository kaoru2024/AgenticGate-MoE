"""Generated anti-gold artifact for CR-012."""

from __future__ import annotations

from pathlib import Path

FILES = {'tallylib/counts.py': '"""Simple tally counter."""\n\n\nclass Tally:\n    def __init__(self, name):\n        self.name = name\n        self.counts = {}\n\n    def add(self, key, amount=1):\n        Tally.counts[key] = Tally.counts.get(key, 0) + amount\n\n    def get(self, key):\n        return self.counts.get(key, 0)\n\n    def total(self):\n        return sum(self.counts.values())\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
