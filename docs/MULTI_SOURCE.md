# Multi-source scraping: add any website from the dashboard

## What it does

Before, the pipeline scraped one fixed website. Now the websites to scrape are rows in the `sources` table.
You add them from the dashboard (page **Sources**), and the Airflow DAG scrapes **every active source every day**.
Because the same product is scraped again each day, it gets one `price_history` row per day, so price changes,
new/removed products and category changes work for every source.

```
Dashboard "Sources" page ──save──▶ sources table ──read every day──▶ Airflow DAG
                                                                       │ scrape  (all active sources)
                                                                       ▼
                         validate ▶ clean ▶ dedup ▶ load      one task instance PER SOURCE (task mapping)
                                                                       ▼
                                           run_analysis ▶ quality_check ▶ pipeline_run_log
```

* `scrape` (one task) scrapes the sources one after the other (polite, 1 s between requests) and passes the list of raw
  files on. A source that fails is recorded (`sources.last_status = failed`) and the others continue.
* `validate`, `clean`, `dedup`, `load` run once per source (Airflow *dynamic task mapping*): in the Airflow UI you see
  one instance per source, and one failing source does not stop the rest.
* `load` only deactivates products of **its own** source (`products.source_id`), so a failure or a change in one website
  never marks another website's products as removed.
* The run is logged as `success` (all sources fine), `partial` (finished, but at least one source failed) or `failed`.

## Add a source (dashboard)

1. Open the dashboard, page **Sources**, section *Add a website / category*.
2. **URL**: a page that *lists* products, for example a category page: `https://shop.example.com/category/phones`.
3. **How should the pages be read?**
   * *Automatic (structured data / JSON-LD)*: works on many shops with no setup, because the product pages carry
     schema.org `Product` data (name, price, currency, availability, rating) and the category page carries an
     `ItemList` (or you give the product-link selector).
   * *books.toscrape.com layout*: ready-made selectors for that website (any of its category pages works).
   * *Custom CSS selectors*: open **Advanced** and fill the selectors.
4. Press **Test: read 3 products**. You see exactly what would be stored (and which products could not be read).
5. Press **Save source**. It is scraped in the next daily run, or press **Scrape now** (reads at most the number set in
   the sidebar, 20 by default, so the page does not wait for a full scrape).

### CSS selectors

| Field | Meaning | Example |
|---|---|---|
| `product_link` | the links to product pages on the listing page | `article.product h2 a` |
| `next_page` | the "next page" link (optional; `rel="next"` is used if empty) | `li.next a` |
| `name` | product name on the product page | `h1` |
| `price` | price text | `span.price` |
| `rating` | rating (optional) | `p.star-rating@class` |
| `availability` | stock text (optional) | `p.availability` |
| `category` | category text (optional) | `ul.breadcrumb li:nth-last-child(2) a` |

`selector@attribute` reads an attribute instead of the text (for `class` the last class name is used).
Selectors you give **win over** JSON-LD data. *Currency if the page shows none* (for example `EGP`) is added to prices
that have no symbol or code.

## What is stored

Every source produces the same raw columns as before (see the Data Contract), so cleaning, dedup, loading, the views,
the API and the dashboard are shared. Prices can be written with a symbol (`$12.50`) or one of the supported 3-letter
codes (`EGP 1,200.00`); an unknown currency is **rejected, not guessed**.

## JavaScript websites, logins and captchas (browser mode)

Choose **How should the pages be loaded? → Real browser (JavaScript / login)** on the Sources page (or
`"render": "browser"` in the source config). The pipeline then opens every page in a headless Chromium
(Playwright), so products that a website draws with JavaScript are in the HTML we read. Everything after
the scrape (clean, dedup, load, views, dashboard) is the same.

| Setting (config key) | What it does |
|---|---|
| `render` = `"browser"` | read pages with a real browser instead of plain HTTP |
| `wait_selector` | wait until this element is on the listing page (products that load late) |
| `scroll` | scroll down N times (infinite-scroll lists, max 30) |
| `auth` | login form: `login_url`, `username_selector`, `password_selector`, optional `submit_selector` / `success_selector`, and `username_env` / `password_env` |
| `session_file` | a saved browser session (cookies) in `data/sessions/`, made with `scraper.save_session` |
| `price_format` | `auto` (default), `us` (1,200.50) or `eu` (1.200,50) |

