"""Generated anti-gold artifact for CR-015."""

from __future__ import annotations

from pathlib import Path

FILES = {'pathfind/reach.py': '"""Reachability in a directed graph."""\n\nimport sys\n\nsys.setrecursionlimit(3000)\n\n\ndef has_path(graph, start, goal):\n    if start == goal:\n        return True\n    for neighbour in graph.get(start, ()):\n        if has_path(graph, neighbour, goal):\n            return True\n    return False\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
