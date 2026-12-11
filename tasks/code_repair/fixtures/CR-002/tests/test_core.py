from taglib.core import add_tag, collect


def test_add_tag_returns_new_list():
    assert add_tag("a") == ["a"]
    assert add_tag("b") == ["b"]


def test_add_tag_appends_in_place():
    given = ["x"]
    assert add_tag("y", given) == ["x", "y"]
    assert given == ["x", "y"]


def test_collect_isolated_between_calls():
    assert collect([["a", "b"]]) == ["a", "b"]
    assert collect([["c"]]) == ["c"]


def test_collect_deduplicates_across_groups():
    assert collect([["a"], ["a", "b"]]) == ["a", "b"]
