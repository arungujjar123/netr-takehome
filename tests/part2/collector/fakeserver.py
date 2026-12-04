"""A tiny scripted QuickShelf look-alike for unit tests (no network beyond 127.0.0.1).

All IDs here are synthetic test values, unrelated to the mock's scenarios.
A `script(params, n)` callable decides each /v1/search response, where `n` is
how many times that exact (store, keyword, day, page) was requested before.
It returns None (serve the valid page) or a Reply.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

STORES = [{"store_id": "T1", "name": "Test One", "city": "Testville", "lat": 1.0, "lng": 2.0},
          {"store_id": "T2", "name": "Test Two", "city": "Testville", "lat": 1.5, "lng": 2.5}]
KEYWORDS = [{"keyword": "kw a", "monthly_searches": 100}, {"keyword": "kw b", "monthly_searches": 50}]
DAY = "2030-01-15"


def make_rows(store, keyword, day, total):
    return [{"position": i, "product_id": f"X{store}{keyword}{i}".replace(" ", ""), "title": f"Item {i}",
             "brand": "BrandA" if i % 2 else "BrandB", "price": 100 + i, "mrp": 120 + i,
             "in_stock": i % 3 != 0, "sponsored": i in (1, 5)} for i in range(1, total + 1)]


def page_body(store, keyword, day, page, total):
    rows = make_rows(store, keyword, day, total)
    return {"store_id": store, "keyword": keyword, "day": day, "page": page, "total": total,
            "has_next": page * 8 < total, "results": rows[(page - 1) * 8: page * 8]}


@dataclass
class Reply:
    status: int = 200
    body: object = None            # dict -> JSON; bytes -> raw; None -> {}
    headers: dict = field(default_factory=dict)
    delay: float = 0.0


class FakeQuickShelf:
    def __init__(self, script=None, totals=None, days=(DAY,), stores=STORES, keywords=KEYWORDS, ref_script=None):
        self.script = script or (lambda q, n: None)
        self.ref_script = ref_script or (lambda path, n: None)
        self.totals = totals or (lambda s, k, d: 12)
        self.days = set(days)
        self.stores, self.keywords = stores, keywords
        self.calls = []                 # (monotonic time, path, params)
        self.counts = {}
        self.lock = threading.Lock()
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, r: Reply):
                if r.delay:
                    time.sleep(r.delay)
                b = r.body if isinstance(r.body, bytes) else json.dumps(r.body if r.body is not None else {}).encode()
                try:
                    self.send_response(r.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    for k, v in r.headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(b)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                with fake.lock:
                    key = (u.path, tuple(sorted(q.items())))
                    n = fake.counts.get(key, 0)
                    fake.counts[key] = n + 1
                    fake.calls.append((time.monotonic(), u.path, q))
                if u.path in ("/v1/stores", "/v1/keywords"):
                    r = fake.ref_script(u.path, n)
                    if r is None:
                        r = Reply(200, {"stores": fake.stores} if u.path == "/v1/stores" else {"keywords": fake.keywords})
                    return self._send(r)
                if u.path != "/v1/search":
                    return self._send(Reply(404, {"error": "not_found"}))
                try:
                    page = int(q.get("page", "1"))
                except ValueError:
                    return self._send(Reply(400, {"error": "bad_page"}))
                if (q.get("store") not in {s["store_id"] for s in fake.stores}
                        or q.get("keyword") not in {k["keyword"] for k in fake.keywords}
                        or q.get("day") not in fake.days or not 1 <= page <= 3):
                    return self._send(Reply(400, {"error": "bad_request"}))
                r = fake.script(q, n)
                if r is None:
                    r = Reply(200, page_body(q["store"], q["keyword"], q["day"], page,
                                             fake.totals(q["store"], q["keyword"], q["day"])))
                return self._send(r)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    def search_calls(self, **match):
        return [q for _, p, q in self.calls if p == "/v1/search" and all(q.get(k) == str(v) for k, v in match.items())]
