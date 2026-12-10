"""Duplicate detection: exact (URL), fuzzy (name, reported not deleted) and catalogue comparison."""
import pandas as pd
from sqlalchemy import text

from etl.dedup import compare_with_catalog, find_fuzzy_duplicates, remove_exact_duplicates


def _df(rows):
    cols = ["product_name", "category", "price", "currency", "rating",
            "availability", "product_url", "scraped_at"]
    return pd.DataFrame([(n, "Fiction", 10.0, "GBP", 3, "In stock", u, "2026-10-14 10:00:00")
                         for n, u in rows], columns=cols)


def test_exact_duplicates_removed_by_url():
    out = remove_exact_duplicates(_df([("A", "u1"), ("A ", "u1"), ("B", "u2")]))
    assert len(out) == 2 and out["product_url"].is_unique


def test_fuzzy_duplicates_flagged_not_deleted():
    df = _df([("Sapiens: A Brief History", "u1"), ("Sapiens A Brief History", "u2"),
              ("Sharp Objects", "u3")])
    pairs = find_fuzzy_duplicates(df)
    assert len(pairs) == 1 and pairs.iloc[0]["similarity"] >= 90
    assert len(df) == 3                                   # nothing was deleted


def test_different_volumes_are_not_exact_duplicates():
    out = remove_exact_duplicates(_df([("Book Vol 1", "u1"), ("Book Vol 2", "u2")]))
    assert len(out) == 2


def test_catalogue_match(test_engine):
    with test_engine.begin() as c:
        c.execute(text("DELETE FROM internal_catalog"))
        c.execute(text("INSERT INTO internal_catalog (product_name, category, internal_price) "
                       "VALUES ('a light in the attic', 'Poetry', 49.99)"))
    out = compare_with_catalog(_df([("A Light in the Attic", "u1"), ("Unknown Book", "u2")]), test_engine)
    assert out["in_internal_catalog"].tolist() == [True, False]
    assert out.loc[0, "internal_price"] == 49.99
