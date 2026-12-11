"""Generated gold artifact for CR-016."""

from __future__ import annotations

from pathlib import Path

FILES = {'memolib/memo.py': '"""Memoization decorator."""\n\n\ndef memoize(func):\n    cache = {}\n\n    def wrapper(*args, **kwargs):\n        key = (args, tuple(sorted(kwargs.items())))\n        if key in cache:\n            return cache[key]\n        value = func(*args, **kwargs)\n        cache[key] = value\n        return value\n\n    wrapper.cache = cache\n    return wrapper\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
