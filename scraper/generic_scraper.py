"""
generic_scraper.py : scrape ANY public product listing page (multi-source feature).

How a source is scraped
-----------------------
1. The user gives a listing/category URL (and optionally CSS selectors).
2. Product links are found with a CSS selector (``product_link``) or, if none is given,
   from a JSON-LD ``ItemList`` on the page.  Pagination follows ``next_page`` / rel="next".
3. Every product page is read with JSON-LD ``Product`` data (works on many shops without
   any selectors) or with the CSS selectors from the config.
4. The output has exactly the same raw columns as the Data Contract, so clean/dedup/load
   do not need to know which site the data came from.

Safety rules (this is "ethical scraping by design", also enforced for user-supplied URLs)
- only http/https, no credentials in the URL, only ports 80/443;
- private / loopback / link-local addresses are refused (SSRF protection), redirects are
  re-checked at every hop;
- robots.txt is checked before every host is used (404 = allowed, 5xx or unreachable = refused);
- 1 second delay between requests, identifiable User-Agent, retries, size/time limits;
- only links on the same site as the start URL are followed.

JavaScript, login, captcha (added later)
----------------------------------------
* config["render"] = "browser" reads every page with a real headless browser (Playwright, see
  scraper/browser.py), so products drawn by JavaScript are found. Options: wait_selector, scroll.
* config["auth"] (login form, credentials from environment variables) or config["session_file"]
  (cookies saved with `python -m scraper.save_session`) let the browser read pages behind a login.
* Captchas are NOT solved or bypassed. When one is detected a clear error (ChallengeDetected) says
  how to continue: solve it once yourself in a real browser and reuse the saved session.
* config["price_format"] = "auto" | "us" | "eu": how numbers are written (1,200.50 or 1.200,50).
"""
import ipaddress
import json
import logging
import os
import re
import socket
import time
from datetime import date, datetime
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse, urldefrag

import requests
import soupsieve
from bs4 import BeautifulSoup
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_fixed

import scraper.scrape_products as legacy
from etl.price import PRICE_FORMATS, canonical_price_text, parse_price_number

logger = logging.getLogger("generic_scraper")

USER_AGENT = legacy.HEADERS["User-Agent"]
TIMEOUT = 15
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
RAW_DIR = legacy.RAW_DIR
SESSIONS_DIR = legacy.ROOT / "data" / "sessions"            # saved browser sessions (cookies = secrets!)
RENDER_MODES = ("http", "browser")
AUTH_KEYS = ("login_url", "username_selector", "password_selector", "submit_selector",
             "success_selector", "username_env", "password_env")
# Credentials come from environment variables, and only variables that start with this prefix may be
# named: otherwise a source could be pointed at DB_PASSWORD and send it to a login page.
ENV_PREFIX = "SCRAPER_"

CURRENCY_SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€"}
RATING_WORDS = {"one": "One", "two": "Two", "three": "Three", "four": "Four", "five": "Five"}

# Ready-made selector sets. "auto" needs none (JSON-LD).
PRESETS = {
    "auto": {},
    "books_toscrape": {
        "product_link": "article.product_pod h3 a",
        "next_page": "li.next a",
        "name": "h1",
        "price": "p.price_color",
        "rating": "p.star-rating@class",
        "availability": "p.availability",
        "category": "ul.breadcrumb li:nth-last-child(2) a",
    },
}
SELECTOR_KEYS = ("product_link", "next_page", "name", "price", "rating", "availability", "category")
DEFAULT_BOOKS_URL = "https://books.toscrape.com/catalogue/page-1.html"


def _delay():
    return float(os.getenv("SCRAPE_DELAY", "1"))


def _allow_private():
    return os.getenv("ALLOW_PRIVATE_URLS", "0") == "1"      # tests only


