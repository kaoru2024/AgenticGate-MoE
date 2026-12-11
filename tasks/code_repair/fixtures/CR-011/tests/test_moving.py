import pytest

from windowlib.moving import moving_average


def test_basic():
    assert moving_average([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5]


def test_full_window():
    assert moving_average([1, 2, 3, 4], 4) == [2.5]


def test_window_one():
    assert moving_average([2, 4, 6], 1) == [2, 4, 6]


def test_window_larger_than_values():
    assert moving_average([1, 2], 5) == []


def test_invalid_window():
    with pytest.raises(ValueError):
        moving_average([1], 0)
