"""
dashboard/app.py - Member 1 (Marwa): Streamlit dashboard
Page 1  Overview        : 5 charts, each one answers a question (FR-27), filter by source
Page 2  Sources         : add any website/category, test it, edit it, switch it on/off, scrape it now, delete it
Page 3  Pipeline Health : runs from pipeline_run_log + quality checks (FR-34)
 
Run from the project root:   streamlit run dashboard/app.py
DB settings come from .env (DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD).
From your laptop use DB_HOST=localhost and DB_PORT=3307 (the Docker warehouse).
"""
import hmac
import os
import sys
from pathlib import Path
 
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `etl` and `scraper` can be imported
 
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
 
load_dotenv()
 
from etl import sources as src_db                       # noqa: E402  (needs the sys.path line above)
from scraper.generic_scraper import (ChallengeDetected, PRESETS, SELECTOR_KEYS,   # noqa: E402
                                     preview_source)
 
st.set_page_config(page_title="Product Intelligence", page_icon="📊", layout="wide")
 
TEAL, NAVY, ORANGE = "#14a085", "#0f2a5c", "#f28c28"
LRM = "\u200e"                      # invisible "left-to-right mark" (used for DISPLAY only, see ltr())
 
 
# ---------------------------------------------------------------- small display helpers
def ltr(value):
    """Display only. A name that starts with a number and an Arabic word ('98 بوصة Crystal UHD ...') is shown
    right-to-left by the browser, so the number lands at the wrong end. An invisible left-to-right mark in front
    keeps the order. The database is NOT changed (the stored names stay clean)."""
    return value if value is None or pd.isna(value) else LRM + str(value)
 
 
def ltr_df(df, columns=("product_name", "category", "old_category", "new_category")):
    out = df.copy()
    for c in columns:
        if c in out.columns:
            out[c] = out[c].map(ltr)
    return out
 
 
def question(title, hint):
    """Every chart answers one clear question: the question is the title, one line explains how to read it."""
    st.subheader(title)
    st.caption(hint)
 
 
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
page = st.sidebar.radio("Page", ["Overview", "Sources", "Pipeline Health"])
if st.sidebar.button("Refresh data"):
    st.cache_data.clear()
    st.rerun()
 
 