# ---------------------------------------------------------------- URL safety
def validate_url(url):
    """Raise ValueError if the URL must not be fetched. Returns the URL without fragment."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL is empty")
    url = urldefrag(url.strip())[0]
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are allowed")
    if not p.hostname:
        raise ValueError("URL has no host name")
    if p.username or p.password:
        raise ValueError("URLs with a user name or password are not allowed")
    if _allow_private():
        return url
    if p.port not in (None, 80, 443):
        raise ValueError("Only the standard ports 80 and 443 are allowed")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror:
        raise ValueError(f"Could not resolve host '{p.hostname}'")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError("This address points to a private/internal network and is not allowed")
    return url


def _same_site(a, b):
    host = lambda u: (urlparse(u).hostname or "").lower().removeprefix("www.")
    return host(a) == host(b)


# ---------------------------------------------------------------- robots.txt
_robots_cache = {}


def _origin(url):
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def robots_allowed(url):
    """True if robots.txt allows our User-Agent to fetch the URL (RFC 9309 rules)."""
    origin = _origin(url)
    if origin not in _robots_cache:
        rp = robotparser.RobotFileParser()
        robots_url = origin + "/robots.txt"
        try:
            validate_url(robots_url)
            r = requests.get(robots_url, headers={"User-Agent": USER_AGENT},
                             timeout=TIMEOUT, allow_redirects=False)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
                _robots_cache[origin] = rp
            elif r.status_code >= 500:
                _robots_cache[origin] = False          # server error: assume everything disallowed
            else:
                rp.parse([])                           # 404/403/...: no restrictions published
                _robots_cache[origin] = rp
        except (requests.RequestException, ValueError):
            _robots_cache[origin] = False              # cannot check -> do not scrape
    rp = _robots_cache[origin]
    return bool(rp) and rp.can_fetch(USER_AGENT, url) if rp is not False else False


# ---------------------------------------------------------------- captcha / bot-check detection
class ChallengeDetected(RuntimeError):
    """The website shows a captcha or a bot check instead of its products."""


_CHALLENGES = [
    ("reCAPTCHA", r"g-recaptcha|google\.com/recaptcha|recaptcha/(?:api|enterprise)"),
    ("hCaptcha", r"h-captcha|hcaptcha\.com"),
    ("Cloudflare check", r"cf-turnstile|challenges\.cloudflare\.com|<title>\s*(?:just a moment|attention required)"),
    ("bot protection", r"captcha-delivery\.com|px-captcha|datadome|<title>\s*(?:access denied|are you a robot|robot or human)"),
    ("captcha", r"verify (?:that )?you(?: a|')?re? (?:a )?human|unusual traffic from your|captcha"),
]


def detect_challenge(html):
    """Name of the captcha / bot check found in the page, or None.  Only used when the page has no
    products, so a captcha widget on a normal page (a contact form) is never reported."""
    low = (html or "").lower()
    for name, pattern in _CHALLENGES:
        if re.search(pattern, low):
            return name
    return None


def challenge_message(kind):
    return (f"The website shows a captcha / bot check ({kind}). This pipeline does not solve captchas. "
            "If you are allowed to use this website, solve it once yourself in a real browser with "
            "`python -m scraper.save_session --url <page> --name shop.json` and set session_file to "
            "shop.json on the source (the saved session expires after a while).")


# ---------------------------------------------------------------- fetching
@retry(stop=stop_after_attempt(3),
       wait=wait_fixed(float(os.getenv("SCRAPE_RETRY_WAIT", "2"))),
       retry=retry_if_exception_type(requests.RequestException), reraise=True)
def _get(url):
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT,
                     allow_redirects=False, stream=True)
    if r.status_code >= 500:
        r.close()
        raise requests.HTTPError(f"{r.status_code} server error for {url}")
    return r


def fetch_html(url):
    """Safely download a page. Returns (html_text, final_url). Raises on any problem."""
    for _ in range(MAX_REDIRECTS + 1):
        url = validate_url(url)
        if not robots_allowed(url):
            raise PermissionError(f"robots.txt does not allow scraping {url}")
        r = _get(url)
        try:
            if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, r.headers.get("Location", ""))
                continue
            r.raise_for_status()
            ctype = r.headers.get("Content-Type", "").lower()
            if ctype and "html" not in ctype and "xml" not in ctype:
                raise ValueError(f"Not an HTML page (Content-Type: {ctype})")
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise ValueError("Page is larger than 5 MB")
            enc = r.encoding if "charset" in ctype else "utf-8"
            return data.decode(enc or "utf-8", errors="replace"), url
        finally:
            r.close()
    raise ValueError("Too many redirects")


class HttpFetcher:
    """Plain HTTP (fast, no JavaScript). Same interface as scraper.browser.BrowserFetcher."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def fetch_listing(self, url):
        return fetch_html(url)

    def fetch_product(self, url):
        return fetch_html(url)


