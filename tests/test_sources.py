"""Multi-source feature on the throw-away test database: sources table, per-source loading,
daily re-scrape of a saved source, and the end-to-end run for one source."""
import pandas as pd
import pytest
from sqlalchemy import text

import scraper.generic_scraper as gs
from etl import sources as S
from etl.load import load_all
from etl.run_sources import run_one
from tests.conftest import assert_test_database
from tests.site_fixture import start_site

CSS = {"selectors": {"product_link": "a.item", "name": "h1", "price": "span.price", "availability": "span.stock"}}
TS = pd.Timestamp("2026-10-14 10:00:00")


@pytest.fixture()
def db(test_engine, monkeypatch):
    """Empty tables + the code pointed at the test database."""
    assert_test_database(test_engine)
    with test_engine.begin() as c:
        c.execute(text("SET lock_wait_timeout = 15"))
        c.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for t in ("price_history", "products", "sources", "etl_quality_log", "stg_products"):
            c.execute(text(f"TRUNCATE TABLE {t}"))
        c.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
    monkeypatch.setenv("DB_NAME", test_engine.url.database)      # get_engine() now uses the test DB
    return test_engine


@pytest.fixture()
def site(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")
    monkeypatch.setenv("SCRAPE_DELAY", "0")
    gs._robots_cache.clear()
    srv, base = start_site()
    yield base
    srv.shutdown()


def frame(names, price=10.0):
    rows = [(n, "Cat", price, "USD", 3, "In stock", f"http://shop/{n}", TS) for n in names]
    return pd.DataFrame(rows, columns=["product_name", "category", "price", "currency", "rating",
                                       "availability", "product_url", "scraped_at"])


def count(engine, sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


# ---------------------------------------------------------------- sources table
def test_empty_table_gets_the_default_source(db):
    active = S.get_active_sources(db)
    assert len(active) == 1 and active[0]["start_url"] == gs.DEFAULT_BOOKS_URL
    assert gs.is_default_books_source(active[0])
    assert len(S.get_active_sources(db)) == 1                   # not inserted twice


def test_add_source_validates_and_rejects_duplicates(db, site):
    sid = S.add_source("Fake shop", site + "/shop/index.html", "Home", CSS, 20, engine=db)
    assert sid > 0
    with pytest.raises(ValueError, match="already"):
        S.add_source("Again", site + "/shop/index.html", engine=db)
    with pytest.raises(ValueError):
        S.add_source("", site + "/x", engine=db)
    with pytest.raises(ValueError):
        S.add_source("Bad selector", site + "/y", config={"selectors": {"name": "h1[["}}, engine=db)
    with pytest.raises(ValueError):
        S.add_source("Too many", site + "/z", max_products=99999, engine=db)


def test_private_urls_cannot_be_added(db, monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)
    with pytest.raises(ValueError):
        S.add_source("Internal", "http://127.0.0.1/admin", engine=db)


def test_robots_disallow_blocks_adding_a_source(db, monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")
    gs._robots_cache.clear()
    srv, base = start_site(robots="User-agent: *\nDisallow: /shop/\n")
    try:
        with pytest.raises(PermissionError):
            S.add_source("Blocked", base + "/shop/index.html", config=CSS, engine=db)
    finally:
        srv.shutdown()


def test_inactive_sources_are_not_scraped(db, site):
    sid = S.add_source("Fake shop", site + "/shop/index.html", config=CSS, engine=db)
    S.set_active(sid, False, db)
    S.ensure_default_source(db)
    assert [s["source_id"] for s in S.get_active_sources(db)] != [sid]
    S.set_active(sid, True, db)
    assert sid in [s["source_id"] for s in S.get_active_sources(db)]


# ---------------------------------------------------------------- loading several sources
def test_a_source_only_deactivates_its_own_products(db):
    with db.begin() as c:
        c.execute(text("INSERT INTO sources (name, start_url) VALUES ('A','http://a/'), ('B','http://b/')"))
    with db.connect() as c:
        a, b = [r[0] for r in c.execute(text("SELECT source_id FROM sources ORDER BY source_id"))]
    load_all(frame(["a1", "a2", "a3"]), db, source_id=a)
    load_all(frame(["b1", "b2"]), db, source_id=b)
    load_all(frame(["a1", "a2"]), db, source_id=a)                # a3 disappeared from source A only
    with db.connect() as c:
        active = dict(c.execute(text("SELECT product_name, is_active FROM products")).all())
    assert active == {"a1": 1, "a2": 1, "a3": 0, "b1": 1, "b2": 1}
    assert count(db, f"SELECT COUNT(*) FROM products WHERE source_id = {a}") == 3
    assert count(db, f"SELECT COUNT(*) FROM products WHERE source_id = {b}") == 2


def test_loading_the_same_source_twice_is_idempotent(db):
    with db.begin() as c:
        c.execute(text("INSERT INTO sources (name, start_url) VALUES ('A','http://a/')"))
    sid = count(db, "SELECT source_id FROM sources")
    load_all(frame(["a1", "a2"]), db, source_id=sid)
    first = (count(db, "SELECT COUNT(*) FROM products"), count(db, "SELECT COUNT(*) FROM price_history"))
    load_all(frame(["a1", "a2"]), db, source_id=sid)
    assert first == (count(db, "SELECT COUNT(*) FROM products"), count(db, "SELECT COUNT(*) FROM price_history")) == (2, 2)


def test_views_expose_source_id(db):
    with db.begin() as c:
        c.execute(text("INSERT INTO sources (name, start_url) VALUES ('A','http://a/')"))
    sid = count(db, "SELECT source_id FROM sources")
    load_all(frame(["a1"], 10.0), db, source_id=sid)
    day2 = frame(["a1", "a2"], 12.0)
    day2["scraped_at"] = pd.Timestamp("2026-10-15 10:00:00")
    load_all(day2, db, source_id=sid)
    with db.connect() as c:
        change = c.execute(text("SELECT product_name, old_price, new_price, source_id FROM v_price_changes")).one()
        new = c.execute(text("SELECT product_name, source_id FROM v_new_products")).one()
    assert tuple(change) == ("a1", 10.0, 12.0, sid) and tuple(new) == ("a2", sid)


# ---------------------------------------------------------------- end to end for one saved source
def test_run_one_scrapes_cleans_loads_and_is_repeatable(db, site, tmp_path, monkeypatch):
    monkeypatch.setattr(gs, "RAW_DIR", tmp_path / "raw")
    monkeypatch.chdir(tmp_path)
    sid = S.add_source("Fake shop", site + "/shop/index.html", "Home", CSS, 10, engine=db)
    source = [s for s in S.list_sources(db) if s["source_id"] == sid][0]

    summary = run_one(source)
    assert summary["rows_scraped"] == 2 and summary["rows_loaded"] == 2 and summary["rows_rejected"] == 0
    with db.connect() as c:
        rows = c.execute(text("SELECT product_name, source_id FROM products ORDER BY product_name")).all()
        st = c.execute(text("SELECT last_status, last_error FROM sources WHERE source_id=:i"), {"i": sid}).one()
        checks = c.execute(text("SELECT COUNT(*) FROM etl_quality_log WHERE source_id=:i"), {"i": sid}).scalar()
    assert [tuple(r) for r in rows] == [("Alpha Lamp", sid), ("Beta Chair", sid)]
    assert tuple(st) == ("success", None) and checks == 7

    run_one(source)                                                # the "next day" run, same data
    assert count(db, "SELECT COUNT(*) FROM products") == 2
    assert count(db, "SELECT COUNT(*) FROM price_history") == 2   # same day -> still one snapshot row each


def test_failed_source_is_recorded_and_does_not_touch_other_data(db, site, tmp_path, monkeypatch):
    monkeypatch.setattr(gs, "RAW_DIR", tmp_path / "raw")
    monkeypatch.chdir(tmp_path)
    sid = S.add_source("No prices", site + "/shop/page2.html", config=CSS, engine=db)
    source = [s for s in S.list_sources(db) if s["source_id"] == sid][0]
    with pytest.raises(ValueError):
        run_one(source)
    with db.connect() as c:
        st = c.execute(text("SELECT last_status, last_error FROM sources WHERE source_id=:i"), {"i": sid}).one()
    assert st[0] == "failed" and "Nothing could be scraped" in st[1]
    assert count(db, "SELECT COUNT(*) FROM products") == 0