# ================================================================ OVERVIEW
def overview():
    st.title("Product price overview")
 
    # ---- source filter (all sources together, or one website/category)
    sources = safe_query("SELECT source_id, name FROM sources ORDER BY source_id", "sources")
    sid = None
    if sources is not None and len(sources) > 1:
        names = {int(r.source_id): r.name for r in sources.itertuples()}
        choice = st.sidebar.selectbox("Source", ["All sources"] + list(names.values()))
        if choice != "All sources":
            sid = next(k for k, v in names.items() if v == choice)
    where = f" WHERE source_id = {int(sid)}" if sid else ""          # for the SQL views
    cond = f" AND p.source_id = {int(sid)}" if sid else ""            # for price_history queries
 
    snaps = safe_query("SELECT ph.snapshot_date, COUNT(*) AS products "
                       "FROM price_history ph JOIN products p USING (product_id) "
                       f"WHERE 1=1{cond} GROUP BY ph.snapshot_date ORDER BY ph.snapshot_date",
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
 
    # ---- 1) which categories are expensive, and how wide are the prices inside each one
    question("1. Which categories are the most expensive?",
             "Average price per category in the latest snapshot, then how widely prices spread inside each category.")
    prices = safe_query(f"""
        SELECT ph.category, ph.price, ph.currency FROM price_history ph
        JOIN products p USING (product_id)
        WHERE ph.snapshot_date = (SELECT MAX(snapshot_date) FROM price_history){cond}
    """, "latest prices")
    if sid is None:
        stats = safe_query("SELECT * FROM v_category_stats ORDER BY products_count DESC",
                           "v_category_stats")
    elif prices is not None and not prices.empty:                  # one source: same numbers, computed here
        g = prices.groupby("category")["price"]
        stats = pd.DataFrame({"avg_price": g.mean().round(2), "min_price": g.min(),
                              "max_price": g.max(), "products_count": g.size()}).reset_index() \
                  .sort_values("products_count", ascending=False)
    else:
        stats = None
    currency = ""
    if prices is not None and not prices.empty:
        currencies = sorted(prices["currency"].dropna().unique())
        currency = currencies[0] if currencies else ""
        if len(currencies) > 1:                                    # never mix GBP and USD in one chart
            st.warning("These sources use different currencies. Pick one currency (or one source).")
            currency = st.selectbox("Currency", currencies)
            prices = prices[prices["currency"] == currency]
        prices = prices.assign(price=prices["price"].astype(float))
        n_cat = prices["category"].nunique()
        if n_cat < 2:
            st.info("Only one category has data right now, so there is nothing to compare. "
                    "Add more categories from the Sources page.")
        n = st.slider("Number of categories", 5, 50, 12) if n_cat > 5 else n_cat
        top = (prices.groupby("category").size().sort_values(ascending=False).head(n).index)
        shown = prices[prices["category"].isin(top)]
        avg = (shown.groupby("category")["price"].agg(avg_price="mean", products="size").reset_index()
                    .sort_values("avg_price"))
        avg["avg_price"] = avg["avg_price"].round(2)
        fig = px.bar(avg.assign(category=avg["category"].map(ltr)), x="avg_price", y="category", orientation="h",
                     color_discrete_sequence=[NAVY], hover_data={"products": True},
                     text="avg_price",
                     labels={"avg_price": f"Average price ({currency or 'currency'})", "category": ""})
        fig.update_layout(height=max(260, 34 * len(avg) + 80), margin=dict(t=10))
        st.plotly_chart(fig, width="stretch")
 
        st.caption("How widely do prices spread inside each category? "
                   "(box = the middle half of the prices, line = the median, dots = unusual prices)")
        fig = px.box(shown.assign(category=shown["category"].map(ltr)), x="category", y="price",
                     color_discrete_sequence=[TEAL],
                     labels={"price": f"Price ({currency or 'currency'})", "category": ""})
        fig.update_layout(height=420, margin=dict(t=10))
        st.plotly_chart(fig, width="stretch")
    if stats is not None and not stats.empty:
        with st.expander("Category statistics (v_category_stats)"):
            st.dataframe(ltr_df(stats), width="stretch", hide_index=True)
 
    # ---- 2) biggest price changes
    question("2. Which products changed price the most?",
             "Compares the last two snapshots. Orange = the price went up, teal = the price went down.")
    ch = safe_query(f"SELECT * FROM v_price_changes{where}", "v_price_changes")
    if ch is not None:
        if ch.empty:
            st.info("No price changes between the last two snapshots.")
        else:
            ch["abs_pct"] = ch["pct_change"].abs()
            top = ch.sort_values("abs_pct", ascending=False).head(20)
            fig = px.bar(ltr_df(top), x="pct_change", y="product_name", orientation="h",
                         color=top["pct_change"] > 0,
                         color_discrete_map={True: ORANGE, False: TEAL},
                         labels={"pct_change": "Change (%)", "product_name": ""})
            fig.update_layout(height=520, showlegend=False,
                              yaxis=dict(autorange="reversed"), margin=dict(t=10))
            st.plotly_chart(fig, width="stretch")
            st.dataframe(ltr_df(ch.drop(columns="abs_pct")), width="stretch", hide_index=True)
 
    # ---- 3) new and removed per run
    question("3. Which products appeared or disappeared in each run?",
             "New = seen for the first time in that run. Removed = was there in the previous run but not in this one.")
    ph = safe_query("SELECT ph.product_id, ph.snapshot_date FROM price_history ph "
                    f"JOIN products p USING (product_id) WHERE 1=1{cond}", "price_history")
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
        st.plotly_chart(fig, width="stretch")
        a, b = st.columns(2)
        new = safe_query(f"SELECT * FROM v_new_products{where}", "v_new_products")
        gone = safe_query(f"SELECT * FROM v_removed_products{where}", "v_removed_products")
        if new is not None:
            a.caption("New in the latest run")
            a.dataframe(ltr_df(new), width="stretch", hide_index=True)
        if gone is not None:
            b.caption("Removed in the latest run")
            b.dataframe(ltr_df(gone), width="stretch", hide_index=True)
 
    # ---- 4) category changes
    question("4. Did any product move to another category?",
             "Products whose category label is different from the previous snapshot.")
    cc = safe_query(f"SELECT * FROM v_category_changes{where}", "v_category_changes")
    if cc is not None:
        if cc.empty:
            st.info("No product changed category between the last two snapshots.")
        else:
            cc["move"] = cc["old_category"] + " → " + cc["new_category"]
            cnt = cc.groupby("move").size().reset_index(name="Products").sort_values("Products")
            fig = px.bar(cnt, x="Products", y="move", orientation="h",
                         color_discrete_sequence=[NAVY], labels={"move": ""})
            fig.update_layout(height=max(220, 40 * len(cnt)), margin=dict(t=10))
            st.plotly_chart(fig, width="stretch")
            st.dataframe(ltr_df(cc.drop(columns="move")), width="stretch", hide_index=True)
 
    # ---- 5) price history of ONE product (line chart)
    question("5. How has the price of one product moved over time?",
             "Pick a category, then a product (you can type part of its name). The line grows by one dot per daily run.")
    plist = safe_query(f"""
        SELECT p.product_id, p.product_name, COALESCE(p.category, 'Unknown') AS category
        FROM products p
        WHERE EXISTS (SELECT 1 FROM price_history h WHERE h.product_id = p.product_id){cond}
        ORDER BY p.product_name
    """, "products")
    if plist is None:
        return
    if plist.empty:
        st.info("No products to show yet.")
        return
    f1, f2 = st.columns([1, 3])
    cats = ["All categories"] + sorted(plist["category"].unique())
    cat_choice = f1.selectbox("Category", cats, key="pp_cat")
    shown = plist if cat_choice == "All categories" else plist[plist["category"] == cat_choice]
    labels = {int(r.product_id): ltr(r.product_name if len(r.product_name) <= 90 else r.product_name[:87] + "...")
              for r in shown.itertuples()}
    pid = f2.selectbox(f"Product ({len(labels)} found, type to search)", list(labels),
                       format_func=lambda i: labels[i], key="pp_product")
    hist = safe_query(f"SELECT snapshot_date, price, currency, availability FROM price_history "
                      f"WHERE product_id = {int(pid)} ORDER BY snapshot_date", "price history of the product")
    if hist is None or hist.empty:
        st.info("No prices stored for this product.")
        return
    hist["snapshot_date"] = pd.to_datetime(hist["snapshot_date"])
    hist["price"] = hist["price"].astype(float)
    cur = hist["currency"].dropna().iloc[-1] if hist["currency"].notna().any() else ""
    first, last = hist["price"].iloc[0], hist["price"].iloc[-1]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Latest price", f"{last:,.2f} {cur}".strip(),
              delta=(f"{(last - first) / first * 100:+.1f}% since first" if len(hist) > 1 and first else None),
              delta_color="inverse")
    m2.metric("Lowest", f"{hist['price'].min():,.2f}")
    m3.metric("Highest", f"{hist['price'].max():,.2f}")
    m4.metric("Snapshots", len(hist))
    fig = px.line(hist, x="snapshot_date", y="price", markers=True, color_discrete_sequence=[NAVY],
                  labels={"snapshot_date": "Date", "price": f"Price ({cur or 'currency'})"})
    fig.update_traces(marker=dict(size=9), line=dict(width=2))
    fig.update_xaxes(type="date", tickformat="%Y-%m-%d")
    fig.update_layout(height=380, margin=dict(t=10))
    st.plotly_chart(fig, width="stretch")
    if len(hist) < 2:
        st.info("This product has only one snapshot, so you see a single dot. The line appears after the "
                "next daily run (or use demo_second_snapshot.sql).")
    with st.expander("Prices table"):
        st.dataframe(hist.assign(snapshot_date=hist["snapshot_date"].dt.date), width="stretch", hide_index=True)
 
 
