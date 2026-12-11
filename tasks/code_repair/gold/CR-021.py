"""Generated gold artifact for CR-021."""

from __future__ import annotations

from pathlib import Path

FILES = {'semverlib/sort.py': '"""Sort dotted version strings."""\n\n\ndef _key(version):\n    return tuple(int(part) for part in version.split("."))\n\n\ndef sort_versions(versions):\n    return sorted(versions, key=_key)\n\n\ndef latest(versions):\n    if not versions:\n        return None\n    return max(versions, key=_key)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
