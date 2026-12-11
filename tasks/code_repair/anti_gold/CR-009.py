"""Generated anti-gold artifact for CR-009."""

from __future__ import annotations

from pathlib import Path

FILES = {'backofflib/retry.py': '"""Retry helper with injectable sleep."""\n\nimport time\n\n\ndef retry(operation, attempts=4, base_delay=0.5, sleep=time.sleep):\n    delays = []\n    for attempt in range(attempts):\n        try:\n            return operation(), delays\n        except RuntimeError:\n            if attempt == attempts - 1:\n                raise\n            delay = base_delay * (2 ** (attempt + 1))\n            delays.append(delay)\n            sleep(delay)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