# ================================================================ HEALTH
def health():
    st.title("Pipeline health")
    st.caption("Did the daily runs finish, how long did they take, and did the data pass its quality checks?")
    runs = safe_query("SELECT * FROM pipeline_run_log ORDER BY start_time DESC LIMIT 30",
                      "pipeline_run_log")
    if runs is not None:
        if runs.empty:
            st.info("No runs are logged yet. Trigger the DAG in Airflow; each finished run "
                    "adds one row to pipeline_run_log.")
        else:
            ok = (runs["status"] == "success").mean() * 100
            if (runs["status"] == "partial").any():
                st.caption("'partial' = the run finished but at least one source failed (see failed_task).")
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
            question("Is the pipeline getting slower?", "Duration of each run in minutes.")
            st.plotly_chart(fig, width="stretch")
 
            question("Did every scraped row reach the warehouse?",
                     "Scraped = read from the websites, rejected = removed by cleaning, loaded = stored in MySQL.")
            m = r.melt(id_vars="start_time",
                       value_vars=["rows_scraped", "rows_loaded", "rows_rejected"],
                       var_name="Metric", value_name="Rows")
            fig = px.bar(m, x="start_time", y="Rows", color="Metric", barmode="group",
                         color_discrete_sequence=[NAVY, TEAL, ORANGE],
                         labels={"start_time": "Run start"})
            fig.update_layout(height=340, margin=dict(t=10))
            st.plotly_chart(fig, width="stretch")
 
            st.subheader("Last 30 runs")
            st.dataframe(runs.drop(columns=["created_at"], errors="ignore"),
                         width="stretch", hide_index=True)
 
    question("Is the data trustworthy?", "Automatic quality checks of the latest run. A FAIL stops the run.")
    q = safe_query("""
        SELECT q.run_date, s.name AS source, q.check_name, q.status, q.details
        FROM etl_quality_log q LEFT JOIN sources s ON s.source_id = q.source_id
        WHERE q.run_date = (SELECT MAX(run_date) FROM etl_quality_log)
        ORDER BY q.log_id DESC LIMIT 60
    """, "etl_quality_log")
    if q is not None:
        if q.empty:
            st.info("No quality checks are logged yet.")
        else:
            st.dataframe(q, width="stretch", hide_index=True)
 
 
