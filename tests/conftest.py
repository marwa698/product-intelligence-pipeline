"""
Shared pytest fixtures.

SAFETY RULE: tests that need a database NEVER touch your real database.
They run on a separate, throw-away database named "<something>_test"
(created before the tests and dropped after them). If that database cannot be
created (no server, or the user has no CREATE DATABASE permission), the database
tests are SKIPPED, never failed, and nothing is deleted.
"""
import os
import re
from pathlib import Path

import pytest
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

SCHEMA_DB_NAME = "products_db"          # the name written inside sql/schema.sql


def _url(database=None):
    return URL.create(
        "mysql+pymysql",
        username=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        database=database,
        query={"charset": "utf8mb4"},
    )


def _statements(sql_text, test_db):
    """Turn sql/schema.sql into a list of statements that target the test database."""
    sql_text = sql_text.replace(SCHEMA_DB_NAME, test_db)
    no_comments = "\n".join(re.sub(r"--.*$", "", line) for line in sql_text.splitlines())
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def assert_test_database(engine):
    """Hard stop: refuse to run destructive SQL on anything that is not a *_test database."""
    name = engine.url.database or ""
    assert name.endswith("_test"), f"Refusing to touch database '{name}': it is not a *_test database"


@pytest.fixture(scope="session")
def test_engine():
    """SQLAlchemy engine connected to a fresh, empty copy of the schema (<DB_NAME>_test)."""
    real_db = os.getenv("DB_NAME", SCHEMA_DB_NAME)
    if real_db.endswith("_test"):
        pytest.skip("DB_NAME already ends with _test; set DB_NAME to your normal database name")
    test_db = real_db + "_test"

    admin = create_engine(_url(None), pool_pre_ping=True)
    try:
        with admin.begin() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS `{test_db}`"))
            conn.execute(text(f"CREATE DATABASE `{test_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
    except Exception as exc:  # no server, wrong password, or no CREATE DATABASE permission
        pytest.skip(f"Database tests skipped (cannot create '{test_db}'): {type(exc).__name__}")

    engine = create_engine(_url(test_db), pool_pre_ping=True)
    assert_test_database(engine)
    schema = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        for stmt in _statements(schema, test_db):
            conn.execute(text(stmt))

    yield engine

    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS `{test_db}`"))
    admin.dispose()


@pytest.fixture()
def seeded_engine(test_engine):
    """Test database with the views and the two-day sample from sql/test_data.sql
    (Book A price drop, Book C removed, Book D category change, Book E new)."""
    assert_test_database(test_engine)
    db = test_engine.url.database
    with test_engine.begin() as conn:
        for name in ("views.sql", "test_data.sql"):
            sql = (ROOT / "sql" / name).read_text(encoding="utf-8")
            for stmt in _statements(sql, db):
                if stmt.upper().startswith("SELECT"):
                    continue
                conn.execute(text(stmt))
    return test_engine

