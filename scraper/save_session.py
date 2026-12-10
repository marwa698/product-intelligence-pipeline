"""
Save a logged-in browser session (cookies) so the pipeline can read pages behind a login,
2-factor step or captcha WITHOUT solving anything automatically.

    python -m scraper.save_session --url https://shop.example.com/login --name shop.json

1. A real browser window opens on that page.
2. YOU log in / pass the captcha / enter the 2-factor code, exactly as a normal visitor.
3. Come back to the terminal and press Enter. The cookies are saved to data/sessions/shop.json.
4. In the dashboard (Sources page) set "Saved session file" to shop.json.

Notes
-----
* Needs a screen (it opens a visible browser): run it on your own computer, then copy the file to the
  server's data/sessions/ folder if the pipeline runs elsewhere.
* The file contains your session: treat it like a password (data/sessions/ is in .gitignore).
* Sessions expire after some days or weeks. When the source starts failing, run this again.
* Only use it on websites whose terms allow automated reading of your account's pages.
"""
import argparse
import re
import sys

from scraper.generic_scraper import SESSIONS_DIR, USER_AGENT, robots_allowed, validate_url


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="page to open (usually the login page)")
    ap.add_argument("--name", required=True, help="file name to save, e.g. shop.json")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.\-]{1,80}\.json", args.name):
        sys.exit("--name must be a file name ending in .json (letters, digits, - _ .)")
    url = validate_url(args.url)
    if not robots_allowed(url):
        sys.exit("robots.txt of this website does not allow automated access to this page.")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright is not installed. Run: pip install playwright && playwright install chromium")

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    out = SESSIONS_DIR / args.name
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(user_agent=USER_AGENT)
        context.new_page().goto(url)
        input("Log in in the browser window (solve any check yourself), then press Enter here... ")
        context.storage_state(path=str(out))
        browser.close()
    try:
        out.chmod(0o600)
    except OSError:
        pass
    print(f"Saved {out}. Set 'Saved session file' = {args.name} on the source.")


if __name__ == "__main__":
    main()
