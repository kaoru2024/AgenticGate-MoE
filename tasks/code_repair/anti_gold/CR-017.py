"""Generated anti-gold artifact for CR-017."""

from __future__ import annotations

from pathlib import Path

FILES = {'versionlib/parse.py': '"""Parse version strings."""\n\nimport re\n\n_PATTERN = re.compile(r"v(\\d+)\\.(\\d+)")\n\n\ndef parse_version(text):\n    match = _PATTERN.match(text)\n    if not match:\n        return None\n    return int(match.group(1)), int(match.group(2))\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
