from versionlib.parse import parse_version


def test_valid_version():
    assert parse_version("v1.2") == (1, 2)


def test_leading_text_rejected():
    assert parse_version("av1.2") is None
    assert parse_version("release v1.2") is None


def test_trailing_text_rejected():
    assert parse_version("v1.2beta") is None


def test_extra_component_rejected():
    assert parse_version("v1.2.3") is None
