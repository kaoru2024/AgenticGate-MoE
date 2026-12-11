from matrixlib.ops import flatten, transpose


def test_flatten_row_major():
    assert flatten([[1, 2], [3, 4]]) == [1, 2, 3, 4]


def test_flatten_non_square():
    assert flatten([[1, 2, 3], [4, 5, 6]]) == [1, 2, 3, 4, 5, 6]


def test_transpose():
    assert transpose([[1, 2, 3], [4, 5, 6]]) == [[1, 4], [2, 5], [3, 6]]


def test_transpose_square():
    assert transpose([[1, 2], [3, 4]]) == [[1, 3], [2, 4]]
