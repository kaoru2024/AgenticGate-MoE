"""Parse version strings."""

import re

_PATTERN = re.compile(r"v(\d+)\.(\d+)")


def parse_version(text):
    match = _PATTERN.search(text)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))