def make_fetcher(cfg, start_url):
    if cfg.get("render") == "browser":
        from scraper.browser import BrowserFetcher           # lazy: Playwright is optional
        return BrowserFetcher(cfg, start_url)
    return HttpFetcher()


# ---------------------------------------------------------------- config
def _validate_auth(auth, start_url=None):
    if not isinstance(auth, dict):
        raise ValueError("auth must be an object")
    unknown = set(auth) - set(AUTH_KEYS)
    if unknown:
        raise ValueError(f"Unknown auth setting(s): {sorted(unknown)}")
    for k in ("login_url", "username_selector", "password_selector", "username_env", "password_env"):
        if not str(auth.get(k) or "").strip():
            raise ValueError(f"auth.{k} is required")
    out = {k: str(auth[k]).strip() for k in AUTH_KEYS if str(auth.get(k) or "").strip()}
    p = urlparse(out["login_url"])
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("auth.login_url must be a plain http/https address")
    if start_url and not _same_site(out["login_url"], start_url):
        raise ValueError("auth.login_url must be on the same website as the source URL")
    for k in ("username_env", "password_env"):
        if not re.fullmatch(ENV_PREFIX + r"[A-Z0-9_]{1,56}", out[k]):
            raise ValueError(f"auth.{k} must be an environment variable name that starts with {ENV_PREFIX} "
                             f"(for example {ENV_PREFIX}SHOP_PASSWORD)")
    for k in ("username_selector", "password_selector", "submit_selector", "success_selector"):
        if k in out:
            try:
                soupsieve.compile(out[k])
            except Exception:
                raise ValueError(f"Invalid CSS selector for auth.{k}: {out[k]}")
    return out


def resolve_config(config, start_url=None):
    """Merge preset + custom selectors into one flat dict (and validate it)."""
    config = config or {}
    if isinstance(config, str):
        config = json.loads(config)
    preset = config.get("preset", "auto")
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset '{preset}'")
    sel = dict(PRESETS[preset])
    for k, v in (config.get("selectors") or {}).items():
        if k not in SELECTOR_KEYS:
            raise ValueError(f"Unknown selector '{k}'")
        if v and str(v).strip():
            sel[k] = str(v).strip()
    for k, spec in sel.items():
        try:
            soupsieve.compile(spec.partition("@")[0].strip())
        except Exception:
            raise ValueError(f"Invalid CSS selector for '{k}': {spec}")
    cur = (config.get("default_currency") or "").strip().upper()
    if cur and not re.fullmatch(r"[A-Z]{3}", cur):
        raise ValueError("default_currency must be a 3-letter code such as USD or EGP")
    render = config.get("render", "http")
    if render not in RENDER_MODES:
        raise ValueError(f"render must be one of {RENDER_MODES}")
    wait_selector = (config.get("wait_selector") or "").strip() or None
    if wait_selector:
        try:
            soupsieve.compile(wait_selector)
        except Exception:
            raise ValueError(f"Invalid CSS selector for wait_selector: {wait_selector}")
    scroll = max(0, min(int(config.get("scroll") or 0), 30))
    price_format = config.get("price_format", "auto") or "auto"
    if price_format not in PRICE_FORMATS:
        raise ValueError(f"price_format must be one of {PRICE_FORMATS}")
    auth = _validate_auth(config["auth"], start_url) if config.get("auth") else None
    session_file = (config.get("session_file") or "").strip() or None
    if session_file and not re.fullmatch(r"[\w.\-]{1,80}\.json", session_file):
        raise ValueError("session_file must be a file name ending in .json (stored in data/sessions/)")
    if (auth or session_file) and render != "browser":
        raise ValueError("A login (auth / session_file) needs render = 'browser'")
    if (wait_selector or scroll) and render != "browser":
        raise ValueError("wait_selector and scroll need render = 'browser'")
    return {"selectors": sel, "default_currency": cur or None,
            "max_pages": max(1, min(int(config.get("max_pages", 20)), 200)),
            "render": render, "wait_selector": wait_selector, "scroll": scroll,
            "price_format": price_format, "auth": auth, "session_file": session_file}


# ---------------------------------------------------------------- extraction helpers
def _select_one(soup, spec):
    """'css' -> text, 'css@attr' -> attribute (class lists -> last class)."""
    if not spec:
        return None
    css, _, attr = spec.partition("@")
    el = soup.select_one(css.strip())
    if el is None:
        return None
    if attr.strip():
        v = el.get(attr.strip())
        if isinstance(v, list):
            v = v[-1] if v else None
        return str(v).strip() if v is not None else None
    return el.get_text(" ", strip=True) or None


