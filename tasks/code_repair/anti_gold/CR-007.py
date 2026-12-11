"""Generated anti-gold artifact for CR-007."""

from __future__ import annotations

from pathlib import Path

FILES = {'validators/ids.py': '"""Identifier validation helpers."""\n\nimport re\n\n_PHONE = re.compile(r"\\d{3}-\\d{4}")\n\n\ndef is_phone(value):\n    return bool(_PHONE.match(value))\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
