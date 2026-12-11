from chunklib.chunks import summarize


def test_summarize():
    assert summarize([1, 2, 3]) == {"sum": 14, "count": 3}


def test_empty():
    assert summarize([]) == {"sum": 0, "count": 0}


def test_does_not_change_input():
    values = [2, 3]
    assert summarize(values) == {"sum": 13, "count": 2}
    assert values == [2, 3]
