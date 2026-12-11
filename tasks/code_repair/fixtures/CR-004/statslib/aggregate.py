"""Revenue aggregation helpers."""


def margin_pct(rows):
    """Return the profit margin as a percentage rounded to two decimals."""
    total_profit = sum(row["profit_cents"] for row in rows)
    return round(total_profit / len(rows) / 100 * 100, 2)


def revenue_total(rows):
    return sum(row["revenue_cents"] for row in rows)