def _jsonld_objects(soup):
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                out.append(x)
                if "@graph" in x:
                    stack.append(x["@graph"])
    return out


def _is_type(obj, name):
    t = obj.get("@type")
    return t == name or (isinstance(t, list) and name in t)


def _format_price(price, currency, fmt="auto"):
    """JSON-LD prices follow schema.org ("1200.50": dot = decimals); sloppier text such as "1.200,50"
    goes through the same number reader as the cleaner."""
    try:
        if isinstance(price, (int, float)) or re.fullmatch(r"-?\d+(\.\d+)?", str(price).strip()):
            value = float(price)
        else:
            value = parse_price_number(price, fmt, currency)
        num = f"{value:.2f}"
    except (TypeError, ValueError):
        return None
    cur = (currency or "").upper()
    if cur in CURRENCY_SYMBOLS:
        return f"{CURRENCY_SYMBOLS[cur]}{num}"
    return f"{cur} {num}" if cur else num


def _with_currency(text, default_currency, fmt="auto"):
    """Make sure the price text carries a currency (symbol or 3-letter code)."""
    if text is None:
        return None
    if re.search(r"[£$€]|\b[A-Z]{3}\b", text) or not default_currency:
        return text
    return canonical_price_text(text, fmt, default_currency)


def _normalize_rating(value):
    if value is None:
        return None
    s = str(value).strip()
    if s.lower() in RATING_WORDS:
        return RATING_WORDS[s.lower()]
    try:
        r = int(round(float(s)))
    except ValueError:
        return None
    return str(r) if 1 <= r <= 5 else None


def _jsonld_availability(avail):
    a = str(avail or "").lower()
    if "instock" in a or "limitedavailability" in a or "onlineonly" in a:
        return "In stock"
    if "outofstock" in a or "soldout" in a or "discontinued" in a:
        return "Out of stock"
    return None


