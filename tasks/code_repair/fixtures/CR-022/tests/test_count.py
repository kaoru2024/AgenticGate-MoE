from wordlib.count import count_words, top_word


def test_counts_repeated_words():
    assert count_words("a b a") == {"a": 2, "b": 1}


def test_punctuation_is_part_of_token():
    assert count_words("hi hi! hi") == {"hi": 2, "hi!": 1}


def test_top_word_by_frequency():
    assert top_word({"a": 2, "b": 5}) == "b"


def test_top_word_empty():
    assert top_word({}) is None
