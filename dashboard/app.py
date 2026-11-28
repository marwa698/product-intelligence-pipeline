"""
dashboard/app.py - Member 1 (Marwa): Streamlit dashboard
Page 1  Overview        : 4 charts built from the SQL views (FR-27)
Page 2  Pipeline Health : runs from pipeline_run_log + quality checks (FR-34)

Run from the project root:   streamlit run dashboard/app.py
DB settings come from .env (DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD).
From your laptop use DB_HOST=localhost and DB_PORT=3307 (the Docker warehouse).
"""
import os

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

load_dotenv()

st.set_page_config(page_title="Product Intelligence", page_icon="📊", layout="wide")

TEAL, NAVY, ORANGE = "#14a085", "#0f2a5c", "#f28c28"


# ---------------------------------------------------------------- database
@st.cache_resource
def get_engine():
    url = URL.create(
        "mysql+pymysql",
        username=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3307")),
        database=os.getenv("DB_NAME", "products_db"),
        query={"charset": "utf8mb4"},
    )
    return create_engine(url, pool_pre_ping=True)


@st.cache_data(ttl=60)
def run_query(sql: str) -> pd.DataFrame:
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn)


def safe_query(sql: str, what: str):
    """Returns a DataFrame, or None (and shows a clear message) if the query fails."""
    try:
        return run_query(sql)
    except Exception as e:
        st.warning(f"Could not read {what}. Check that the database is running and "
                   f"the SQL files were applied. Details: {str(e)[:200]}")
        return None


# ---------------------------------------------------------------- sidebar
st.sidebar.title("Product Intelligence")
page = st.sidebar.radio("Page", ["Overview", "Pipeline Health"])
if st.sidebar.button("Refresh data"):
    st.cache_data.clear()
    st.rerun()


# ================================================================ OVERVIEW
def overview():
    st.title("Product price overview")

    snaps = safe_query("SELECT snapshot_date, COUNT(*) AS products "
                       "FROM price_history GROUP BY snapshot_date ORDER BY snapshot_date",
                       "price_history")
    if snaps is None:
        return
    if snaps.empty:
        st.info("price_history is empty. Trigger the Airflow DAG once, then refresh.")
        return

    latest = snaps["snapshot_date"].max()
    c1, c2, c3 = st.columns(3)
    c1.metric("Latest snapshot", str(latest))
    c2.metric("Products in latest snapshot", int(snaps.iloc[-1]["products"]))
    c3.metric("Snapshots stored", len(snaps))
    if len(snaps) < 2:
        st.info("Only one snapshot exists, so charts 2 to 4 stay empty until a second "
                "day is loaded (run the DAG again tomorrow, or use demo_second_snapshot.sql).")

    # ---- 1) price distribution per category
    st.subheader("1. Price distribution by category")
    prices = safe_query("""
        SELECT category, price FROM price_history
        WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM price_history)
    """, "latest prices")
    stats = safe_query("SELECT * FROM v_category_stats ORDER BY products_count DESC",
                       "v_category_stats")
    if prices is not None and not prices.empty:
        n = st.slider("Number of categories", 5, 50, 12)
        top = (prices.groupby("category").size().sort_values(ascending=False).head(n).index)
        fig = px.box(prices[prices["category"].isin(top)], x="category", y="price",
                     color_discrete_sequence=[TEAL], labels={"price": "Price (GBP)", "category": ""})
        fig.update_layout(height=420, margin=dict(t=10))
        st.plotly_chart(fig, use_container_width=True)
    if stats is not None and not stats.empty:
        with st.expander("Category statistics (v_category_stats)"):
            st.dataframe(stats, use_container_width=True, hide_index=True)

    # ---- 2) biggest price changes
    st.subheader("2. Biggest price changes")
    ch = safe_query("SELECT * FROM v_price_changes", "v_price_changes")
    if ch is not None:
        if ch.empty:
            st.info("No price changes between the last two snapshots.")
        else:
            ch["abs_pct"] = ch["pct_change"].abs()
            top = ch.sort_values("abs_pct", ascending=False).head(20)
            fig = px.bar(top, x="pct_change", y="product_name", orientation="h",
                         color=top["pct_change"] > 0,
                         color_discrete_map={True: ORANGE, False: TEAL},
                         labels={"pct_change": "Change (%)", "product_name": ""})
            fig.update_layout(height=520, showlegend=False,
                              yaxis=dict(autorange="reversed"), margin=dict(t=10))
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(ch.drop(columns="abs_pct"), use_container_width=True, hide_index=True)

    # ---- 3) new and removed per run
    st.subheader("3. New and removed products per run")
    ph = safe_query("SELECT product_id, snapshot_date FROM price_history", "price_history")
    if ph is not None and ph["snapshot_date"].nunique() >= 2:
        dates = sorted(ph["snapshot_date"].unique())
        sets = {d: set(ph.loc[ph["snapshot_date"] == d, "product_id"]) for d in dates}
        seen, rows = set(sets[dates[0]]), []
        for prev, cur in zip(dates, dates[1:]):
            rows.append({"snapshot_date": str(cur),
                         "New": len(sets[cur] - seen),
                         "Removed": len(sets[prev] - sets[cur])})
            seen |= sets[cur]
        rem = pd.DataFrame(rows).melt("snapshot_date", var_name="Type", value_name="Products")
        fig = px.bar(rem, x="snapshot_date", y="Products", color="Type", barmode="group",
                     color_discrete_map={"New": TEAL, "Removed": ORANGE},
                     labels={"snapshot_date": "Run date"})
        fig.update_layout(height=360, margin=dict(t=10))
        st.plotly_chart(fig, use_container_width=True)
        a, b = st.columns(2)
        new = safe_query("SELECT * FROM v_new_products", "v_new_products")
        gone = safe_query("SELECT * FROM v_removed_products", "v_removed_products")
        if new is not None:
            a.caption("New in the latest run")
            a.dataframe(new, use_container_width=True, hide_index=True)
        if gone is not None:
            b.caption("Removed in the latest run")
            b.dataframe(gone, use_container_width=True, hide_index=True)

    # ---- 4) category changes
    st.subheader("4. Category changes")
    cc = safe_query("SELECT * FROM v_category_changes", "v_category_changes")
    if cc is not None:
        if cc.empty:
            st.info("No product changed category between the last two snapshots.")
        else:
            cc["move"] = cc["old_category"] + " → " + cc["new_category"]
            cnt = cc.groupby("move").size().reset_index(name="Products").sort_values("Products")
            fig = px.bar(cnt, x="Products", y="move", orientation="h",
                         color_discrete_sequence=[NAVY], labels={"move": ""})
            fig.update_layout(height=max(220, 40 * len(cnt)), margin=dict(t=10))
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(cc.drop(columns="move"), use_container_width=True, hide_index=True)