# ================================================================ SOURCES
MODES = {"Automatic (structured data / JSON-LD)": "auto",
         "books.toscrape.com layout": "books_toscrape",
         "Custom CSS selectors": "auto"}
RENDER_MODES = {"Plain HTTP (fast, no JavaScript)": "http",
                "Real browser (JavaScript / login)": "browser"}
PRICE_FORMAT_CHOICES = {"Automatic (understands both)": "auto",
                        "1,200.50  (US / UK style)": "us",
                        "1.200,50  (European style)": "eu"}
SELECTOR_HELP = {"product_link": "Links to the product pages on the listing page, e.g. article.product h2 a",
                 "next_page": "The 'next page' link (optional; rel=next is used if empty)",
                 "name": "Product name on the product page, e.g. h1",
                 "price": "Price text, e.g. span.price",
                 "rating": "Rating (optional). Use selector@attribute to read an attribute",
                 "availability": "Stock text (optional)",
                 "category": "Category text (optional; the label above is used if empty)"}
 
 
def can_edit():
    """If DASHBOARD_PASSWORD is set in .env, adding/running sources needs it."""
    pwd = os.getenv("DASHBOARD_PASSWORD")
    if not pwd or st.session_state.get("auth"):
        return True
    st.info("Enter the dashboard password to add, switch or run sources.")
    entered = st.text_input("Password", type="password")
    if entered and hmac.compare_digest(entered, pwd):
        st.session_state["auth"] = True
        st.rerun()
    elif entered:
        st.error("Wrong password.")
    return False
 
 
