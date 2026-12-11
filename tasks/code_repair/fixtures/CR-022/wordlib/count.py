"""Word counting helpers."""


def count_words(text):
    counts = {}
    for word in text.split():
        try:
            counts[word] += 1
        except KeyError:
            continue
    return counts


def top_word(counts):
    if not counts:
        return None
    return sorted(counts)[0]
