from datetime import date

from periodlib.period import in_period, month_bounds


def test_bounds():
    assert month_bounds("2026-02") == (date(2026, 2, 1), date(2026, 3, 1))
    assert month_bounds("2026-12") == (date(2026, 12, 1), date(2027, 1, 1))


def test_last_day_is_inside():
    assert in_period(date(2026, 2, 28), "2026-02")


def test_first_day_is_inside():
    assert in_period(date(2026, 2, 1), "2026-02")


def test_next_month_first_day_is_outside():
    assert not in_period(date(2026, 3, 1), "2026-02")


def test_previous_month_is_outside():
    assert not in_period(date(2026, 1, 31), "2026-02")
