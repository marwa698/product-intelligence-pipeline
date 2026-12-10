"""Seeded change-detection test (KPI: 100% of seeded changes found).
sql/test_data.sql contains one product for every case; each view must find exactly that one."""
from sqlalchemy import text


def _rows(engine, sql):
    with engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(text(sql))]


def test_price_change_found(seeded_engine):
    rows = _rows(seeded_engine, "SELECT * FROM v_price_changes")
    assert len(rows) == 1
    r = rows[0]
    assert r["product_name"] == "Book A"
    assert float(r["old_price"]) == 50.00 and float(r["new_price"]) == 45.00
    assert float(r["diff"]) == -5.00 and float(r["pct_change"]) == -10.0


def test_new_product_found(seeded_engine):
    rows = _rows(seeded_engine, "SELECT * FROM v_new_products")
    assert [r["product_name"] for r in rows] == ["Book E"]


def test_removed_product_found(seeded_engine):
    rows = _rows(seeded_engine, "SELECT * FROM v_removed_products")
    assert [r["product_name"] for r in rows] == ["Book C"]
    assert float(rows[0]["last_known_price"]) == 15.00


def test_category_change_found(seeded_engine):
    rows = _rows(seeded_engine, "SELECT * FROM v_category_changes")
    assert len(rows) == 1
    assert (rows[0]["product_name"], rows[0]["old_category"], rows[0]["new_category"]) == \
        ("Book D", "Mystery", "Thriller")


def test_category_stats_latest_snapshot(seeded_engine):
    rows = _rows(seeded_engine, "SELECT category, products_count FROM v_category_stats")
    assert {r["category"]: r["products_count"] for r in rows} == \
        {"Poetry": 1, "Travel": 1, "Thriller": 1, "Fiction": 1}
