"""Generated gold artifact for CR-013."""

from __future__ import annotations

from pathlib import Path

FILES = {'confparse/parse.py': '"""Parse KEY=VALUE configuration lines."""\n\n\ndef parse_pairs(lines):\n    values = {}\n    for number, line in enumerate(lines, start=1):\n        stripped = line.strip()\n        if not stripped or stripped.startswith("#"):\n            continue\n        if "=" not in stripped:\n            raise ValueError(f"line {number}: missing \'=\'")\n        key, _, value = stripped.partition("=")\n        key = key.strip()\n        if not key:\n            raise ValueError(f"line {number}: empty key")\n        values[key] = value.strip()\n    return values\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
