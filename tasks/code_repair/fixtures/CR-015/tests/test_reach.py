from pathfind.reach import has_path

GRAPH = {
    "a": ["b"],
    "b": ["c"],
    "c": ["a"],
    "d": [],
}


def test_direct_path():
    assert has_path(GRAPH, "a", "c")


def test_no_path():
    assert not has_path(GRAPH, "d", "a")


def test_cycle_terminates():
    assert not has_path(GRAPH, "c", "d")


def test_start_is_goal():
    assert has_path(GRAPH, "a", "a")
