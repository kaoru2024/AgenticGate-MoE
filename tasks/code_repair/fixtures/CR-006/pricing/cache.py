"""Catalog price lookup with a small cache."""

CATALOG = {"sku-1": 100, "sku-2": 250}

_cache = {}


def price_of(sku):
    if sku not in _cache:
        _cache[sku] = CATALOG[sku]
    return _cache[sku]


def update_price(sku, cents):
    CATALOG[sku] = cents


def bulk_update(prices):
    for sku, cents in prices.items():
        CATALOG[sku] = cents
