"""
api/main.py - Member 4: REST API (FastAPI + Swagger)

Run from the project root:   uvicorn api.main:app --reload
Swagger UI:                  http://localhost:8000/docs
"""
import pandas as pd
from typing import Optional

from fastapi import FastAPI, Query
from sqlalchemy import text

from etl.db import get_engine

app = FastAPI(
    title="Product Intelligence API",
    description="Latest product data and detected changes from the Web-to-Warehouse pipeline.",
    version="1.1.0",
)


def query(sql, params=None):
    """Runs a SELECT and returns a list of dicts (NaN becomes null so the JSON is valid)."""
    with get_engine().connect() as conn:
        df = pd.read_sql(text(sql), conn, params=params or {})
    df = df.astype(object).where(df.notnull(), None)
    return df.to_dict(orient="records")


@app.get("/health", tags=["system"])
def health():
    """Checks that the API can reach the database."""
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


SOURCE_ID = Query(None, ge=1, description="Only this source (see /sources). Omit for all sources.")


@app.get("/sources", tags=["sources"])
def sources():
    """The websites/categories that are scraped every day (managed from the dashboard)."""
    return query("""
        SELECT source_id, name, start_url, category_name, max_products, is_active,
               last_run_at, last_status
        FROM sources ORDER BY source_id
    """)


@app.get("/products/latest", tags=["products"])
def latest(limit: int = Query(50, ge=1, le=1000, description="Max rows to return"),
           source_id: Optional[int] = SOURCE_ID):
    """Products from the latest snapshot."""
    return query("""
        SELECT p.product_name, p.category, ph.price, ph.currency, ph.rating,
               ph.availability, ph.snapshot_date, p.source_id
        FROM price_history ph JOIN products p USING (product_id)
        WHERE ph.snapshot_date = (SELECT MAX(snapshot_date) FROM price_history)
          AND (:sid IS NULL OR p.source_id = :sid)
        ORDER BY p.product_name
        LIMIT :limit
    """, {"limit": limit, "sid": source_id})


@app.get("/products/price-changes", tags=["changes"])
def price_changes(source_id: Optional[int] = SOURCE_ID):
    """Products whose price changed between the last two snapshots."""
    return query("SELECT * FROM v_price_changes WHERE (:sid IS NULL OR source_id = :sid)", {"sid": source_id})


@app.get("/products/new", tags=["changes"])
def new_products(source_id: Optional[int] = SOURCE_ID):
    """Products that first appeared in the latest snapshot."""
    return query("SELECT * FROM v_new_products WHERE (:sid IS NULL OR source_id = :sid)", {"sid": source_id})


@app.get("/products/removed", tags=["changes"])
def removed_products(source_id: Optional[int] = SOURCE_ID):
    """Products present in the previous snapshot but missing from the latest."""
    return query("SELECT * FROM v_removed_products WHERE (:sid IS NULL OR source_id = :sid)", {"sid": source_id})