def build_config(mode, selectors, currency, max_pages, browser=None):
    """browser: dict with render, wait_selector, scroll, price_format, session_file and the login fields."""
    cfg = {"preset": MODES[mode], "max_pages": int(max_pages)}
    b = browser or {}
    cfg["render"] = RENDER_MODES.get(b.get("render"), "http")
    cfg["price_format"] = PRICE_FORMAT_CHOICES.get(b.get("price_format"), "auto")
    if b.get("wait_selector", "").strip():
        cfg["wait_selector"] = b["wait_selector"].strip()
    if int(b.get("scroll") or 0):
        cfg["scroll"] = int(b["scroll"])
    if b.get("session_file", "").strip():
        cfg["session_file"] = b["session_file"].strip()
    login = {k: b.get(k, "").strip() for k in ("login_url", "username_selector", "password_selector",
                                                 "submit_selector", "success_selector",
                                                 "username_env", "password_env")}
    if any(login.values()):
        cfg["auth"] = {k: v for k, v in login.items() if v}
    chosen = {k: v.strip() for k, v in selectors.items() if v and v.strip()}
    if chosen:
        cfg["selectors"] = chosen
    if currency.strip():
        cfg["default_currency"] = currency.strip().upper()
    return cfg
 
 
def edit_source_form(r, engine):
    """Edit one saved source. Settings that are not shown here (login, session file ...) are kept as they are."""
    cfg = dict(r["config"] or {})
    sel = dict(cfg.get("selectors") or {})
    sid = r["source_id"]
    render_labels = list(RENDER_MODES)
    cur_render = next((k for k, v in RENDER_MODES.items() if v == cfg.get("render", "http")), render_labels[0])
    mode_labels = list(MODES)
    if sel:
        cur_mode = "Custom CSS selectors"
    else:
        cur_mode = next((k for k, v in MODES.items() if v == cfg.get("preset", "auto")), mode_labels[0])
    with st.form(f"edit_form_{sid}"):
        st.markdown(f"**Edit source #{sid}**")
        name = st.text_input("Name", value=r["name"])
        url = st.text_input("Category / listing page URL", value=r["start_url"])
        label = st.text_input("Category label (optional)", value=r["category_name"] or "")
        mode = st.selectbox("How should the pages be read?", mode_labels, index=mode_labels.index(cur_mode))
        render = st.selectbox("How should the pages be loaded?", render_labels, index=render_labels.index(cur_render))
        with st.expander("Advanced: CSS selectors, currency, pages"):
            selectors = {k: st.text_input(k, value=sel.get(k, ""), help=SELECTOR_HELP[k], key=f"esel_{sid}_{k}")
                         for k in SELECTOR_KEYS}
            currency = st.text_input("Currency if the page shows none (3 letters)", value=cfg.get("default_currency", ""))
            max_pages = st.number_input("Max listing pages", 1, 200, int(cfg.get("max_pages", 20)))
        max_products = st.number_input("Max products per run", 1, 5000, int(r["max_products"] or 100))
        save_col, cancel_col = st.columns(2)
        save = save_col.form_submit_button("Save changes")
        cancel = cancel_col.form_submit_button("Cancel")
    if cancel:
        st.session_state.pop(f"editing_{sid}", None)
        st.rerun()
    if save:
        try:
            new_cfg = {k: v for k, v in cfg.items() if k not in ("selectors", "default_currency")}   # keep login, session, wait ...
            new_cfg["preset"] = MODES[mode]
            new_cfg["max_pages"] = int(max_pages)
            new_cfg["render"] = RENDER_MODES[render]
            chosen = {k: v.strip() for k, v in selectors.items() if v and v.strip()}
            if chosen:
                new_cfg["selectors"] = chosen
            if currency.strip():
                new_cfg["default_currency"] = currency.strip().upper()
            src_db.update_source(sid, name, url, label, new_cfg, max_products, engine=engine)
            st.session_state.pop(f"editing_{sid}", None)
            st.cache_data.clear()
            st.rerun()
        except (ValueError, PermissionError) as e:
            st.error(str(e))
        except Exception as e:
            st.error(f"Could not save: {str(e)[:200]}")
 
 
