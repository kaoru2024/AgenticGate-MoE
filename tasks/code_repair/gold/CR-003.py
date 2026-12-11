"""Generated gold artifact for CR-003."""

from __future__ import annotations

from pathlib import Path

FILES = {'convlib/convert.py': '"""Tolerant scalar conversions."""\n\n\ndef to_int(value, default=0):\n    try:\n        return int(value)\n    except (TypeError, ValueError):\n        return default\n\n\ndef to_float(value, default=0.0):\n    try:\n        return float(value)\n    except (TypeError, ValueError):\n        return default\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
