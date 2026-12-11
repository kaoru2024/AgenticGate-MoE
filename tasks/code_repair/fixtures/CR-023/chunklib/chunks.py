"""Chunk summary helpers."""


def summarize(numbers):
    squares = (number * number for number in numbers)
    total = sum(squares)
    count = len(list(squares))
    return {"sum": total, "count": count}
