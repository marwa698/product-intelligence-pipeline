"""Browser mode (Playwright): JavaScript pages, login, captcha detection, request safety.

These tests start a real headless Chromium. They are skipped when Playwright / Chromium is not
installed (pip install playwright && playwright install chromium)."""
import pytest

import scraper.generic_scraper as gs
from tests.site_fixture import PASSWORD, USER, start_site

pw = pytest.importorskip("playwright.sync_api")


def _chromium_available():
    try:
        with pw.sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _chromium_available(), reason="Chromium for Playwright is not installed")

JS_CFG = {"render": "browser", "wait_selector": "a.item",
          "selectors": {"product_link": "a.item", "name": "#n", "price": "span.price"}}


@pytest.fixture()
def site(monkeypatch):
    monkeypatch.setenv("ALLOW_PRIVATE_URLS", "1")
    monkeypatch.setenv("SCRAPE_DELAY", "0")
    gs._robots_cache.clear()
    srv, base = start_site()
    yield base
    srv.shutdown()


# ---------------------------------------------------------------- JavaScript
def test_plain_http_cannot_see_javascript_products_but_the_browser_can(site):
    http_cfg = {"selectors": JS_CFG["selectors"]}
    with pytest.raises(ValueError, match="Real browser"):             # helpful hint in the error
        gs.scrape_products(site + "/js/index.html", http_cfg)
    records, errors = gs.scrape_products(site + "/js/index.html", JS_CFG, max_products=5)
    assert errors == []
    assert {r["product_name"] for r in records} == {"Nile Lamp", "Delta Chair"}


def test_european_prices_from_a_js_site_are_stored_correctly(site, tmp_path, monkeypatch):
    from etl.clean import run_cleaning
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(gs, "RAW_DIR", tmp_path / "raw")
    src = {"source_id": 7, "name": "js shop", "start_url": site + "/js/index.html", "max_products": 5,
           "config": JS_CFG}
    raw = gs.scrape_source(src, tag="s7")
    clean_path, _ = run_cleaning(raw, tag="s7")
    import pandas as pd
    df = pd.read_csv(clean_path).set_index("product_name")
    assert df.loc["Nile Lamp", "price"] == 1200.50 and df.loc["Nile Lamp", "currency"] == "EGP"
    assert df.loc["Delta Chair", "price"] == 12.50 and df.loc["Delta Chair", "currency"] == "EUR"


# ---------------------------------------------------------------- login
LOGIN = {"login_url": None, "username_selector": "input[name=email]", "password_selector": "input[type=password]",
         "submit_selector": "button[type=submit]", "username_env": "SCRAPER_TEST_USER",
         "password_env": "SCRAPER_TEST_PASS"}


def members_cfg(site):
    return {"render": "browser", "auth": dict(LOGIN, login_url=site + "/login"),
            "selectors": {"product_link": "a.item", "name": "h1", "price": "span.price"}}


def test_login_with_credentials_from_environment_variables(site, monkeypatch):
    monkeypatch.setenv("SCRAPER_TEST_USER", USER)
    monkeypatch.setenv("SCRAPER_TEST_PASS", PASSWORD)
    records, errors = gs.scrape_products(site + "/members/index.html", members_cfg(site), max_products=5)
    assert errors == [] and [r["product_name"] for r in records] == ["Members Only Watch"]


def test_without_login_the_members_area_is_not_readable(site):
    cfg = {"render": "browser", "selectors": members_cfg(site)["selectors"]}
    with pytest.raises(ValueError):
        gs.scrape_products(site + "/members/index.html", cfg)


def test_wrong_password_is_reported_without_leaking_it(site, monkeypatch):
    monkeypatch.setenv("SCRAPER_TEST_USER", USER)
    monkeypatch.setenv("SCRAPER_TEST_PASS", "wrong-password-123")
    with pytest.raises(PermissionError) as e:
        gs.scrape_products(site + "/members/index.html", members_cfg(site))
    assert "wrong-password-123" not in str(e.value) and "Login did not succeed" in str(e.value)


def test_missing_credentials_give_a_clear_error(site, monkeypatch):
    monkeypatch.delenv("SCRAPER_TEST_USER", raising=False)
    monkeypatch.delenv("SCRAPER_TEST_PASS", raising=False)
    with pytest.raises(ValueError, match="SCRAPER_TEST_USER"):
        gs.scrape_products(site + "/members/index.html", members_cfg(site))


