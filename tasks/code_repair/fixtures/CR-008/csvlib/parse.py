"""Small CSV text parser."""


def parse_rows(text):
    rows = []
    for line in text.split("\n"):
        if not line:
            continue
        rows.append(line.split(","))
    return rows
