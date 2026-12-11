from datetime import date

from datelib.months import add_months


def test_simple_month_step():
    assert add_months(date(2026, 1, 15), 1) == date(2026, 2, 15)


def test_end_of_month_clamps():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)


def test_backwards():
    assert add_months(date(2026, 3, 31), -1) == date(2026, 2, 28)


def test_multi_month():
    assert add_months(date(2025, 11, 30), 3) == date(2026, 2, 28)
