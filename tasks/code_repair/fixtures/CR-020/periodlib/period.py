"""Calendar month helpers."""

from datetime import date


def month_bounds(year_month):
    year, month = (int(part) for part in year_month.split("-"))
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return start, end


def in_period(day, year_month):
    start, end = month_bounds(year_month)
    return start <= day <= end
