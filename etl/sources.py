"""
etl/sources.py : the list of websites/categories that the pipeline scrapes every day.

Sources live in the MySQL table `sources`. The dashboard "Sources" page adds them, the Airflow
DAG reads the active ones on every run, so a source added today is scraped again tomorrow and
every day after that (same product -> a new price_history row per day -> price change detection).
"""
import json
import logging
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from etl.db import get_engine
from scraper.generic_scraper import (DEFAULT_BOOKS_URL, resolve_config, robots_allowed,
                                     validate_url)

log = logging.getLogger(__name__)

DEFAULT_SOURCE = {
    "name": "Books to Scrape (all books)",
    "start_url": DEFAULT_BOOKS_URL,
    "category_name": None,
    "config": {"preset": "books_toscrape"},
    "max_products": 1000,
}

COLUMNS = ("source_id, name, start_url, category_name, config, max_products, is_active, "
           "created_at, last_run_at, last_status, last_error")


def _to_dict(row):
    d = dict(row._mapping)
    cfg = d.get("config")
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    d["config"] = cfg or {}
    return d


def source_tag(source):
    """Short tag used in file names, e.g. 's3'. None for the legacy single-source mode."""
    return f"s{source['source_id']}" if source.get("source_id") else None


def list_sources(engine=None, only_active=False):
    engine = engine or get_engine()
    sql = f"SELECT {COLUMNS} FROM sources" + (" WHERE is_active = TRUE" if only_active else "") + " ORDER BY source_id"
    with engine.connect() as conn:
        return [_to_dict(r) for r in conn.execute(text(sql))]


def ensure_default_source(engine=None):
    """Insert the default books.toscrape.com source if it is not there yet."""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO sources (name, start_url, category_name, config, max_products) "
            "VALUES (:name, :url, NULL, :cfg, :mp) ON DUPLICATE KEY UPDATE name = VALUES(name)"),
            {"name": DEFAULT_SOURCE["name"], "url": DEFAULT_SOURCE["start_url"],
             "cfg": json.dumps(DEFAULT_SOURCE["config"]), "mp": DEFAULT_SOURCE["max_products"]})


def get_active_sources(engine=None):
    """What the DAG scrapes today. An empty table means 'first run': use the default source.
    If the `sources` table does not exist (database not migrated yet) the pipeline still works
    in the old single-source way (source_id = None)."""
    engine = engine or get_engine()
    try:
        rows = list_sources(engine)
        if not rows:
            ensure_default_source(engine)
            rows = list_sources(engine)
        return [r for r in rows if r["is_active"]]
    except ProgrammingError:
        log.warning("Table `sources` not found - run sql/migrate_add_sources.sql. Using the default source.")
        return [dict(DEFAULT_SOURCE, source_id=None, is_active=True)]


def add_source(name, start_url, category_name=None, config=None, max_products=100,
               engine=None, check_robots=True):
    """Validate and save a new source. Returns its source_id. Raises ValueError/PermissionError."""
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Name is required (max 100 characters)")
    start_url = validate_url(start_url)
    if len(start_url) > 1000:
        raise ValueError("URL is too long")
    category_name = (category_name or "").strip()[:100] or None
    max_products = int(max_products)
    if not 1 <= max_products <= 5000:
        raise ValueError("max_products must be between 1 and 5000")
    config = config or {}
    resolve_config(config, start_url)                       # raises on invalid selectors/currency/login
    if check_robots and not robots_allowed(start_url):
        raise PermissionError("robots.txt of this website does not allow scraping this page")
    engine = engine or get_engine()
    with engine.begin() as conn:
        exists = conn.execute(text("SELECT source_id FROM sources WHERE start_url = :u"), {"u": start_url}).first()
        if exists:
            raise ValueError("This URL is already in the list of sources")
        res = conn.execute(text(
            "INSERT INTO sources (name, start_url, category_name, config, max_products) "
            "VALUES (:n, :u, :c, :cfg, :mp)"),
            {"n": name, "u": start_url, "c": category_name, "cfg": json.dumps(config), "mp": max_products})
        return res.lastrowid


def _clean_fields(name, start_url, category_name, config, max_products):
    """Same validation for add and edit. Returns the cleaned values."""
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Name is required (max 100 characters)")
    start_url = validate_url(start_url)
    if len(start_url) > 1000:
        raise ValueError("URL is too long")
    category_name = (category_name or "").strip()[:100] or None
    max_products = int(max_products)
    if not 1 <= max_products <= 5000:
        raise ValueError("max_products must be between 1 and 5000")
    config = config or {}
    resolve_config(config, start_url)                       # raises on invalid selectors/currency/login
    return name, start_url, category_name, config, max_products


def update_source(source_id, name, start_url, category_name=None, config=None, max_products=100,
                  engine=None, check_robots=True):
    """Edit a saved source. robots.txt is checked again only when the URL changed.
    Raises ValueError/PermissionError. The products already collected are not touched."""
    name, start_url, category_name, config, max_products = _clean_fields(
        name, start_url, category_name, config, max_products)
    engine = engine or get_engine()
    with engine.begin() as conn:
        current = conn.execute(text("SELECT start_url FROM sources WHERE source_id = :i"),
                               {"i": int(source_id)}).first()
        if current is None:
            raise ValueError("This source no longer exists")
        clash = conn.execute(text("SELECT source_id FROM sources WHERE start_url = :u AND source_id <> :i"),
                             {"u": start_url, "i": int(source_id)}).first()
        if clash:
            raise ValueError("Another source already uses this URL")
        if check_robots and start_url != current[0] and not robots_allowed(start_url):
            raise PermissionError("robots.txt of this website does not allow scraping this page")
        conn.execute(text(
            "UPDATE sources SET name = :n, start_url = :u, category_name = :c, config = :cfg, "
            "max_products = :mp WHERE source_id = :i"),
            {"n": name, "u": start_url, "c": category_name, "cfg": json.dumps(config),
             "mp": max_products, "i": int(source_id)})


def delete_source(source_id, engine=None):
    """Remove a source from the list. Its products and price history are KEPT (the foreign key
    sets products.source_id to NULL), so old charts keep working. Returns True if a row was deleted."""
    with (engine or get_engine()).begin() as conn:
        res = conn.execute(text("DELETE FROM sources WHERE source_id = :i"), {"i": int(source_id)})
        return res.rowcount > 0


def set_active(source_id, active, engine=None):
    with (engine or get_engine()).begin() as conn:
        conn.execute(text("UPDATE sources SET is_active = :a WHERE source_id = :i"),
                     {"a": bool(active), "i": int(source_id)})


def update_source_status(source_id, status, error=None, engine=None):
    """Remember how the last run of a source went (shown in the dashboard). Never raises."""
    if not source_id:
        return
    try:
        with (engine or get_engine()).begin() as conn:
            conn.execute(text("UPDATE sources SET last_run_at = :t, last_status = :s, last_error = :e "
                              "WHERE source_id = :i"),
                         {"t": datetime.now(), "s": status, "e": (error or None) and str(error)[:1000], "i": int(source_id)})
    except Exception as e:                                   # status is nice-to-have, never break a run
        log.error("Could not update source status: %s", e)
