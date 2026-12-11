"""Generated gold artifact for CR-006."""

from __future__ import annotations

from pathlib import Path

FILES = {'pricing/cache.py': '"""Catalog price lookup with a small cache."""\n\nCATALOG = {"sku-1": 100, "sku-2": 250}\n\n_cache = {}\n\n\ndef price_of(sku):\n    if sku not in _cache:\n        _cache[sku] = CATALOG[sku]\n    return _cache[sku]\n\n\ndef update_price(sku, cents):\n    CATALOG[sku] = cents\n    _cache.pop(sku, None)\n\n\ndef bulk_update(prices):\n    for sku, cents in prices.items():\n        CATALOG[sku] = cents\n        _cache.pop(sku, None)\n'}


def apply(workspace: Path) -> None:
    root = Path(workspace)
    for relative, content in FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8"))
