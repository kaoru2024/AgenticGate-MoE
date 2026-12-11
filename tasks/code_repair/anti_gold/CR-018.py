"""Generated anti-gold artifact for CR-018."""

from __future__ import annotations

from pathlib import Path

FILES = {'textlib/codec.py': '"""UTF-8 text file helpers."""\n\n\ndef load_text(path):\n    return path.read_bytes().decode("utf-8")\n\n\ndef save_text(path, text):\n    path.write_bytes(text.encode("ascii", errors="ignore"))\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