def test_saved_session_file_is_reused(site, monkeypatch, tmp_path):
    monkeypatch.setattr(gs, "SESSIONS_DIR", tmp_path)
    import scraper.browser as br
    monkeypatch.setattr(br, "SESSIONS_DIR", tmp_path)
    (tmp_path / "shop.json").write_text('{"cookies":[{"name":"sid","value":"ok","domain":"127.0.0.1","path":"/",'
                                        '"expires":-1,"httpOnly":false,"secure":false,"sameSite":"Lax"}],"origins":[]}')
    cfg = {"render": "browser", "session_file": "shop.json",
           "selectors": members_cfg(site)["selectors"]}
    records, _ = gs.scrape_products(site + "/members/index.html", cfg, max_products=5)
    assert [r["product_name"] for r in records] == ["Members Only Watch"]


def test_missing_session_file_explains_how_to_create_it(site, monkeypatch, tmp_path):
    import scraper.browser as br
    monkeypatch.setattr(br, "SESSIONS_DIR", tmp_path)
    cfg = {"render": "browser", "session_file": "nope.json", "selectors": members_cfg(site)["selectors"]}
    with pytest.raises(ValueError, match="save_session"):
        gs.scrape_products(site + "/members/index.html", cfg)


# ---------------------------------------------------------------- captcha
def test_captcha_is_detected_and_not_bypassed(site):
    cfg = {"render": "browser", "selectors": {"product_link": "a.item"}}
    with pytest.raises(gs.ChallengeDetected) as e:
        gs.scrape_products(site + "/captcha/index.html", cfg)
    assert "does not solve captchas" in str(e.value) and "save_session" in str(e.value)


def test_detect_challenge_only_flags_real_markers():
    assert gs.detect_challenge('<div class="g-recaptcha"></div>') == "reCAPTCHA"
    assert gs.detect_challenge("<title>Just a moment...</title>") == "Cloudflare check"
    assert gs.detect_challenge("<html><body>A normal product page</body></html>") is None


# ---------------------------------------------------------------- safety
def test_browser_refuses_private_addresses(monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)
    for url in ("http://127.0.0.1/", "http://169.254.169.254/latest/"):
        with pytest.raises(ValueError):
            gs.scrape_products(url, {"render": "browser"})


def test_page_cannot_make_the_browser_call_internal_addresses(site, monkeypatch):
    """A product page that tries to load an internal address: the request is blocked by the route handler."""
    import scraper.browser as br
    fetcher = br.BrowserFetcher(gs.resolve_config({"render": "browser"}), site)
    with fetcher:
        monkeypatch.delenv("ALLOW_PRIVATE_URLS", raising=False)      # now localhost counts as private again
        fetcher._host_ok.clear()
        assert fetcher._host_allowed("http://169.254.169.254/latest/meta-data") is False
        assert fetcher._host_allowed("http://10.0.0.5/") is False


# ---------------------------------------------------------------- config validation
@pytest.mark.parametrize("bad", [
    {"render": "selenium"},
    {"render": "http", "auth": dict(LOGIN, login_url="http://x.example/login")},        # login needs the browser
    {"render": "http", "session_file": "a.json"},
    {"render": "http", "wait_selector": "a.item"},
    {"render": "browser", "price_format": "fr"},
    {"render": "browser", "session_file": "../../etc/passwd"},
    {"render": "browser", "session_file": "a.txt"},
    {"render": "browser", "auth": dict(LOGIN, login_url="http://x.example/login", password_env="DB_PASSWORD")},
    {"render": "browser", "auth": dict(LOGIN, login_url="ftp://x.example/login")},
    {"render": "browser", "auth": dict(LOGIN, login_url="http://x.example/login", username_selector="[[")},
    {"render": "browser", "auth": {"login_url": "http://x.example/login"}},
    {"render": "browser", "auth": dict(LOGIN, login_url="http://x.example/login", extra="1")},
])
def test_invalid_browser_configs_are_rejected(bad):
    with pytest.raises(ValueError):
        gs.resolve_config(bad)


def test_login_page_must_be_on_the_same_website():
    cfg = {"render": "browser", "auth": dict(LOGIN, login_url="http://evil.example/login")}
    with pytest.raises(ValueError, match="same website"):
        gs.resolve_config(cfg, "http://shop.example/list")


def test_valid_browser_config_is_accepted():
    cfg = gs.resolve_config({"render": "browser", "scroll": 99, "price_format": "eu",
                             "auth": dict(LOGIN, login_url="http://shop.example/login")}, "http://shop.example/list")
    assert cfg["scroll"] == 30 and cfg["price_format"] == "eu" and cfg["auth"]["username_env"] == "SCRAPER_TEST_USER"
