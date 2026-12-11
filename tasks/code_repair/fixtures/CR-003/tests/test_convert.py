from convlib.convert import to_float, to_int


def test_parses_numeric_strings():
    assert to_int("12") == 12
    assert to_int(3.9) == 3


def test_none_and_bad_values_use_default():
    assert to_int(None) == 0
    assert to_int("nope") == 0
    assert to_int("nope", default=7) == 7


def test_float_default():
    assert to_float("nope") == 0.0
    assert to_float(None, default=1.5) == 1.5
