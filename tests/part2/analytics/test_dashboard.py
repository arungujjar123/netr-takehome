"""C-02: every dashboard endpoint (INTERFACES section 7) over a real socket, on the fixture DB.

Values are checked against independent SQL; the unmeasured cells come from the manifest (D-25).
"""
import json
import threading
import unittest
import urllib.error
import urllib.request

from part2.askbox.agent import Asker
from part2.askbox.evals import indep_sql as X
from part2.dashboard.server import make_server
from part2.shared.config import select_llm
from tests.part2.fixture_db import fixture


class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path, cls.manifest = fixture()
        cls.srv = make_server(cls.path, "127.0.0.1", 0, ask_fn=None, verbose=False)
        # force the deterministic ask-box: tests must not depend on a key (INTERFACES section 2)
        cls.srv.RequestHandlerClass.ask_fn = staticmethod(Asker(cls.srv.RequestHandlerClass.ops,
                                                                select_llm({})).ask)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.conn = X.connect(cls.path)
        cls.P = X.periods(cls.conn)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.conn.close()

    def get(self, path, expect=200):
        try:
            with urllib.request.urlopen(self.base + path, timeout=30) as r:
                self.assertEqual(r.status, expect, path)
                body = r.read()
                return json.loads(body) if r.headers.get_content_type() == "application/json" else body
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, expect, path)
            return json.loads(e.read())

    def post(self, path, payload, expect=200):
        data = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                self.assertEqual(r.status, expect)
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, expect, path)
            return json.loads(e.read())

    def test_page(self):
        html = self.get("/")
        self.assertIn(b"<!DOCTYPE html>", html)
        for marker in (b'id="headline"', b'id="tiles"', b'id="kw"', b'id="st"', b'id="stock"', b'id="comp"',
                       b'id="trust"', b'id="askform"', b"How we got this"):
            self.assertIn(marker, html)
        # order of sections per the C-02 brief
        order = [html.index(m) for m in (b'id="headline"', b'id="tiles"', b'id="kw"', b'id="st"', b'id="stock"',
                                         b'id="comp"', b'id="trust"')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn(b"combined visibility", html.lower())

    def test_summary(self):
        D = self.P["D"]
        s = self.get("/api/summary")
        self.assertEqual(s["day"], D)
        for m in ("organic_share", "sponsored_share"):
            self.assertAlmostEqual(s["kpis"][m]["value"], X.metric(self.conn, m, D, D), delta=1e-4)
            base = X.metric(self.conn, m, X.shift(D, -7), X.shift(D, -1))
            self.assertAlmostEqual(s["kpis"][m]["baseline"], base, delta=1e-4)
        self.assertNotIn("combined", json.dumps(s["kpis"]))
        e, me, _ = X.coverage(self.conn, D, D)
        self.assertEqual((s["coverage"]["expected_obs"], s["coverage"]["measured_obs"]), (e, me))
        self.assertTrue(s["headline"]["message"])
        self.assertEqual(len(s["series"]["organic_share"]), min(14, len(X.days(self.conn))))

    def test_partial_day_shows_unmeasured_cells(self):
        day, store, kw, status = X.partial_day(self.conn)
        for ep in ("summary", "keywords"):
            body = self.get(f"/api/{ep}?day={day}")
            cov = body["coverage"]
            self.assertLess(cov["measured_obs"], cov["expected_obs"], ep)
            cells = {(c["store_id"], c["keyword"], c["day"], c["status"]) for c in cov["not_measured"]}
            self.assertIn((store, kw, day, status), cells, ep)
        st = self.get(f"/api/stores?day={day}")
        row = next(r for r in st["rows"] if r["store_id"] == store)
        self.assertIn((store, kw, day), {(c["store_id"], c["keyword"], c["day"]) for c in row["coverage"]["not_measured"]})

    def test_keywords(self):
        D = self.P["D"]
        k = self.get(f"/api/keywords?day={D}")
        self.assertEqual([r["keyword"] for r in k["rows"]], X.keywords_by_volume(self.conn))
        for r in k["rows"]:
            for key in ("weight", "organic_share", "sponsored_share", "best_organic_position", "coverage"):
                self.assertIn(key, r)
            self.assertIn("delta_pp", r["organic_share"])
            want = X.metric(self.conn, "organic_share", D, D, keywords=[r["keyword"]])
            if want is None:
                self.assertIsNone(r["organic_share"]["value"])
                self.assertTrue(r["organic_share"]["reason"])
            else:
                self.assertAlmostEqual(r["organic_share"]["value"], want, delta=1e-4)

    def test_stores(self):
        D = self.P["D"]
        s = self.get("/api/stores")
        self.assertEqual([r["store_id"] for r in s["rows"]], X.canonical_stores(self.conn))
        alias = X.aliased_store(self.conn)
        self.assertIn(alias[0], next(r for r in s["rows"] if r["store_id"] == alias[1])["aliases"])
        for r in s["rows"]:
            want = X.metric(self.conn, "organic_share", D, D, stores=[r["store_id"]])
            self.assertAlmostEqual(r["organic_share"]["value"], want, delta=1e-4)

    def test_stock(self):
        D = self.P["D"]
        st = self.get("/api/stock")
        want = X.stock_streaks(self.conn, D)
        got = {(i["product_id"], i["store_id"]) for i in st["value"]["alerts"] + st["value"]["watch"]}
        self.assertEqual(got, set(want))
        for i in st["value"]["alerts"]:
            self.assertEqual(i["since"], want[(i["product_id"], i["store_id"])][1])

    def test_competitors(self):
        c = self.get("/api/competitors")
        a, b = self.P["this_week"], self.P["last_week"]
        for kind in ("organic", "sponsored"):
            g = X.biggest_gainer(self.conn, kind, a, b)
            if g and g[1] > 0:
                self.assertEqual(c["kinds"][kind]["top_gainer"], g[0])
            self.assertTrue(c["kinds"][kind]["brands"])

    def test_coverage(self):
        c = self.get("/api/coverage")
        days = X.days(self.conn)
        self.assertEqual([d["day"] for d in c["value"]["days"]], days)
        self.assertEqual({(n["store_id"], n["keyword"], n["day"]) for n in c["value"]["not_measured"]},
                         {tuple(r[:3]) for r in X.not_measured_cells(self.conn, days[0], days[-1])})
        self.assertEqual([a["store_id"] for a in c["value"]["aliases"]], [X.aliased_store(self.conn)[0]])

    def test_series(self):
        city = X.cities(self.conn)[0]
        kw = X.keywords_by_volume(self.conn)[0]
        s = self.get(f"/api/series?metric=sponsored_share&keyword={kw.replace(' ', '%20')}&city={city}")
        self.assertEqual(s["op"], "daily_series")
        for p in s["value"]["points"]:
            want = X.metric(self.conn, "sponsored_share", p["day"], p["day"], keywords=[kw], city=city)
            if want is None:
                self.assertIsNone(p["value"])
            else:
                self.assertAlmostEqual(p["value"], want, delta=1e-4)

    def test_scope_and_errors(self):
        self.assertEqual(self.get("/api/scope")["op"], "list_scope")
        last = X.days(self.conn)[-1]
        err = self.get(f"/api/summary?day={X.shift(last, 1)}", expect=400)
        self.assertIn("don't have data", err["error"])
        self.get("/api/series?metric=combined", expect=400)
        self.get("/api/nope", expect=404)

    def test_ask(self):
        r = self.post("/api/ask", {"question": "how did we do on protein bar this week?"})
        for k in ("answer", "mode", "provider", "model", "tool_calls", "verified", "unverified_numbers"):
            self.assertIn(k, r)
        self.assertEqual(r["mode"], "fallback")
        self.assertTrue(r["verified"])
        self.assertTrue(r["tool_calls"] and r["tool_calls"][0]["op"] == "visibility")
        # P1-a through the page's own ask box: an unknown lowercase brand is refused, not answered for Peakfuel
        brands = {b.lower() for b in self.get("/api/scope")["value"]["brands"]}
        fake = next(b for b in ("kelloggs", "zorbix", "quillon") if b not in brands)
        r = self.post("/api/ask", {"question": f"how is {fake} doing?"})
        self.assertIn("don't have data", r["answer"])
        self.assertNotIn("%", r["answer"])
        self.post("/api/ask", {"question": ""}, expect=400)
        self.post("/api/ask", b"not json", expect=400)


if __name__ == "__main__":
    unittest.main()
