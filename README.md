# Web-to-Warehouse Product Intelligence Pipeline

DEPI Data Engineering track - graduation project.

An automated pipeline that scrapes product data from permitted public websites
(books.toscrape.com by default, **any other shop or category you add from the dashboard**), cleans and validates it, detects duplicates, compares it with an
internal catalogue, loads it into a MySQL warehouse as a **daily snapshot**, and answers the
question raw scraping cannot: **what changed since the last run?** (price changes, new products,
removed products, category changes). Apache Airflow runs everything every day inside Docker,
a Streamlit dashboard and a FastAPI service present the results, and Telegram alerts tell the
team when something fails or a price moves sharply.

![System architecture](docs/system_architecture.png)

![Daily pipeline](docs/daily_data_pipeline.png)

![Cloud deployment (planned)](docs/cloud_deployment_architecture.png)

## Features

| Area | What it does |
|---|---|
| Ingestion | 50 list pages + every product page, 1 s delay, identifiable User-Agent, 3 retries, log file, `--retry-failed` recovery mode |
| Multi-source | add any website/category on the dashboard **Sources** page (JSON-LD or CSS selectors); every active source is scraped again every day; robots.txt and private-address checks built in (see [docs/MULTI_SOURCE.md](docs/MULTI_SOURCE.md)) |
| JavaScript / login | **Real browser mode** (Playwright + Chromium) for websites that draw products with JavaScript or need a login (credentials from environment variables, or a saved session). Captchas are detected, never bypassed |
| Number formats | prices such as `£51.77`, `EGP 1,200.50` and `1.200,50 €` (European) are all read correctly (`etl/price.py`) |
| Cleaning | trims names, price text to number + currency code, rating words to 1-5, availability to two values, rejected rows saved with a `reject_reason` |
| Deduplication | exact duplicates removed by URL; near-duplicate names (>= 90 %) reported for review, never deleted; comparison with the internal catalogue |
| Loading | staging table, upsert into `products`, one row per product per day in `price_history`, missing products marked inactive, all idempotent |
| Analysis | SQL views using `LAG` and CTEs: `v_price_changes`, `v_new_products`, `v_removed_products`, `v_category_changes`, `v_category_stats` |
| Quality | 6 checks (row count, nulls, negative prices, rating range, duplicates, rejected ratio) written to a log file and `etl_quality_log`; a FAIL fails the Airflow task |
| Orchestration | Airflow DAG with 7 steps (validate/clean/dedup/load run once per source), runs by itself every day, 3 retries, failure callback |
| Monitoring | `pipeline_run_log` table (one row per run: success, partial or failed) shown on the dashboard's Pipeline Health page; each source also keeps its last status |
| Alerts | Telegram message when a task fails after its retries, and when a price moves by 20 % or more (configurable) |
| Presentation | Streamlit dashboard (Overview with source filter, Sources, Pipeline Health) and a REST API with Swagger |
| Quality engineering | 144 pytest tests (incl. a real headless browser), run on every pull request by GitHub Actions |

## Project structure

```
scraper/scrape_products.py      Member 1  scraper for books.toscrape.com (full catalogue)
scraper/generic_scraper.py      Member 1  scraper for any saved source (JSON-LD / CSS selectors, safety checks)
scraper/browser.py              Member 1  Playwright browser mode: JavaScript, login, session, captcha detection
scraper/save_session.py         Member 1  save a logged-in browser session (you solve any captcha yourself)
etl/price.py                    Member 3  price text to number (1,200.50 and 1.200,50)
dashboard/app.py                Member 1  Streamlit dashboard (Overview + Sources + Pipeline Health)
sql/schema.sql                  Member 2  7 tables (incl. sources)
sql/seed_sources.sql            Member 2  default source (books.toscrape.com)
sql/migrate_add_sources.sql     Member 2  upgrades a database created before the multi-source feature
sql/views.sql                   Member 2  5 analysis views
sql/seed_internal_catalog.sql   Member 2  internal catalogue sample
sql/test_data.sql               Member 2  two-day test data (one example of each change)
sql/demo_second_snapshot.sql    Member 2  creates a second snapshot from real data (demo only)
sql/analysis_queries.sql        Member 2  the analytical questions
etl/clean.py                    Member 3  validation + cleaning
etl/quality_checks.py           Member 3  data-quality checks
etl/db.py, dedup.py, load.py    Member 4  connection, duplicates, loading
etl/run_etl.py                  Member 4  runs the whole ETL locally without Airflow
etl/sources.py, run_sources.py  Member 4  saved sources (add/list/switch) and a no-Airflow runner for them
api/main.py                     Member 4  REST API
dags/product_pipeline.py        Member 5  Airflow DAG
etl/alerts.py, etl/run_log.py   Member 5  Telegram alerts, run log
docker-compose.yaml             Member 5  Airflow + MySQL environment
Dockerfile, requirements-airflow.txt  Member 5  Airflow image with the libraries installed once
.github/workflows/ci.yml        Member 5  CI
tests/                          pytest suite
docs/                           ERD, architecture, screenshots, project documentation
```

