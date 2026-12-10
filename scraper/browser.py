"""
scraper/browser.py : read pages with a real (headless) browser, for websites that need JavaScript
or a login.  Used when a source has  config["render"] == "browser"  (everything else in the pipeline
is unchanged: the output is the same raw JSON records).

What it adds on top of the plain-HTTP scraper
---------------------------------------------
* JavaScript is executed, so products drawn by React/Vue/etc. are in the HTML we read.
* wait_selector : wait until the product list appears on a listing page.
* scroll        : scroll N times to trigger "infinite scroll" lists.
* login         : fill a login form with credentials taken from ENVIRONMENT VARIABLES (never from the
                  database), or reuse a saved browser session (cookies) made by  scraper/save_session.py.

Safety (same rules as the HTTP scraper, applied to EVERY request the browser makes)
-----------------------------------------------------------------------------------
* every request URL goes through validate_url(): http/https only, standard ports, no private/internal
  addresses (so a page cannot make our browser call the database or cloud metadata);
* robots.txt is checked before every page (document) is opened, including redirects;
* images, video and fonts are not downloaded (faster, lighter on the site);
* 1 second delay, identifiable User-Agent, 5 MB page limit, only links of the same website.

What it does NOT do
-------------------
It does not solve captchas or try to look like a human to get past bot protection. If a captcha / bot
check is detected a clear error is raised (ChallengeDetected). If you are allowed to use that website,
solve the check ONCE yourself in a real browser with `python -m scraper.save_session ...` and reuse
that session.

Playwright is imported lazily: sources that use plain HTTP do not need it installed.
"""
import logging
import os
import re
import time

import scraper.generic_scraper as gs
from scraper.generic_scraper import (ChallengeDetected, MAX_BYTES, SESSIONS_DIR, USER_AGENT, _same_site,
                                     detect_challenge, robots_allowed, validate_url)

logger = logging.getLogger("browser_scraper")

NAV_TIMEOUT_MS = int(os.getenv("BROWSER_TIMEOUT_MS", "30000"))
SETTLE_TIMEOUT_MS = int(os.getenv("BROWSER_SETTLE_MS", "10000"))
BLOCKED_RESOURCES = {"image", "media", "font"}

INSTALL_HINT = ("Playwright is not installed. Install it with:  pip install playwright  and then  "
                "playwright install chromium   (in Docker: docker compose build)")


def _playwright():
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as e:
        raise RuntimeError(INSTALL_HINT) from e
    return sync_playwright, Error, TimeoutError


def _css(spec):
    """'span.price@class' -> 'span.price' (the part Playwright can wait for)."""
    return spec.partition("@")[0].strip() if spec else None


