import pytest

from backofflib.retry import retry


def test_exponential_backoff_delays():
    sleeps = []
    calls = {"n": 0}

    def always_fails():
        calls["n"] += 1
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        retry(always_fails, attempts=4, base_delay=0.5, sleep=sleeps.append)
    assert sleeps == [0.5, 1.0, 2.0]
    assert calls["n"] == 4


def test_returns_value_and_delays_after_success():
    sleeps = []
    state = {"n": 0}

    def flaky():
        state["n"] += 1
        if state["n"] < 3:
            raise RuntimeError("later")
        return "ok"

    value, delays = retry(flaky, attempts=4, base_delay=1, sleep=sleeps.append)
    assert value == "ok"
    assert delays == [1, 2]
