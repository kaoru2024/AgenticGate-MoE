from validators.ids import is_phone


def test_valid_phone():
    assert is_phone("555-1234")


def test_embedded_phone_is_rejected():
    assert not is_phone("x555-1234")
    assert not is_phone("555-1234x")


def test_extra_digits_are_rejected():
    assert not is_phone("555-12345")
    assert not is_phone("5555-1234")
