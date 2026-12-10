"""Price text -> number, for US/UK style (1,200.50) and European style (1.200,50)."""
import pytest

from etl import clean as C
from etl.price import canonical_price_text, parse_price_number


@pytest.mark.parametrize("text, expected", [
    ("£51.77", 51.77),
    ("Â£50.10", 50.10),
    ("$9.99", 9.99),
    ("EGP 1,200.50", 1200.50),            # US style (this already worked before)
    ("1.200,50", 1200.50),                # European style
    ("1.200,50 €", 1200.50),
    ("€ 1.234.567,89", 1234567.89),
    ("1,234,567.89", 1234567.89),
    ("1 200,50", 1200.50),                # space as thousands separator
    ("1\u00a0200,50 EGP", 1200.50),       # non-breaking space
    ("1'200.50", 1200.50),                # Swiss style
    ("12,50", 12.50),                     # comma as decimals
    ("12.5", 12.5),
    ("1200", 1200.0),
    ("1200,5", 1200.5),
    ("1.200", 1200.0),                    # ambiguous, read as thousands (see etl/price.py)
    ("1,200", 1200.0),
    ("0.500", 0.5),                       # integer part 0 -> decimals
    ("£-5.00", -5.0),                     # minus sign kept
    ("-€5,50", -5.5),
    ("From $12.50 to $15", 12.50),        # only the first number
])
def test_auto_format(text, expected):
    assert parse_price_number(text) == pytest.approx(expected)


def test_three_decimal_currencies_keep_decimals():
    assert parse_price_number("KWD 1.500", currency="KWD") == pytest.approx(1.5)
    assert parse_price_number("KWD 1.500", currency="USD") == pytest.approx(1500.0)


def test_explicit_formats_override_the_guess():
    assert parse_price_number("1.200", fmt="us") == pytest.approx(1.2)
    assert parse_price_number("1,200", fmt="eu") == pytest.approx(1.2)
    assert parse_price_number("1.200,50", fmt="eu") == pytest.approx(1200.5)
    assert parse_price_number("1,200.50", fmt="us") == pytest.approx(1200.5)


@pytest.mark.parametrize("text", [None, "", "abc", "free", float("nan")])
def test_no_number_gives_none(text):
    assert parse_price_number(text) is None


def test_unknown_format_is_rejected():
    with pytest.raises(ValueError):
        parse_price_number("1", fmt="weird")


def test_canonical_text():
    assert canonical_price_text("1.200,50 €", "eu") == "€1200.50"
    assert canonical_price_text("1.200,50", "eu", "EGP") == "EGP 1200.50"
    assert canonical_price_text("EGP 1.200,50", "auto") == "EGP 1200.50"
    assert canonical_price_text("no price here") == "no price here"


def test_cleaner_understands_european_prices_end_to_end():
    raw = [{"product_name": "Lamp", "category": "Lighting", "price": p, "rating": "Three",
            "availability": "In stock", "product_url": f"http://x/{i}", "scraped_at": "2026-10-15T10:00:00"}
           for i, p in enumerate(["EGP 1.200,50", "1.200,50 €", "€ 12,50", "$1,200.50"])]
    import pandas as pd
    df = C.clean(pd.DataFrame(raw))
    assert list(df["price"]) == [1200.50, 1200.50, 12.50, 1200.50]
    assert list(df["currency"]) == ["EGP", "EUR", "EUR", "USD"]


def test_source_price_format_is_applied_by_the_scraper():
    import scraper.generic_scraper as gs
    html = '<html><body><h1>Lamp</h1><span class="price">1.200</span></body></html>'
    sel = {"selectors": {"name": "h1", "price": "span.price"}, "default_currency": "EGP"}
    eu = gs.resolve_config({**sel, "price_format": "eu"}); eu["default_currency"] = "EGP"
    us = gs.resolve_config({**sel, "price_format": "us"}); us["default_currency"] = "EGP"
    assert gs.extract_product(html, "http://x/1", eu)["price"] == "EGP 1200.00"
    assert gs.extract_product(html, "http://x/1", us)["price"] == "EGP 1.20"
