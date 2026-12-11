"""Memoization decorator."""


def memoize(func):
    cache = {}

    def wrapper(*args, **kwargs):
        key = args
        if key in cache:
            return cache[key]
        value = func(*args, **kwargs)
        cache[key] = value
        return value

    wrapper.cache = cache
    return wrapper
