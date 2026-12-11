"""Generated gold artifact for CR-001."""

from __future__ import annotations

from pathlib import Path

FILES = {'paging/pages.py': '"""Page slicing helpers."""\n\n\ndef paginate(items, page, page_size):\n    """Return page number \'page\' (1-based) of items."""\n    start = (page - 1) * page_size\n    end = start + page_size\n    return items[start:end]\n\n\ndef total_pages(item_count, page_size):\n    """Number of pages needed to hold item_count items."""\n    if item_count <= 0:\n        return 0\n    return (item_count + page_size - 1) // page_size\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
