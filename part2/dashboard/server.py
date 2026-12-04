"""Dashboard HTTP server: stdlib http.server, JSON endpoints (INTERFACES section 7), one static page."""
from __future__ import annotations

import json
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from part2.analytics.ops import Ops, ScopeError
from part2.dashboard import api

STATIC = Path(__file__).with_name("static")
MAX_BODY = 16 * 1024


def _q(qs, name):
    v = qs.get(name)
    return v[0].strip() if v and v[0].strip() else None


class Handler(BaseHTTPRequestHandler):
    server_version = "NetrDashboard/1"
    ops: Ops = None          # set by make_server
    ask_fn = None            # callable(question) -> dict

    def log_message(self, fmt, *args):  # quieter than the default; still one line per request
        if getattr(self.server, "verbose", True):
            super().log_message(fmt, *args)

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _guard(self, fn):
        try:
            self._send(200, fn())
        except ScopeError as e:
            self._send(400, {"error": str(e), "kind": "scope"})
        except FileNotFoundError as e:
            self._send(503, {"error": str(e), "kind": "no_database"})
        except Exception as e:  # never an HTML stack trace
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}", "kind": "internal"})

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        ops = self.ops
        routes = {
            "/api/summary": lambda: api.summary(ops, _q(qs, "day")),
            "/api/keywords": lambda: api.keywords(ops, _q(qs, "day")),
            "/api/stores": lambda: api.stores(ops, _q(qs, "day")),
            "/api/stock": lambda: api.stock(ops, _q(qs, "day")),
            "/api/competitors": lambda: api.competitors(ops, _q(qs, "day")),
            "/api/coverage": lambda: api.coverage(ops),
            "/api/series": lambda: api.series(ops, _q(qs, "metric"), _q(qs, "keyword"), _q(qs, "city"),
                                              _q(qs, "store")),
            "/api/scope": lambda: ops.list_scope(),
        }
        if u.path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if u.path in routes:
            return self._guard(routes[u.path])
        self._send(404, {"error": f"no such endpoint: {u.path}"})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/ask":
            return self._send(404, {"error": f"no such endpoint: {u.path}"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return self._send(400, {"error": "send a JSON body {\"question\": \"...\"} under 16 KB"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            question = str(body.get("question") or "").strip()
        except (ValueError, AttributeError):
            return self._send(400, {"error": "body must be JSON: {\"question\": \"...\"}"})
        if not question:
            return self._send(400, {"error": "question is empty"})
        self._guard(lambda: type(self).ask_fn(question))


def make_server(db_path=None, host="127.0.0.1", port=8000, ask_fn=None, verbose=True):
    ops = Ops(db_path)
    if ask_fn is None:
        from part2.askbox.agent import Asker
        asker = Asker(ops)
        ask_fn = asker.ask
    handler = type("BoundHandler", (Handler,), {"ops": ops, "ask_fn": staticmethod(ask_fn)})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.verbose = verbose
    return srv
