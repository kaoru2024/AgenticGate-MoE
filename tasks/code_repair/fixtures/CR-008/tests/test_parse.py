from csvlib.parse import parse_rows


def test_crlf_lines_are_clean():
    assert parse_rows("a,b\r\nc,d\r\n") == [["a", "b"], ["c", "d"]]


def test_quoted_commas_are_one_field():
    assert parse_rows('a,"b,c"\r\n') == [["a", "b,c"]]


def test_quoted_newline_is_one_field():
    assert parse_rows('name,note\r\nx,"hello\nworld"\r\n') == [["name", "note"], ["x", "hello\nworld"]]


def test_blank_trailing_line_ignored():
    assert parse_rows("a,b\n") == [["a", "b"]]