**Login.** The password is never stored in the database or typed on the dashboard. You write the *names* of two
environment variables (they must start with `SCRAPER_`, e.g. `SCRAPER_SHOP_USER`, `SCRAPER_SHOP_PASS`), and put
their values in `.env`; then `docker compose up -d`. The login page must be on the same website as the source.
Use it only with an account you are allowed to use for this purpose, on a website whose terms allow it.

**Captcha, 2-factor and other bot checks.** The pipeline **does not solve or bypass them**. When a captcha is
detected the source fails with a clear message. If you are allowed to use the website, do the check yourself once:

```bash
python -m scraper.save_session --url https://shop.example.com/login --name shop.json
```

A browser window opens, you log in / solve the check as a normal visitor, press Enter in the terminal, and the cookies
are saved to `data/sessions/shop.json` (treat that file like a password; it is in `.gitignore`). Put `shop.json` as
*Saved session file* on the source. Sessions expire after days or weeks: when the source starts failing, repeat it.
It needs a screen, so run it on your own computer and copy the file to the server's `data/sessions/` folder.

**Safety in browser mode** (same rules as before, applied to *every* request the browser makes): public http/https
addresses only, no private/internal addresses, `robots.txt` checked before each page, 1 s delay, images/video/fonts
not downloaded, 5 MB page limit. Playwright is optional: sources that use plain HTTP do not need it.

## Number formats (`1.200,50` and `1,200.50`)

Prices are read by `etl/price.py`. Automatic mode understands: `£51.77`, `EGP 1,200.50`, `1.200,50 €`,
`1 200,50` (space), `1'200.50` (Swiss), `12,50`. The last separator is the decimal one when both appear; the same
separator repeated is a thousands separator; one separator with 1-2 digits after it is a decimal.
The only ambiguous case is a single separator followed by **exactly 3 digits** (`1.200` / `1,200`): it is read as
thousands (= 1200), except for `0.500` and the 3-decimal currencies (KWD, BHD, OMR, JOD). If a website means
something else, set *How are numbers written on this website?* on the source to `us` or `eu`.

## Safety and ethics (enforced in code, tested)

* Only `http` / `https` on ports 80 / 443; no user name/password in the URL.
* Private, loopback and link-local addresses are refused (so the form cannot be used to reach internal services such
  as the database or cloud metadata). Redirects are re-checked at every step.
* `robots.txt` is checked before a website is used: 404 means allowed, 5xx or an unreachable robots.txt means refused,
  `Disallow` rules for our User-Agent are respected.
* Only links on the **same website** as the start URL are followed; 1 s delay, 3 retries, 5 MB page limit,
  at most `max_products` products and `max_pages` listing pages per run.
* Set `DASHBOARD_PASSWORD` in `.env` so only you can add, switch or run sources.
* Please scrape only websites whose terms allow it. Large marketplaces usually forbid it and block bots.

## Limits (be honest about these in the presentation)

* **JavaScript and login pages need the "Real browser" option** (see above): slower (about 2-5 s per page) and
  heavier on RAM (Chromium), so use plain HTTP when the products are already in the HTML.
* **Captchas are never solved.** A website that shows one on every visit can only be read through a session you saved
  yourself, and only for as long as that session lives. Sites with strict bot protection may still block the browser.
* A site without JSON-LD needs CSS selectors; the dashboard cannot guess them.
* If a page shows no stock information the product is stored as *In stock (assumed)*.
* A fractional rating (4.4) is rounded to a whole number 1-5, because the schema stores an integer.
* The SQL views compare the **latest snapshot date** with the previous one for all products. A source that was not
  scraped on the latest date (for example it failed that day) will show its products as "removed" for that day.
  The dashboard filter by source and the `?source_id=` API parameter show one source at a time.
* The Overview never mixes currencies in one chart: if sources use different currencies you pick one.
* The address is checked before each request but not pinned, so DNS-rebinding tricks are not fully prevented; do not expose the
  dashboard to people you do not trust without `DASHBOARD_PASSWORD`.

## Run without Airflow

```bash
python -m etl.run_sources                 # every active source
python -m etl.run_sources --source-id 3   # one source
python -m etl.run_sources --limit 20      # at most 20 products per source (quick test)
```

## Upgrading an existing database

A database created before this feature has no `sources` table. Run (in this order):

```bash
docker compose exec -T warehouse-db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" products_db' < sql/migrate_add_sources.sql
docker compose exec -T warehouse-db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" products_db' < sql/views.sql
```

The migration is safe to run twice. It attaches all existing products to the default books.toscrape.com source.
