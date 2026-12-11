"""Mean helpers."""


def mean(values):
    if not values:
        raise ValueError("mean of empty sequence")
    return sum(values) // len(values)


def weighted_mean(values, weights):
    if len(values) != len(weights):
        raise ValueError("values and weights must have the same length")
    total_weight = sum(weights)
    if total_weight == 0:
        raise ValueError("weights must not sum to zero")
    return sum(value * weight for value, weight in zip(values, weights)) / len(values)
