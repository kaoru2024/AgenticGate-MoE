from datetime import datetime

from tzlib.convert import parse_offset, to_utc


def test_positive_offset():
    assert to_utc(datetime(2026, 5, 1, 12, 0), 120) == datetime(2026, 5, 1, 10, 0)


def test_negative_offset():
    assert to_utc(datetime(2026, 5, 1, 12, 0), -300) == datetime(2026, 5, 1, 17, 0)


def test_parse_positive():
    assert parse_offset("+02:00") == 120


def test_parse_negative_with_minutes():
    assert parse_offset("-05:30") == -330


def test_parse_half_hour_positive():
    assert parse_offset("+09:30") == 570
