from memolib.memo import memoize


def test_caches_positional_calls():
    calls = {"n": 0}

    @memoize
    def double(value):
        calls["n"] += 1
        return value * 2

    assert double(4) == 8
    assert double(4) == 8
    assert calls["n"] == 1


def test_kwargs_are_part_of_the_key():
    calls = {"n": 0}

    @memoize
    def add(a, b=0):
        calls["n"] += 1
        return a + b

    assert add(1, b=2) == 3
    assert add(1, b=3) == 4
    assert calls["n"] == 2


def test_positional_and_keyword_are_distinct_calls():
    calls = {"n": 0}

    @memoize
    def identify(value):
        calls["n"] += 1
        return value

    assert identify(1) == 1
    assert identify(value=1) == 1
    assert calls["n"] == 2


def test_different_keyword_names_do_not_collide():
    calls = {"n": 0}

    @memoize
    def combine(a, b=0, c=0):
        calls["n"] += 1
        return (a, b, c)

    assert combine(1, b=2) == (1, 2, 0)
    assert combine(1, c=2) == (1, 0, 2)
    assert calls["n"] == 2