class BrowserFetcher:
    """Same interface as HttpFetcher: fetch_listing(url) / fetch_product(url) -> (html, final_url)."""

    def __init__(self, cfg, start_url, headless=True):
        self.cfg, self.start_url, self.headless = cfg, start_url, headless
        self._pw = self._browser = self._context = self._page = None
        self._host_ok = {}

    # ------------------------------------------------------------ lifecycle
    def __enter__(self):
        sync_playwright, self._Error, self._Timeout = _playwright()
        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=self.headless,
                                                     args=["--disable-dev-shm-usage"])
            kwargs = dict(user_agent=USER_AGENT, accept_downloads=False, service_workers="block")
            session = self.cfg.get("session_file")
            if session:
                path = SESSIONS_DIR / session
                if not path.is_file():
                    raise ValueError(f"Session file '{session}' not found in data/sessions/. Create it with: "
                                     f"python -m scraper.save_session --url <login page> --name {session}")
                kwargs["storage_state"] = str(path)
            self._context = self._browser.new_context(**kwargs)
            self._context.route("**/*", self._route)
            self._page = self._context.new_page()
            self._page.set_default_timeout(NAV_TIMEOUT_MS)
            if self.cfg.get("auth"):
                self._login(self.cfg["auth"])
        except Exception:
            self.close()
            raise
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        for obj in (self._context, self._browser):
            try:
                if obj:
                    obj.close()
            except Exception:
                pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._pw = self._browser = self._context = self._page = None

    # ------------------------------------------------------------ safety on every request
    def _host_allowed(self, url):
        key = (re.sub(r"^(https?://[^/]+).*$", r"\1", url))
        if key not in self._host_ok:
            try:
                validate_url(url)
                self._host_ok[key] = True
            except ValueError as e:
                logger.warning("Browser request blocked (%s): %s", e, key)
                self._host_ok[key] = False
        return self._host_ok[key]

    def _route(self, route):
        req = route.request
        try:
            if req.resource_type in BLOCKED_RESOURCES:
                return route.abort()
            if req.url.startswith(("data:", "blob:", "about:")):
                return route.continue_()
            if not self._host_allowed(req.url):
                return route.abort()
            if req.resource_type == "document" and not robots_allowed(req.url):
                logger.warning("Blocked by robots.txt: %s", req.url)
                return route.abort()
        except Exception as e:                              # never let a handler crash the run
            logger.warning("Request check failed, blocking: %s", e)
            return route.abort()
        route.continue_()

    # ------------------------------------------------------------ page loading
    def _settle(self, wait_for=None, scroll=0):
        page = self._page
        if wait_for:
            try:
                page.wait_for_selector(wait_for, timeout=NAV_TIMEOUT_MS)
            except self._Timeout:
                raise ValueError(f"The element '{wait_for}' never appeared on {page.url}. Check the "
                                 f"selector, or the page may need a login / show a bot check.")
        else:
            try:
                page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
            except self._Timeout:
                pass                                         # some sites never become idle: use what is there
        for _ in range(int(scroll or 0)):                   # infinite scroll
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(800)

    def _goto(self, url, wait_for=None, scroll=0):
        url = validate_url(url)
        if not robots_allowed(url):
            raise PermissionError(f"robots.txt does not allow scraping {url}")
        try:
            resp = self._page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        except self._Timeout:
            raise ValueError(f"Timed out while loading {url}")
        except self._Error as e:
            raise ValueError(f"Could not load {url}: {str(e).splitlines()[0][:150]}")
        self._settle(wait_for, scroll)
        final = validate_url(self._page.url)                # a redirect must not end on a private address
        html = self._page.content()
        if len(html.encode("utf-8", errors="ignore")) > MAX_BYTES:
            raise ValueError("Page is larger than 5 MB")
        status = resp.status if resp is not None else None
        if status and status >= 400:
            kind = detect_challenge(html)
            if kind:
                raise ChallengeDetected(gs.challenge_message(kind))
            raise ValueError(f"HTTP {status} for {url}")
        return html, final

    def fetch_listing(self, url):
        return self._goto(url, wait_for=self.cfg.get("wait_selector"), scroll=self.cfg.get("scroll"))

    def fetch_product(self, url):
        price_css = _css(self.cfg["selectors"].get("price"))
        return self._goto(url, wait_for=price_css)

    # ------------------------------------------------------------ login (credentials from env vars)
    def _login(self, auth):
        login_url = validate_url(auth["login_url"])
        if not _same_site(login_url, self.start_url):
            raise ValueError("The login page must be on the same website as the source URL")
        user, pwd = os.getenv(auth["username_env"]), os.getenv(auth["password_env"])
        if not user or not pwd:
            raise ValueError(f"Set the environment variables {auth['username_env']} and "
                             f"{auth['password_env']} (for example in .env) with the login of this website")
        page = self._page
        self._goto(login_url)                               # robots.txt + safety checks included
        if page.query_selector(auth["username_selector"]) is None:
            kind = detect_challenge(page.content())
            if kind:
                raise ChallengeDetected(gs.challenge_message(kind))
            raise ValueError("Login form not found: check username_selector on the login page")
        page.fill(auth["username_selector"], user)
        page.fill(auth["password_selector"], pwd)
        if auth.get("submit_selector"):
            page.click(auth["submit_selector"])
        else:
            page.press(auth["password_selector"], "Enter")
        try:
            page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
        except self._Timeout:
            pass
        kind = detect_challenge(page.content())
        if kind and page.query_selector(auth["password_selector"]) is not None:
            raise ChallengeDetected(gs.challenge_message(kind))
        if auth.get("success_selector"):
            try:
                page.wait_for_selector(auth["success_selector"], timeout=SETTLE_TIMEOUT_MS)
            except self._Timeout:
                raise PermissionError("Login did not succeed (success_selector not found). Check the "
                                      "credentials in the environment variables.")
        else:
            pw = page.query_selector(auth["password_selector"])
            if pw is not None and pw.is_visible():
                raise PermissionError("Login did not succeed (the password field is still shown). "
                                      "Check the credentials in the environment variables.")
        logger.info("Logged in to %s", login_url)
        time.sleep(gs._delay())