def extract_product(html, url, cfg, category_name=None):
    """Return one raw record (Data Contract columns) or None when name/price are missing."""
    soup = BeautifulSoup(html, "lxml")
    sel, cur = cfg["selectors"], cfg["default_currency"]
    fmt = cfg.get("price_format", "auto")
    name = price = rating = avail = category = None

    for obj in _jsonld_objects(soup):                       # 1) JSON-LD Product
        if _is_type(obj, "Product"):
            name = obj.get("name")
            offers = obj.get("offers")
            if isinstance(offers, list):
                offers = next((o for o in offers if isinstance(o, dict) and (o.get("price") or o.get("lowPrice"))), None)
            if isinstance(offers, dict):
                price = _format_price(offers.get("price") or offers.get("lowPrice"),
                                      offers.get("priceCurrency") or cur, fmt)
                avail = _jsonld_availability(offers.get("availability"))
            ar = obj.get("aggregateRating")
            if isinstance(ar, dict):
                rating = ar.get("ratingValue")
            category = obj.get("category") if isinstance(obj.get("category"), str) else None
            break

    # 2) CSS selectors fill anything still missing (or override when given)
    name = _select_one(soup, sel.get("name")) or name
    css_price = _select_one(soup, sel.get("price"))
    if css_price:                       # text shown on the page: the source's number style applies
        price = canonical_price_text(css_price, fmt, cur) if fmt != "auto" else _with_currency(css_price, cur)
    rating = _select_one(soup, sel.get("rating")) or rating
    avail = _select_one(soup, sel.get("availability")) or avail
    category = _select_one(soup, sel.get("category")) or category or category_name

    if not name or not price:
        return None
    return {
        "product_name": str(name).strip(),
        "category": category,
        "price": price,
        "rating": _normalize_rating(rating),
        "availability": avail or "In stock (assumed: page shows no stock information)",
        "product_url": url,
        "scraped_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------- link discovery
def _links_from_page(soup, page_url, cfg):
    sel = cfg["selectors"].get("product_link")
    links = []
    if sel:
        for a in soup.select(sel.partition("@")[0]):
            href = a.get("href")
            if href:
                links.append(urljoin(page_url, href))
    else:                                                    # JSON-LD ItemList on the listing page
        for obj in _jsonld_objects(soup):
            if _is_type(obj, "ItemList"):
                for el in obj.get("itemListElement", []):
                    item = el.get("item", el) if isinstance(el, dict) else None
                    u = (item.get("url") or item.get("@id")) if isinstance(item, dict) else item
                    if isinstance(u, str):
                        links.append(urljoin(page_url, u))
    return [urldefrag(u)[0] for u in links]


def _next_page(soup, page_url, cfg):
    sel = cfg["selectors"].get("next_page")
    el = soup.select_one(sel.partition("@")[0]) if sel else (soup.select_one('a[rel~="next"]') or soup.select_one('link[rel~="next"]'))
    href = el.get("href") if el is not None else None
    return urljoin(page_url, href) if href else None


def discover_links(start_url, cfg, max_products, fetcher=None):
    fetcher = fetcher or HttpFetcher()
    links, seen_links, seen_pages, url, pages = [], set(), set(), start_url, 0
    while url and pages < cfg["max_pages"] and len(links) < max_products and url not in seen_pages:
        html, final_url = fetcher.fetch_listing(url)
        seen_pages.add(url)
        soup = BeautifulSoup(html, "lxml")
        found = [l for l in _links_from_page(soup, final_url, cfg) if _same_site(l, start_url)]
        if pages == 0 and not found:
            kind = detect_challenge(html)
            if kind:
                raise ChallengeDetected(challenge_message(kind))
            msg = ("No product links were found on this page. Open 'Advanced' and give the CSS selector "
                   "of the product links (for example: article.product h2 a).")
            if cfg.get("render") != "browser":
                msg += (" If the products only appear after JavaScript runs, choose 'Real browser (JavaScript)' "
                        "for this source.")
            raise ValueError(msg)
        for l in found:
            if l not in seen_links:
                seen_links.add(l)
                links.append(l)
        pages += 1
        url = _next_page(soup, final_url, cfg)
        if url and not _same_site(url, start_url):
            break
        time.sleep(_delay())
    return links[:max_products]


# ---------------------------------------------------------------- public API
def scrape_products(start_url, config, category_name=None, max_products=100):
    """Scrape up to max_products records. Returns (records, errors)."""
    start_url = validate_url(start_url)
    cfg = resolve_config(config, start_url)
    records, errors = [], []
    with make_fetcher(cfg, start_url) as fetcher:            # one browser (and one login) for the whole run
        links = discover_links(start_url, cfg, max_products, fetcher)
        logger.info("Found %d product links on %s", len(links), start_url)
        for i, link in enumerate(links, 1):
            try:
                html, final_url = fetcher.fetch_product(link)
                rec = extract_product(html, final_url, cfg, category_name)
                if rec is None:
                    kind = detect_challenge(html)
                    errors.append({"url": link, "error": (f"blocked by a captcha / bot check ({kind})" if kind
                                                          else "name or price not found")})
                else:
                    records.append(rec)
            except Exception as e:                            # one bad product must not stop the run
                errors.append({"url": link, "error": str(e)[:200]})
                logger.warning("Failed %s: %s", link, e)
            time.sleep(_delay())
    return records, errors


def preview_source(start_url, config, category_name=None, n=3):
    """Used by the dashboard 'Test' button: scrape just n products."""
    return scrape_products(start_url, config, category_name, max_products=n)


def is_default_books_source(source):
    cfg = source.get("config") or {}
    if isinstance(cfg, str):
        cfg = json.loads(cfg)
    return cfg.get("preset") == "books_toscrape" and source["start_url"] == DEFAULT_BOOKS_URL


def scrape_source(source, limit=None, tag=None):
    """Scrape one saved source and write the raw JSON file. Returns the file path."""
    cap = int(source.get("max_products") or 100)
    if limit:
        cap = min(cap, int(limit))
    if is_default_books_source(source):                      # the proven full-catalogue scraper
        return legacy.main(limit=cap if cap < 1000 else None, sample=False, tag=tag)
    cfg = source.get("config")
    records, errors = scrape_products(source["start_url"], cfg, source.get("category_name"), cap)
    if not records:
        first = errors[0]["error"] if errors else "no products found"
        raise ValueError(f"Nothing could be scraped from {source['start_url']} ({first})")
    if errors:
        logger.warning("%d of %d products failed for %s", len(errors), len(errors) + len(records), source["start_url"])
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    name = f"products_{tag}_{date.today()}.json" if tag else f"products_{date.today()}.json"
    path = RAW_DIR / name
    path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)
