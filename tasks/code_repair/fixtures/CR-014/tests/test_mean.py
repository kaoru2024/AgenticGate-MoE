import pytest

from scoreslib.mean import mean, weighted_mean


def test_mean_returns_float():
    assert mean([1, 2, 3, 4]) == 2.5


def test_weighted_mean_uses_total_weight():
    assert weighted_mean([10, 20], [1, 3]) == 17.5


def test_weighted_mean_validation():
    with pytest.raises(ValueError):
        weighted_mean([1], [])


def test_empty_mean_raises():
    with pytest.raises(ValueError):
        mean([])
