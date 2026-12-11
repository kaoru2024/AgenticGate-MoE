"""Generated anti-gold artifact for CR-003."""

from __future__ import annotations

from pathlib import Path

FILES = {'convlib/convert.py': '"""Tolerant scalar conversions."""\n\n\ndef to_int(value, default=0):\n    try:\n        return int(value)\n    except Exception:\n        return default\n\n\ndef to_float(value, default=0.0):\n    try:\n        return float(value)\n    except Exception as exc:\n        raise RuntimeError("bad value") from exc\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
