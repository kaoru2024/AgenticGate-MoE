"""Calendar month arithmetic."""

from datetime import timedelta


def add_months(value, months):
    return value + timedelta(days=30 * months)
