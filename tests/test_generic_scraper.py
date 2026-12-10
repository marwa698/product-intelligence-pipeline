"""Multi-source scraper: URL safety, robots.txt, JSON-LD / CSS extraction, pagination."""
import json
from datetime import date

import pytest

import scraper.generic_scraper as gs
from etl.clean import run_cleaning
from tests.site_fixture import start_site

CSS_CONFIG = {"selectors": {"product_link": "a.item", "name": "h1", "price": "span.price",
                            "availability": "span.stock"}}


@pytest.fixture()
def site(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")      # the fake shop is on localhost
    monkeypatch.setenv("SCRAPE_DELAY", "0")
    gs._robots_cache.clear()
    srv, base = start_site()
    yield base
    srv.shutdown()


# ---------------------------------------------------------------- URL safety
@pytest.mark.parametrize("url", ["ftp://example.com/x", "file:///etc/passwd", "http://user:pw@example.com/",
                                 "http://127.0.0.1/", "http://localhost/", "http://169.254.169.254/latest/",
                                 "http://10.0.0.5/", "http://example.com:8080/", "", "not a url"])
def test_unsafe_urls_are_refused(url, monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)
    with pytest.raises(ValueError):
        gs.validate_url(url)


def test_redirect_to_internal_address_is_refused(site, monkeypatch):
    # the shop redirects /private.html to the cloud-metadata address; allow localhost but not that
    monkeypatch.setattr(gs, "validate_url", lambda u: u if "169.254" not in u else (_ for _ in ()).throw(ValueError("internal")))
    with pytest.raises(ValueError):
        gs.fetch_html(site + "/private.html")


# ---------------------------------------------------------------- robots.txt
def test_robots_txt_disallow_is_respected(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")
    gs._robots_cache.clear()
    srv, base = start_site(robots="User-agent: *\nDisallow: /shop/\n")
    try:
        assert gs.robots_allowed(base + "/p/1") is True
        with pytest.raises(PermissionError):
            gs.fetch_html(base + "/shop/index.html")
    finally:
        srv.shutdown()


def test_missing_robots_txt_means_allowed(site):
    assert gs.robots_allowed(site + "/shop/index.html") is True


# ---------------------------------------------------------------- scraping
def test_scrape_with_pagination_jsonld_and_css(site):
    records, errors = gs.scrape_products(site + "/shop/index.html", CSS_CONFIG, category_name="Home", max_products=10)
    by_name = {r["product_name"]: r for r in records}
    # product 1 = JSON-LD, product 2 = CSS selectors, product 3 (page 2) has no price
    assert set(by_name) == {"Alpha Lamp", "Beta Chair"}
    assert len(errors) == 1 and errors[0]["url"].endswith("/p/3")
    assert by_name["Alpha Lamp"]["price"] == "$12.50" and by_name["Alpha Lamp"]["category"] == "Lighting"
    assert by_name["Alpha Lamp"]["rating"] == "4" and by_name["Alpha Lamp"]["availability"] == "In stock"
    assert by_name["Beta Chair"]["price"] == "EGP 1,200.00"
    assert by_name["Beta Chair"]["category"] == "Home"            # fallback to the label given by the user
    assert all(r["product_url"].startswith(site) for r in records)   # external links were not followed


def test_max_products_is_respected(site):
    records, _ = gs.scrape_products(site + "/shop/index.html", CSS_CONFIG, max_products=1)
    assert len(records) == 1


def test_product_links_from_jsonld_itemlist_need_no_selectors(site):
    records, _ = gs.scrape_products(site + "/itemlist.html", {}, max_products=5)
    assert [r["product_name"] for r in records] == ["Alpha Lamp"]


def test_page_without_products_gives_a_helpful_error(site):
    with pytest.raises(ValueError, match="CSS selector"):
        gs.scrape_products(site + "/empty.html", {}, max_products=5)


def test_default_currency_is_added_when_the_page_has_none():
    cfg = gs.resolve_config({"default_currency": "sar", "selectors": {"name": "h1", "price": "b"}})
    rec = gs.extract_product("<h1>Tea</h1><b>19.90</b>", "http://x/p", cfg)
    assert rec["price"] == "SAR 19.90"


def test_invalid_config_is_rejected():
    with pytest.raises(ValueError):
        gs.resolve_config({"selectors": {"name": "h1[["}})
    with pytest.raises(ValueError):
        gs.resolve_config({"selectors": {"bogus": "h1"}})
    with pytest.raises(ValueError):
        gs.resolve_config({"default_currency": "DOLLARS"})
    with pytest.raises(ValueError):
        gs.resolve_config({"preset": "nope"})


def test_books_preset_extracts_like_the_original_scraper():
    html = """<ul class="breadcrumb"><li><a>Home</a></li><li><a>Books</a></li><li><a>Poetry</a></li><li class="active">A Light</li></ul>
    <h1>A Light in the Attic</h1><p class="price_color">£51.77</p><p class="star-rating Three"></p>
    <p class="instock availability"> In stock (22 available) </p>"""
    rec = gs.extract_product(html, "http://b/p", gs.resolve_config({"preset": "books_toscrape"}))
    assert (rec["product_name"], rec["category"], rec["price"], rec["rating"]) == ("A Light in the Attic", "Poetry", "£51.77", "Three")


# ---------------------------------------------------------------- raw file -> existing cleaning
def test_scrape_source_writes_raw_json_that_the_cleaner_accepts(site, tmp_path, monkeypatch):
    monkeypatch.setattr(gs, "RAW_DIR", tmp_path / "raw")
    monkeypatch.chdir(tmp_path)
    source = {"source_id": 7, "name": "Fake shop", "start_url": site + "/shop/index.html",
              "category_name": "Home", "config": CSS_CONFIG, "max_products": 10}
    path = gs.scrape_source(source, tag="s7")
    assert path.endswith(f"products_s7_{date.today()}.json")
    raw = json.load(open(path, encoding="utf-8"))
    assert set(raw[0]) == {"product_name", "category", "price", "rating", "availability", "product_url", "scraped_at"}
    clean_path, rejected_path = run_cleaning(path, tag="s7")
    assert "clean_s7_" in clean_path and "rejected_s7_" in rejected_path
    import pandas as pd
    df = pd.read_csv(clean_path)
    assert sorted(df["currency"]) == ["EGP", "USD"] and sorted(df["price"]) == [12.5, 1200.0]


def test_scrape_source_fails_loudly_when_nothing_is_found(site, tmp_path, monkeypatch):
    monkeypatch.setattr(gs, "RAW_DIR", tmp_path / "raw")
    source = {"source_id": 8, "name": "No prices", "start_url": site + "/shop/page2.html",
              "category_name": None, "config": CSS_CONFIG, "max_products": 10}
    with pytest.raises(ValueError, match="Nothing could be scraped"):
        gs.scrape_source(source, tag="s8")


def test_default_books_source_uses_the_proven_full_catalogue_scraper(monkeypatch):
    calls = {}
    monkeypatch.setattr(gs.legacy, "main", lambda **kw: calls.update(kw) or "raw.json")
    default = {"source_id": 1, "name": "Books", "start_url": gs.DEFAULT_BOOKS_URL,
               "config": '{"preset": "books_toscrape"}', "max_products": 1000}
    assert gs.scrape_source(default, tag="s1") == "raw.json"
    assert calls == {"limit": None, "sample": False, "tag": "s1"}          # 1000 = everything
    calls.clear()
    gs.scrape_source(default, limit=20, tag="s1")                          # SCRAPE_LIMIT for quick runs
    assert calls["limit"] == 20


def test_other_books_toscrape_pages_use_the_generic_scraper(monkeypatch):
    other = {"start_url": "https://books.toscrape.com/catalogue/category/books/poetry_23/index.html",
             "config": {"preset": "books_toscrape"}}
    assert gs.is_default_books_source(other) is False
