"""A tiny fake shop on localhost used by the multi-source tests (no internet needed)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LD_P1 = {"@context": "https://schema.org", "@type": "Product", "name": "Alpha Lamp", "category": "Lighting",
         "offers": {"@type": "Offer", "price": "12.5", "priceCurrency": "USD",
                    "availability": "https://schema.org/InStock"},
         "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.4"}}

PAGES = {
    "/shop/index.html": '<html><body><a class="item" href="/p/1">one</a><a class="item" href="/p/2">two</a>'
                        '<a class="item" href="http://other-site.example/x">elsewhere</a>'
                        '<a rel="next" href="/shop/page2.html">next</a></body></html>',
    "/shop/page2.html": '<html><body><a class="item" href="/p/3">three</a></body></html>',
    "/p/1": f'<html><head><script type="application/ld+json">{json.dumps(LD_P1)}</script></head><body><p>JSON-LD only page</p></body></html>',
    "/p/2": '<html><body><h1>Beta Chair</h1><span class="price">EGP 1,200.00</span>'
            '<span class="stock">In stock (5 available)</span></body></html>',
    "/p/3": '<html><body><h1>Gamma Desk (no price)</h1></body></html>',
    "/empty.html": '<html><body><p>no products here</p></body></html>',
    "/itemlist.html": '<html><head><script type="application/ld+json">'
                      '{"@type":"ItemList","itemListElement":[{"@type":"ListItem","url":"/p/1"}]}'
                      '</script></head><body></body></html>',
    "/private.html": "",           # redirect handled below
}


# ---- pages for the browser tests: JavaScript-drawn shop, login-protected shop, captcha wall
JS_LIST = ('<html><body><div id="list"></div><script>setTimeout(function(){document.getElementById("list").innerHTML='
           '\'<a class="item" href="/js/p/1">one</a><a class="item" href="/js/p/2">two</a>\';}, 300);</script></body></html>')


def _js_product(name, price):
    return (f'<html><body><h1 id="n"></h1><span class="price"></span><script>setTimeout(function(){{'
            f'document.getElementById("n").textContent="{name}";document.querySelector(".price").textContent="{price}";'
            f'}}, 200);</script></body></html>')


JS_PAGES = {
    "/js/index.html": JS_LIST,
    "/js/p/1": _js_product("Nile Lamp", "EGP 1.200,50"),
    "/js/p/2": _js_product("Delta Chair", "€ 12,50"),
}
MEMBERS_LIST = '<html><body><a class="item" href="/members/p/1">one</a></body></html>'
MEMBERS_P1 = '<html><body><h1>Members Only Watch</h1><span class="price">$99.00</span></body></html>'
LOGIN_FORM = ('<html><body><p id="msg">{msg}</p><form method="post" action="/do-login">'
              '<input name="email" type="text"><input name="password" type="password">'
              '<button type="submit">Sign in</button></form></body></html>')
CAPTCHA_PAGE = ('<html><head><title>Verify</title></head><body><div class="g-recaptcha" data-sitekey="x"></div>'
                '<script src="https://www.google.com/recaptcha/api.js"></script></body></html>')
USER, PASSWORD = "a@b.c", "secret"


def make_handler(robots):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, status=200, headers=()):
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _logged_in(self):
            return "sid=ok" in (self.headers.get("Cookie") or "")

        def do_POST(self):
            if self.path != "/do-login":
                self.send_response(404); self.end_headers(); return
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(x.split("=", 1) for x in self.rfile.read(n).decode().split("&") if "=" in x)
            from urllib.parse import unquote_plus
            if unquote_plus(form.get("email", "")) == USER and unquote_plus(form.get("password", "")) == PASSWORD:
                self._send("", 302, [("Set-Cookie", "sid=ok; Path=/"), ("Location", "/members/index.html")])
            else:
                self._send(LOGIN_FORM.format(msg="Wrong login"))

        def do_GET(self):
            if self.path in JS_PAGES:
                return self._send(JS_PAGES[self.path])
            if self.path == "/login":
                return self._send(LOGIN_FORM.format(msg=""))
            if self.path in ("/members/index.html", "/members/p/1"):
                if not self._logged_in():
                    return self._send(LOGIN_FORM.format(msg="Please sign in"))
                return self._send(MEMBERS_LIST if self.path.endswith("index.html") else MEMBERS_P1)
            if self.path == "/captcha/index.html":
                return self._send(CAPTCHA_PAGE, 403)
            if self.path == "/robots.txt":
                if robots is None:
                    self.send_response(404); self.end_headers(); return
                body = robots.encode()
            elif self.path == "/private.html":
                self.send_response(302); self.send_header("Location", "http://169.254.169.254/latest/"); self.end_headers(); return
            elif self.path in PAGES:
                body = PAGES[self.path].encode()
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return H


def start_site(robots=None):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(robots))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
