"""Identifier validation helpers."""

import re

_PHONE = re.compile(r"\d{3}-\d{4}")


def is_phone(value):
    return bool(_PHONE.search(value))
