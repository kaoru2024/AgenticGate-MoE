import pytest

from budgetlib.retry import retry


def test_stops_before_exceeding_budget():
    sleeps = []
    calls = {"n": 0}

    def always_fails():
        calls["n"] += 1
        raise ValueError("boom")

    with pytest.raises(ValueError):
        retry(always_fails, attempts=5, base_delay=1.0, max_total=4.0, sleep=sleeps.append)
    assert sleeps == [1.0, 2.0]
    assert calls["n"] == 3


def test_success_within_budget():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise ValueError("again")
        return "ok"

    sleeps = []
    assert retry(flaky, attempts=4, max_total=4.0, sleep=sleeps.append) == "ok"
    assert sleeps == [1.0]
