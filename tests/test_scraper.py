"""Scraper tests that need no internet: HTML parsing and the main() file naming/limit logic."""
import json
from datetime import date

import scraper.scrape_products as sp

PRODUCT_HTML = """
<html><body><ul class="breadcrumb"><li><a>Home</a></li><li><a>Books</a></li>
<li><a>Poetry</a></li><li class="active">A Light in the Attic</li></ul>
<h1>A Light in the Attic</h1><p class="price_color">£51.77</p>
<p class="instock availability"> In stock (22 available) </p>
<p class="star-rating Three"></p></body></html>"""

LIST_HTML = """<article class="product_pod"><h3><a href="a-light_1000/index.html">x</a></h3></article>
<article class="product_pod"><h3><a href="tipping_999/index.html">y</a></h3></article>"""


def test_scrape_product_keeps_raw_values(monkeypatch):
    monkeypatch.setattr(sp, "fetch", lambda url: PRODUCT_HTML)
    p = sp.scrape_product("https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html")
    assert p["product_name"] == "A Light in the Attic" and p["category"] == "Poetry"
    assert p["price"] == "£51.77" and p["rating"] == "Three"          # not cleaned: that is Member 3's job
    assert p["availability"] == "In stock (22 available)"
    assert set(p) == {"product_name", "category", "price", "rating", "availability",
                      "product_url", "scraped_at"}


def test_product_links_are_absolute(monkeypatch):
    monkeypatch.setattr(sp, "fetch", lambda url: LIST_HTML)
    links = sp.get_product_links(1)
    assert links == ["https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
                     .replace("a-light-in-the-attic_1000", "a-light_1000"),
                     "https://books.toscrape.com/catalogue/tipping_999/index.html"]


def _patch_site(monkeypatch, tmp_path):
    monkeypatch.setattr(sp, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(sp, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(sp, "DELAY", 0)
    monkeypatch.setattr(sp, "setup_logging", lambda: None)
    monkeypatch.setattr(sp, "get_product_links",
                        lambda page: [f"http://t/{page}-{i}" for i in range(20)] if page <= 3 else [])
    monkeypatch.setattr(sp, "scrape_product", lambda url: {"product_url": url})


def test_main_limit_and_dated_file_for_airflow(monkeypatch, tmp_path):
    _patch_site(monkeypatch, tmp_path)
    path = sp.main(limit=5, sample=False)                 # how the DAG calls it
    assert path.endswith(".json") and "sample" not in path and "products_" in path
    assert len(json.load(open(path))) == 5


def test_main_cli_limit_writes_sample(monkeypatch, tmp_path):
    _patch_site(monkeypatch, tmp_path)
    assert sp.main(limit=3).endswith("sample_products.json")


def test_main_scrapes_everything_without_limit(monkeypatch, tmp_path):
    _patch_site(monkeypatch, tmp_path)
    assert len(json.load(open(sp.main(limit=0, sample=False)))) == 60


def test_main_with_tag_writes_one_file_per_source(monkeypatch, tmp_path):
    _patch_site(monkeypatch, tmp_path)
    path = sp.main(limit=3, sample=False, tag="s2")
    assert path.endswith(f"products_s2_{date.today().isoformat()}.json")
