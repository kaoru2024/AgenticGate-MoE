"""Tolerant scalar conversions."""


def to_int(value, default=0):
    try:
        return int(value)
    except ValueError:
        return default


def to_float(value, default=0.0):
    try:
        return float(value)
    except Exception as exc:
        raise RuntimeError("bad value") from exc
