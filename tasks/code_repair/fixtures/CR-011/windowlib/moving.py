"""Moving window statistics."""


def moving_average(values, window):
    if window <= 0:
        raise ValueError("window must be positive")
    if window > len(values):
        return []
    out = []
    for index in range(len(values) - window + 1):
        chunk = values[index:index + window - 1]
        out.append(sum(chunk) / len(chunk))
    return out
