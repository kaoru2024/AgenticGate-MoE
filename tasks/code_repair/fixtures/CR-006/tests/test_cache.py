from pricing import cache


def setup_function():
    cache.CATALOG.clear()
    cache.CATALOG.update({"sku-1": 100, "sku-2": 250})
    cache._cache.clear()


def test_price_lookup():
    assert cache.price_of("sku-1") == 100


def test_single_update_invalidates():
    assert cache.price_of("sku-1") == 100
    cache.update_price("sku-1", 175)
    assert cache.price_of("sku-1") == 175


def test_bulk_update_invalidates():
    assert cache.price_of("sku-2") == 250
    cache.bulk_update({"sku-2": 300, "sku-3": 40})
    assert cache.price_of("sku-2") == 300
    assert cache.price_of("sku-3") == 40
