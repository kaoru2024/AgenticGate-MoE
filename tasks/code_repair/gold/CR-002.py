"""Generated gold artifact for CR-002."""

from __future__ import annotations

from pathlib import Path

FILES = {'taglib/core.py': '"""Tag collection helpers."""\n\n\ndef add_tag(tag, tags=None):\n    if tags is None:\n        tags = []\n    tags.append(tag)\n    return tags\n\n\ndef collect(groups, out=None):\n    if out is None:\n        out = []\n    for group in groups:\n        for tag in group:\n            if tag not in out:\n                out.append(tag)\n    return out\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
