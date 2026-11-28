"""
Loading tests (run on the throw-away *_test database from conftest.py).
They check the two promises of the loader:
  1) idempotent: loading the same data twice adds nothing;
  2) history: a new day adds one row per product, and a product missing from
     the latest snapshot is marked inactive.
"""
import pandas as pd
from sqlalchemy import text

from etl.load import load_all

COLS = ["product_name", "category", "price", "currency", "rating",
        "availability", "product_url", "scraped_at"]


def assert_test_database(engine):
    """Hard stop: never run destructive SQL on a database that is not a *_test database."""
    name = engine.url.database or ""
    assert name.endswith("_test"), f"Refusing to touch database '{name}': it is not a *_test database"


def _count(conn, table):
    return conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()


def _empty_tables(engine):
    assert_test_database(engine)           # safety guard before any TRUNCATE
    with engine.begin() as c:
        c.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        c.execute(text("TRUNCATE TABLE price_history"))
        c.execute(text("TRUNCATE TABLE products"))
        c.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


def _day1():
    ts = pd.Timestamp("2026-10-14 10:00:00")
    rows = [("Book A", "Poetry", 50.00, "GBP", 3, "In stock", "http://t/1", ts),
            ("Book B", "Travel", 20.00, "GBP", 4, "In stock", "http://t/2", ts)]
    return pd.DataFrame(rows, columns=COLS)


def test_load_is_idempotent(test_engine):
    _empty_tables(test_engine)
    df = _day1()
    load_all(df, test_engine)
    with test_engine.connect() as c:
        first = (_count(c, "products"), _count(c, "price_history"))
    load_all(df, test_engine)
    with test_engine.connect() as c:
        second = (_count(c, "products"), _count(c, "price_history"))
    assert first == second == (2, 2)


def test_new_day_adds_history_and_marks_missing_product_inactive(test_engine):
    _empty_tables(test_engine)
    load_all(_day1(), test_engine)

    ts2 = pd.Timestamp("2026-10-15 10:00:00")
    day2 = pd.DataFrame([("Book A", "Poetry", 45.00, "GBP", 3, "In stock", "http://t/1", ts2)], columns=COLS)
    load_all(day2, test_engine)                       # Book B is missing on day 2

    with test_engine.connect() as c:
        assert _count(c, "products") == 2             # no new product
        assert _count(c, "price_history") == 3        # day1: 2 rows, day2: 1 row
        active = dict(c.execute(text("SELECT product_url, is_active FROM products")).all())
    assert active["http://t/1"] == 1 and active["http://t/2"] == 0
