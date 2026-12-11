"""Generated gold artifact for CR-019."""

from __future__ import annotations

from pathlib import Path

FILES = {'budgetlib/retry.py': '"""Retry helper with a delay budget."""\n\n\ndef retry(operation, attempts=4, base_delay=1.0, max_total=4.0, sleep=lambda delay: None):\n    spent = 0.0\n    for attempt in range(attempts):\n        try:\n            return operation()\n        except ValueError:\n            if attempt == attempts - 1:\n                raise\n            delay = base_delay * (2 ** attempt)\n            if spent + delay > max_total:\n                raise\n            sleep(delay)\n            spent += delay\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