def sources_page():
    st.title("Sources")
    st.caption("Every active source is scraped again every day by the Airflow pipeline, so the price "
               "history of its products grows and the price-change charts work for it.")
    can_edit_flag = can_edit()
    quick_limit = st.sidebar.number_input("'Scrape now' reads at most (products)", 5, 1000, 20) if can_edit_flag else 20
    engine = get_engine()
    try:
        rows = src_db.list_sources(engine)
    except Exception as e:
        st.warning("Could not read the sources table. Apply sql/schema.sql (new database) or "
                   f"sql/migrate_add_sources.sql (existing database). Details: {str(e)[:200]}")
        return
 
    # ---- list of sources
    if rows:
        st.subheader("Saved sources")
        for r in rows:
            c1, c2, c3, c4 = st.columns([4, 2, 1, 2])
            c1.markdown(f"**{r['name']}**  \n`{r['start_url']}`")
            status = r["last_status"] or "not run yet"
            when = f" · {r['last_run_at']:%Y-%m-%d %H:%M}" if r["last_run_at"] is not None and not pd.isna(r["last_run_at"]) else ""
            c2.write(f"Last run: {status}{when}")
            if r["last_error"]:
                c2.caption(str(r["last_error"])[:160])
            if can_edit_flag:
                active = c3.toggle("Active", value=bool(r["is_active"]), key=f"act_{r['source_id']}")
                if active != bool(r["is_active"]):
                    src_db.set_active(r["source_id"], active, engine)
                    st.cache_data.clear()
                    st.rerun()
                if c4.button("Scrape now", key=f"run_{r['source_id']}"):
                    from etl.run_sources import run_one
                    with st.spinner(f"Scraping {r['name']} (about {quick_limit} products)..."):
                        try:
                            res = run_one(r, limit=quick_limit)
                            st.success(f"Loaded {res['rows_loaded']} products "
                                       f"({res['rows_rejected']} rejected).")
                            st.cache_data.clear()
                        except Exception as e:
                            st.error(f"Failed: {e}")
                b1, b2, _sp = st.columns([1, 1, 6])
                if b1.button("Edit", key=f"edit_{r['source_id']}"):
                    st.session_state[f"editing_{r['source_id']}"] = not st.session_state.get(f"editing_{r['source_id']}", False)
                    st.session_state.pop(f"deleting_{r['source_id']}", None)
                if b2.button("Delete", key=f"del_{r['source_id']}"):
                    st.session_state[f"deleting_{r['source_id']}"] = True
                    st.session_state.pop(f"editing_{r['source_id']}", None)
                if st.session_state.get(f"deleting_{r['source_id']}"):
                    st.warning(f"Delete **{r['name']}**? The source stops being scraped. Products and prices "
                               "already collected are kept.")
                    y, n, _sp2 = st.columns([1, 1, 6])
                    if y.button("Yes, delete", key=f"delyes_{r['source_id']}", type="primary"):
                        src_db.delete_source(r["source_id"], engine)
                        st.session_state.pop(f"deleting_{r['source_id']}", None)
                        st.cache_data.clear()
                        st.rerun()
                    if n.button("Cancel", key=f"delno_{r['source_id']}"):
                        st.session_state.pop(f"deleting_{r['source_id']}", None)
                        st.rerun()
                if st.session_state.get(f"editing_{r['source_id']}"):
                    edit_source_form(r, engine)
            else:
                c3.write("on" if r["is_active"] else "off")
            st.divider()
    else:
        st.info("No sources yet. The default books.toscrape.com source is created on the first pipeline run.")
 
    if not can_edit_flag:
        return
 
    # ---- add a source
    st.subheader("Add a website / category")
    st.caption("Paste the address of a page that LISTS products (a category page). "
               "Only pages that allow scraping in robots.txt are accepted. Websites that draw their products "
               "with JavaScript, or need a login, are read with the 'Real browser' option. "
               "Captchas are never solved automatically (see the note under 'Browser, login and numbers').")
    with st.form("add_source"):
        name = st.text_input("Name", placeholder="Example: Phones - MyShop")
        url = st.text_input("Category / listing page URL", placeholder="https://example.com/category/phones")
        label = st.text_input("Category label (optional)", help="Used when the product pages do not show a category.")
        mode = st.selectbox("How should the pages be read?", list(MODES))
        render = st.selectbox("How should the pages be loaded?", list(RENDER_MODES),
                              help="Choose 'Real browser' when the products only appear after JavaScript runs, "
                                   "or when the website needs a login.")
        with st.expander("Advanced: CSS selectors, currency, pages"):
            selectors = {k: st.text_input(k, help=SELECTOR_HELP[k], key=f"sel_{k}") for k in SELECTOR_KEYS}
            currency = st.text_input("Currency if the page shows none (3 letters, e.g. USD, EGP)")
            max_pages = st.number_input("Max listing pages", 1, 200, 20)
        with st.expander("Browser, login and numbers"):
            st.caption("The first three settings need 'Real browser'.")
            wait_selector = st.text_input("Wait for this element on the listing page (CSS, optional)",
                                          placeholder="a.product-card",
                                          help="The browser waits until it appears, so late-loading products are not missed.")
            scroll = st.number_input("Scroll down N times (infinite-scroll lists)", 0, 30, 0)
            session_file = st.text_input("Saved session file (optional)", placeholder="shop.json",
                                         help="Made with:  python -m scraper.save_session --url <login page> --name shop.json")
            st.markdown("**Login form** (optional, credentials are NOT typed here)")
            lc1, lc2 = st.columns(2)
            login_url = lc1.text_input("Login page URL", placeholder="https://shop.example.com/login")
            username_selector = lc2.text_input("Username field (CSS)", placeholder="input[name=email]")
            password_selector = lc1.text_input("Password field (CSS)", placeholder="input[type=password]")
            submit_selector = lc2.text_input("Submit button (CSS, optional)", placeholder="button[type=submit]")
            username_env = lc1.text_input("Username variable name", placeholder="SCRAPER_SHOP_USER",
                                          help="The value is read from this environment variable (put it in .env). Must start with SCRAPER_")
            password_env = lc2.text_input("Password variable name", placeholder="SCRAPER_SHOP_PASS")
            success_selector = st.text_input("Element that only appears after login (CSS, optional)")
            price_format = st.selectbox("How are numbers written on this website?", list(PRICE_FORMAT_CHOICES),
                                        help="Automatic reads 1.200,50 and 1,200.50. Choose a style only if the "
                                             "website writes prices like '1.200' (is it 1200 or 1.2?).")
            st.caption("**Captcha / bot checks:** the pipeline never solves them. If you may use the website, solve "
                       "the check yourself once with `scraper.save_session` and use the saved session file.")
        max_products = st.number_input("Max products per run", 1, 1000, 100)
        t, s_ = st.columns(2)
        test = t.form_submit_button("Test: read 3 products")
        save = s_.form_submit_button("Save source")
 
    if test or save:
        try:
            cfg = build_config(mode, selectors, currency, max_pages, browser=dict(
                render=render, wait_selector=wait_selector, scroll=scroll, session_file=session_file,
                price_format=price_format, login_url=login_url, username_selector=username_selector,
                password_selector=password_selector, submit_selector=submit_selector,
                success_selector=success_selector, username_env=username_env, password_env=password_env))
            if test:
                with st.spinner("Reading the page..."):
                    records, errors = preview_source(url, cfg, label or None, 3)
                st.success(f"Read {len(records)} product(s).")
                if records:
                    st.dataframe(pd.DataFrame(records), width="stretch", hide_index=True)
                for e in errors:
                    st.warning(f"{e['url']}: {e['error']}")
            else:
                sid = src_db.add_source(name, url, label, cfg, max_products, engine=engine)
                if not rows:                      # first source ever: keep the default books source next to it
                    src_db.ensure_default_source(engine)
                st.cache_data.clear()
                st.success(f"Saved (id {sid}). It will be scraped in the next daily run, or press 'Scrape now'.")
                st.rerun()
        except ChallengeDetected as e:
            st.warning(str(e))
        except (ValueError, PermissionError) as e:
            st.error(str(e))
        except Exception as e:
            st.error(f"Could not read this website: {str(e)[:200]}")
 
 
{"Overview": overview, "Sources": sources_page, "Pipeline Health": health}[page]()
 
