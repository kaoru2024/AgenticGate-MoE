"""Generated gold artifact for CR-015."""

from __future__ import annotations

from pathlib import Path

FILES = {'pathfind/reach.py': '"""Reachability in a directed graph."""\n\n\ndef has_path(graph, start, goal):\n    visited = set()\n    stack = [start]\n    while stack:\n        node = stack.pop()\n        if node == goal:\n            return True\n        if node in visited:\n            continue\n        visited.add(node)\n        stack.extend(graph.get(node, ()))\n    return False\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
