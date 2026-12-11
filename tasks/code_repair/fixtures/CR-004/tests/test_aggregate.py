from statslib.aggregate import margin_pct, revenue_total

ROWS = [
    {"revenue_cents": 1000, "profit_cents": 100},
    {"revenue_cents": 3000, "profit_cents": 300},
]


def test_margin_uses_total_revenue():
    assert margin_pct(ROWS) == 10.0


def test_margin_rounds_to_two_decimals():
    rows = [
        {"revenue_cents": 1000, "profit_cents": 123},
        {"revenue_cents": 2000, "profit_cents": 1},
    ]
    assert margin_pct(rows) == 4.13


def test_zero_revenue_is_zero_margin():
    assert margin_pct([{"revenue_cents": 0, "profit_cents": 0}]) == 0.0


def test_revenue_total():
    assert revenue_total(ROWS) == 4000
