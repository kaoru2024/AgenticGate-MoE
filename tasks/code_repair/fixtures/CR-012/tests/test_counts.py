from tallylib.counts import Tally


def test_instances_are_independent():
    first = Tally("first")
    second = Tally("second")
    first.add("a")
    assert first.get("a") == 1
    assert second.get("a") == 0


def test_totals_are_per_instance():
    first = Tally("first")
    first.add("a", 2)
    second = Tally("second")
    second.add("b", 3)
    assert first.total() == 2
    assert second.total() == 3


def test_add_amounts():
    tally = Tally("t")
    tally.add("x", 5)
    tally.add("x", 2)
    assert tally.get("x") == 7
