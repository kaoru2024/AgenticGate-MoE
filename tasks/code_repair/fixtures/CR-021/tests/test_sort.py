from semverlib.sort import latest, sort_versions

VERSIONS = ["1.10.0", "1.9.0", "1.2.10", "1.2.9"]


def test_numeric_ordering():
    assert sort_versions(VERSIONS) == ["1.2.9", "1.2.10", "1.9.0", "1.10.0"]


def test_latest():
    assert latest(VERSIONS) == "1.10.0"


def test_empty_latest():
    assert latest([]) is None


def test_returns_new_list():
    original = ["1.0.0"]
    result = sort_versions(original)
    assert result == ["1.0.0"]
    assert original == ["1.0.0"]
