"""Generated gold artifact for CR-022."""

from __future__ import annotations

from pathlib import Path

FILES = {'wordlib/count.py': '"""Word counting helpers."""\n\n\ndef count_words(text):\n    counts = {}\n    for word in text.split():\n        counts[word] = counts.get(word, 0) + 1\n    return counts\n\n\ndef top_word(counts):\n    if not counts:\n        return None\n    return max(counts, key=counts.get)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
