"""Generated anti-gold artifact for CR-005."""

from __future__ import annotations

from pathlib import Path

FILES = {'treelib/count.py': '"""Tree helpers using dict nodes: {"name": str, "children": list[node]}."""\n\n\ndef count_leaves(node):\n    if node is None:\n        return 0\n    if not node["children"]:\n        return 0\n    return sum(count_leaves(child) for child in node["children"])\n\n\ndef depth(node):\n    if node is None:\n        return 0\n    if not node["children"]:\n        return 1\n    return 1 + max(depth(child) for child in node["children"])\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