## Quick start (Docker, recommended)

Requirements: Docker Desktop.

1. Clone and enter the repo, then create your settings file:
   ```bash
   cp .env.example .env
   ```
2. Edit `.env`: set `DB_PASSWORD`, `DB_ROOT_PASSWORD` and `FERNET_KEY`
   (generate the key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
   For a fast first run set `SCRAPE_LIMIT=20` (the full scrape of 1,000 books takes about 35 minutes).
3. Build the Airflow image once (installs the libraries **and Chromium for browser mode**; the first build takes a few minutes longer) and start everything:
   ```bash
   docker compose build
   docker compose up -d
   ```
   Only run `docker compose build` again if `requirements-airflow.txt` changes.
4. Open Airflow at http://localhost:8080 (user `airflow`, password `airflow`). The DAG
   `product_intelligence_pipeline` is **not paused**, so it runs by itself on its schedule
   (`PIPELINE_SCHEDULE`, default every day at 00:00 UTC). Press **Trigger** to run it now.
5. The warehouse database is available on `localhost:3307` (user and password from `.env`).

> The SQL files in `sql/` run automatically the first time the MySQL volume is created.
> If you already have a database from an older version (before the `sources` table existed) and want to keep
> its data, run `sql/migrate_add_sources.sql` and then `sql/views.sql` on it (commands are at the top of the
> migration file). To start from zero instead: `docker compose down -v && docker compose up -d`.

## Fully automatic, every day

* The DAG is created un-paused and scheduled with `PIPELINE_SCHEDULE` (default `@daily`; a cron string such as
  `0 3 * * *` also works). Missed days are **not** back-filled (`catchup=False`): the website shows only today's
  prices, so Airflow has to be running every day to build the history.
* So Airflow must stay up 24/7: run `docker compose up -d` on a machine that is always on (a small server or VM).
  A laptop that sleeps or is switched off simply skips those days.
* Failures are retried 3 times; after that a Telegram alert is sent and the run is recorded in `pipeline_run_log`.

## Add any website from the dashboard

Open the dashboard, page **Sources**: paste the address of a page that lists products (a category page), choose how to
read it (automatic JSON-LD, the books.toscrape layout, or your own CSS selectors), press **Test** to see 3 products,
then **Save**. From the next daily run the pipeline scrapes that source too (or press **Scrape now**).
Details, limits and safety rules: [docs/MULTI_SOURCE.md](docs/MULTI_SOURCE.md).

## Cloud deployment

The whole stack (Airflow, MySQL, dashboard, API, optional HTTPS) runs on one Azure Ubuntu VM with Docker Compose:
see [docs/DEPLOY_AZURE.md](docs/DEPLOY_AZURE.md).

## Websites that need JavaScript or a login

On the **Sources** page choose *Real browser (JavaScript / login)*. For a login, write the names of two
environment variables (`SCRAPER_...`) and put their values in `.env`. If a website shows a captcha, the pipeline stops
with a clear message and **never tries to bypass it**; solve it yourself once with
`python -m scraper.save_session --url <login page> --name shop.json` and use the saved session. Outside Docker run
`pip install -r requirements.txt && playwright install chromium` first. Details: [docs/MULTI_SOURCE.md](docs/MULTI_SOURCE.md).

## Run the ETL without Airflow (no 35-minute scrape)

The repo contains a full 1,000-product snapshot, so you can test everything quickly:

```bash
python -m venv venv && source venv/bin/activate     # Windows: venv\Scripts\activate
pip install -r requirements.txt
docker compose up -d warehouse-db                    # only the database
python -m etl.run_etl data/raw/products_2026-10-15.json
```

To see price/new/removed/category changes you need two snapshots. Either trigger the DAG on two
different days, or create a demo second day:

```bash
docker compose exec -T warehouse-db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" < /dev/stdin' < sql/demo_second_snapshot.sql
```
(demo only: do not run it on real data).

## Dashboard

```bash
streamlit run dashboard/app.py          # http://localhost:8501
```
* **Overview**: price distribution by category, biggest price changes, new/removed per run, category changes
  (use the sidebar **Source** filter when you have more than one source).
* **Sources**: add / test / switch on-off / "Scrape now" for websites. Set `DASHBOARD_PASSWORD` in `.env` to protect it.
* **Pipeline Health**: last 30 runs (duration, status, rows scraped/loaded/rejected) and the latest quality checks.

The dashboard reads `DB_HOST`, `DB_PORT` (3307 for Docker), `DB_NAME`, `DB_USER`, `DB_PASSWORD` from `.env`.

## REST API

```bash
uvicorn api.main:app --reload           # http://localhost:8000/docs  (Swagger)
```
`GET /products/latest`, `/products/price-changes`, `/products/new`, `/products/removed` (all accept `?source_id=`),
`/sources`, `/health`.

## Tests

```bash
pytest tests/ -v
```
Database tests run on a throw-away database called `<DB_NAME>_test` that they create and drop,
so your real data is never touched. If no MySQL server is reachable those tests are skipped.

## Data contract

Raw JSON (`data/raw/products_DATE.json`): `product_name, category, price ("£51.77"), rating ("Three"),
availability, product_url, scraped_at` - values exactly as on the site.
Clean CSV: `product_name, category, price (number), currency (GBP), rating (1-5), availability
("In stock"/"Out of stock"), product_url (unique key), scraped_at`.
Other websites use the same raw columns; their price may be written with a symbol or a 3-letter code
(`"$12.50"`, `"EGP 1,200.00"`, European style `"1.200,50 €"`). Each product also belongs to a source (`products.source_id`).
Handoff functions: `scraper.scrape_products.main`, `etl.clean.validate_raw / run_cleaning`,
`etl.dedup.run_dedup`, `etl.load.run_load`, `etl.quality_checks.run_quality_checks`, `etl.db.get_engine`.

## Data-quality decisions

* Rows without `product_url`, `product_name` or a valid price > 0 are rejected (saved in `data/rejected/` with the reason).
* A price whose currency cannot be detected is rejected (we do not guess).
* A missing rating is kept as NULL; a rating outside 1-5 is rejected; a missing category becomes `Unknown`.
* Availability is `In stock` if the text contains "in stock", otherwise `Out of stock`.

## Ethical scraping

For every saved source the scraper also: checks `robots.txt` before using a website (404 = allowed, 5xx or unreachable =
refused), accepts only public `http/https` addresses (private/internal addresses and credentials in URLs are refused,
redirects are re-checked), follows only links on the same website, and limits page size and products per run.

`robots.txt` of books.toscrape.com returns 404 (no restrictions), see [docs/robots_note.md](docs/robots_note.md).
The scraper waits 1 second between requests, sends an identifiable User-Agent, needs no login and collects no personal data.
The site states that its prices and ratings are random, so the project demonstrates the engineering, not real market prices.

## Team

| Member | Role |
|---|---|
| Marwa Yosry (Team Leader) | Scraper, dashboard, Pipeline Health page, repository governance |
| Gany Mohamed | Database design, SQL views and analysis, ERD |
| Ayat Abdelaziz | Validation, cleaning, data-quality checks, cleaning tests |
| Carol Kitchener | Deduplication, catalogue comparison, idempotent loading, REST API |
| Engy Ashraf | Docker, Airflow DAG, alerts, CI, integration |

## Future improvements

A star-schema layer, price anomaly detection (IQR / z-score), a "Run now" button that triggers Airflow, a published live dashboard.
