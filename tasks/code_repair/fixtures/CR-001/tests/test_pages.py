from paging import paginate, total_pages

ITEMS = list(range(10))


def test_first_page():
    assert paginate(ITEMS, 1, 3) == [0, 1, 2]


def test_second_page():
    assert paginate(ITEMS, 2, 3) == [3, 4, 5]


def test_last_partial_page():
    assert paginate(ITEMS, 4, 3) == [9]


def test_page_beyond_end_is_empty():
    assert paginate(ITEMS, 5, 3) == []


def test_total_pages_rounds_up():
    assert total_pages(10, 3) == 4
    assert total_pages(9, 3) == 3
    assert total_pages(0, 3) == 0


def test_page_size_one():
    assert paginate(["a", "b"], 2, 1) == ["b"]
