"""Small matrix helpers for list-of-lists matrices."""


def flatten(matrix):
    rows = len(matrix)
    cols = len(matrix[0])
    flat = []
    for row in range(rows):
        for col in range(cols):
            flat.append(matrix[col][row])
    return flat


def transpose(matrix):
    transposed = [list(row) for row in zip(*matrix)]
    transposed.reverse()
    return transposed