# ================================================================ HEALTH
def health():
    st.title("Pipeline health")
    runs = safe_query("SELECT * FROM pipeline_run_log ORDER BY start_time DESC LIMIT 30",
                      "pipeline_run_log")
    if runs is not None:
        if runs.empty:
            st.info("No runs are logged yet. Trigger the DAG in Airflow; each finished run "
                    "adds one row to pipeline_run_log.")
        else:
            ok = (runs["status"] == "success").mean() * 100
            last = runs.iloc[0]
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Last run", str(last["status"]))
            c2.metric("Success rate (last 30)", f"{ok:.0f}%")
            c3.metric("Last duration", f"{int(last['duration_sec'] // 60)} min")
            c4.metric("Rows loaded", "-" if pd.isna(last["rows_loaded"]) else int(last["rows_loaded"]))

            r = runs.sort_values("start_time")
            fig = px.line(r, x="start_time", y=r["duration_sec"] / 60, markers=True,
                          color_discrete_sequence=[NAVY],
                          labels={"start_time": "Run start", "y": "Duration (min)"})
            fig.update_layout(height=300, margin=dict(t=10))
            st.subheader("Run duration")
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Rows per run")
            m = r.melt(id_vars="start_time",
                       value_vars=["rows_scraped", "rows_loaded", "rows_rejected"],
                       var_name="Metric", value_name="Rows")
            fig = px.bar(m, x="start_time", y="Rows", color="Metric", barmode="group",
                         color_discrete_sequence=[NAVY, TEAL, ORANGE],
                         labels={"start_time": "Run start"})
            fig.update_layout(height=340, margin=dict(t=10))
            st.plotly_chart(fig, use_container_width=True)

            st.subheader("Last 30 runs")
            st.dataframe(runs.drop(columns=["created_at"], errors="ignore"),
                         use_container_width=True, hide_index=True)

    st.subheader("Latest data-quality checks")
    q = safe_query("""
        SELECT run_date, check_name, status, details FROM etl_quality_log
        WHERE run_date = (SELECT MAX(run_date) FROM etl_quality_log)
        ORDER BY log_id DESC LIMIT 12
    """, "etl_quality_log")
    if q is not None:
        if q.empty:
            st.info("No quality checks are logged yet.")
        else:
            st.dataframe(q, use_container_width=True, hide_index=True)


overview() if page == "Overview" else health()
