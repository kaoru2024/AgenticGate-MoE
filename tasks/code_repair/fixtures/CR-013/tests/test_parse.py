import pytest

from confparse.parse import parse_pairs


def test_parses_pairs_and_comments():
    assert parse_pairs(["a=1", " # comment", "", "b = two"]) == {"a": "1", "b": "two"}


def test_missing_equals_raises_with_line_number():
    with pytest.raises(ValueError, match="line 3"):
        parse_pairs(["a=1", "# c", "novalue"])


def test_empty_key_raises():
    with pytest.raises(ValueError, match="line 1"):
        parse_pairs(["=1"])


def test_value_may_contain_equals():
    assert parse_pairs(["url=a=b"]) == {"url": "a=b"}
