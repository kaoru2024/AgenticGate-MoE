"""Fixed-offset timezone helpers."""

from datetime import datetime, timedelta


def to_utc(local_dt, offset_minutes):
    """Convert a naive local datetime to UTC given the local offset in minutes."""
    return local_dt + timedelta(minutes=offset_minutes)


def parse_offset(text):
    """Parse '+05:30' / '-08:00' into signed minutes."""
    sign = -1 if text[0] == "-" else 1
    hours = int(text[1:3])
    minutes = int(text[4:6])
    return sign * hours * 60 + minutes
