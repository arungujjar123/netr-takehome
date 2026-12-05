"""B-01/B-02: the crawler against a scripted fake server, one case per failure mode.

Each test runs the real Crawler in-process (no signal handlers), with fast
backoff, then checks fetch_log, crawl_tasks and the accepted tables.
"""
import io
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from part2.collector.crawler import DOC_DAY_RANGE, CrawlConfig, Crawler, crawl
from part2.quality.checks import run_quality
from part2.shared import contracts as c, db
from tests.part2.collector.fakeserver import DAY, STORES, FakeQuickShelf, Reply, make_rows, page_body

ONE = dict(stores=["T1"], keywords=["kw a"])


class CrawlerFakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="netr-b-"))
        self.db = self.tmp / "t.db"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def crawl(self, fake, timeout=2.0, **kw):
        out = io.StringIO()
        cfg = CrawlConfig(db_path=self.db, base_url=fake.url, rps=200, workers=kw.pop("workers", 3),
                          days=kw.pop("days", f"{DAY}:{DAY}"), timeout_s=timeout, backoff_base_s=0.01,
                          backoff_cap_s=0.02, preflight=kw.pop("preflight", False), progress_every_s=60,
                          install_signal_handlers=False, out=out, **kw)
        rc = crawl(cfg)
        self.output = out.getvalue()
        return rc

    def q(self, sql, *args):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def outcomes(self, page=1):
        return [r[0] for r in self.q("SELECT outcome FROM fetch_log WHERE page=? ORDER BY fetch_id", page)]

    def task(self, page=1):
        return self.q("SELECT state, attempts, last_outcome FROM crawl_tasks WHERE page=?", page)[0]

    def stored_rows(self, page=None):
        sql = "SELECT position, product_id, title, brand, price, mrp, in_stock, sponsored FROM serp_rows"
        rows = self.q(sql + (" WHERE page=?" if page else "") + " ORDER BY position", *([page] if page else []))
        return [tuple(r) for r in rows]

    def expected_rows(self, total, page=None):
        rows = make_rows("T1", "kw a", DAY, total)
        if page:
            rows = rows[(page - 1) * 8: page * 8]
        return [(r["position"], r["product_id"], r["title"], r["brand"], r["price"], r["mrp"],
                 int(r["in_stock"]), int(r["sponsored"])) for r in rows]

    def quality_status(self):
        conn = db.connect(self.db)
        try:
            rep = run_quality(conn)
        finally:
            conn.close()
        return rep.coverage[("T1", "kw a", DAY)]

    # ------------------------------------------------------------------
    def test_happy_path_follows_has_next(self):
        with FakeQuickShelf(totals=lambda s, k, d: 20) as f:
            self.assertEqual(self.crawl(f, **ONE), 0)
        self.assertEqual(self.q("SELECT page, state FROM crawl_tasks ORDER BY page"), [(1, "done"), (2, "done"), (3, "done")])
        self.assertEqual(self.stored_rows(), self.expected_rows(20))
        self.assertEqual(self.quality_status()[0], c.COMPLETE)

    def test_429_pauses_shared_limiter_and_is_not_an_attempt(self):
        script = lambda q, n: Reply(429, {"error": "rate_limited"}, {"Retry-After": "1"}) if n == 0 else None
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 5) as f:
            self.assertEqual(self.crawl(f, **ONE), 0)
            times = [t for t, p, q in f.calls if p == "/v1/search"]
        self.assertEqual(self.outcomes(), [c.RATE_LIMITED, c.OK])
        self.assertEqual(self.task(), ("done", 1, c.OK))            # the 429 didn't count
        self.assertGreaterEqual(times[1] - times[0], 0.95)          # Retry-After honoured

    def test_429_on_reference_endpoints(self):
        ref = lambda path, n: Reply(429, {"error": "rate_limited"}, {"Retry-After": "1"}) if n == 0 else None
        with FakeQuickShelf(ref_script=ref, totals=lambda s, k, d: 5) as f:
            self.assertEqual(self.crawl(f, **ONE), 0)
        ref_rows = self.q("SELECT outcome, detail FROM fetch_log WHERE page IS NULL ORDER BY fetch_id")
        self.assertEqual([r[0] for r in ref_rows], [c.RATE_LIMITED, c.OK, c.RATE_LIMITED, c.OK])
        self.assertEqual(len(self.q("SELECT * FROM stores")), len(STORES))

    def test_500_then_ok(self):
        script = lambda q, n: Reply(500, {"error": "internal"}) if n == 0 else None
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 5) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(), [c.SERVER_ERROR, c.OK])
        self.assertEqual(self.task(), ("done", 2, c.OK))

    def test_transient_cap(self):
        with FakeQuickShelf(script=lambda q, n: Reply(500, {"error": "internal"})) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.task(), ("gave_up", c.MAX_ATTEMPTS_TRANSIENT, c.SERVER_ERROR))
        self.assertEqual(self.quality_status()[0], c.FAILED)

    def test_persistent_502_small_cap_then_partial(self):
        script = lambda q, n: Reply(502, {"error": "upstream_unavailable"}) if q["page"] != "1" else None
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 20) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(2), [c.UPSTREAM_ERROR] * c.MAX_ATTEMPTS_PERSISTENT)
        self.assertEqual(self.task(2), ("gave_up", c.MAX_ATTEMPTS_PERSISTENT, c.UPSTREAM_ERROR))
        self.assertEqual(self.q("SELECT COUNT(*) FROM crawl_tasks WHERE page=3"), [(0,)])  # never planned
        st = self.quality_status()
        self.assertEqual(st[:3], (c.PARTIAL, 1, 0))
        self.assertEqual(self.stored_rows(), self.expected_rows(20, 1))

    def test_timeout_then_ok(self):
        script = lambda q, n: Reply(delay=1.5) if n == 0 else None
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 5) as f:
            # Reply(delay) with body None would be {}; only the first call is slow, and it times out
            self.crawl(f, timeout=0.4, **ONE)
        self.assertEqual(self.outcomes(), [c.TIMEOUT, c.OK])
        self.assertIsNone(self.q("SELECT http_status FROM fetch_log WHERE outcome='timeout'")[0][0])
        self.assertEqual(self.stored_rows(), self.expected_rows(5))

    def test_soft_empty_never_stored(self):
        def script(q, n):
            if n == 0:
                return Reply(200, {"store_id": q["store"], "keyword": q["keyword"], "day": q["day"],
                                   "page": int(q["page"]), "has_next": False, "results": []})
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 5) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(), [c.SOFT_EMPTY, c.OK])
        self.assertEqual(self.stored_rows(), self.expected_rows(5))
        self.assertEqual(self.quality_status()[0], c.COMPLETE)

    def test_soft_empty_forever_is_not_valid_empty(self):
        script = lambda q, n: Reply(200, {"store_id": q["store"], "keyword": q["keyword"], "day": q["day"],
                                          "page": 1, "has_next": False, "results": []})
        with FakeQuickShelf(script=script) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.task(), ("gave_up", c.MAX_ATTEMPTS_TRANSIENT, c.SOFT_EMPTY))
        self.assertEqual(self.q("SELECT COUNT(*) FROM serp_pages"), [(0,)])
        self.assertEqual(self.quality_status()[0], c.FAILED)

    def test_store_mismatch_never_stored_then_suspicious(self):
        def script(q, n):
            b = page_body("T2", q["keyword"], q["day"], int(q["page"]), 12)
            return Reply(200, b)
        with FakeQuickShelf(script=script) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(), [c.STORE_MISMATCH] * c.MAX_ATTEMPTS_PERSISTENT)
        self.assertEqual(self.q("SELECT COUNT(*) FROM serp_pages"), [(0,)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM serp_rows"), [(0,)])
        self.assertEqual(self.quality_status()[:3], (c.SUSPICIOUS, 0, 0))

    def test_malformed_never_stored(self):
        def bad_positions(q, n):
            b = page_body(q["store"], q["keyword"], q["day"], int(q["page"]), 12)
            b["results"][2]["position"] = 7
            return Reply(200, b)

        def bad_count(q, n):
            b = page_body(q["store"], q["keyword"], q["day"], int(q["page"]), 12)
            b["results"].pop()
            return Reply(200, b)

        def bad_has_next(q, n):
            b = page_body(q["store"], q["keyword"], q["day"], int(q["page"]), 12)
            b["has_next"] = False
            return Reply(200, b)

        for name, script in (("positions", bad_positions), ("count", bad_count), ("has_next", bad_has_next)):
            with self.subTest(name):
                for p in self.tmp.glob("t.db*"):
                    p.unlink()
                with FakeQuickShelf(script=script) as f:
                    self.crawl(f, **ONE)
                self.assertEqual(self.outcomes(), [c.MALFORMED] * c.MAX_ATTEMPTS_PERSISTENT)
                self.assertEqual(self.q("SELECT COUNT(*) FROM serp_rows"), [(0,)])
                self.assertEqual(self.quality_status()[0], c.SUSPICIOUS)

    def test_valid_empty(self):
        with FakeQuickShelf(totals=lambda s, k, d: 0) as f:
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(), [c.VALID_EMPTY])
        self.assertEqual(self.q("SELECT page, total, has_next FROM serp_pages"), [(1, 0, 0)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM serp_rows"), [(0,)])
        self.assertEqual(self.quality_status()[:3], (c.VALID_EMPTY, 1, 1))

    def test_bad_request_not_retried(self):
        with FakeQuickShelf(days=("2030-02-01",)) as f:          # the crawl day is unknown to the server
            self.crawl(f, **ONE)
        self.assertEqual(self.outcomes(), [c.BAD_REQUEST])
        self.assertEqual(self.task(), ("gave_up", 1, c.BAD_REQUEST))

    def test_rerun_is_idempotent_noop(self):
        snap = lambda: (self.q("SELECT * FROM serp_rows ORDER BY 1,2,3,4"), self.q("SELECT * FROM serp_pages ORDER BY 1,2,3,4"),
                        self.q("SELECT store_id, keyword, day, page, state, attempts FROM crawl_tasks ORDER BY 1,2,3,4"))
        with FakeQuickShelf(totals=lambda s, k, d: 20) as f:
            self.assertEqual(self.crawl(f), 0)
            first, n1 = snap(), len(f.search_calls())
            self.assertEqual(self.crawl(f), 0)
            self.assertEqual(len(f.search_calls()), n1, "second crawl fetched search pages")
        self.assertEqual(snap(), first)
        self.assertIn("nothing to do", self.output)
        self.assertEqual(len(first[2]), 2 * 2 * 3)

    def test_retry_gave_up_flag(self):
        broken = {"on": True}
        script = lambda q, n: Reply(502, {}) if broken["on"] and q["page"] == "2" else None
        with FakeQuickShelf(script=script, totals=lambda s, k, d: 20) as f:
            self.crawl(f, **ONE)
            self.assertEqual(self.task(2)[0], "gave_up")
            broken["on"] = False
            n = len(f.search_calls())
            self.crawl(f, **ONE)                                   # without the flag: untouched
            self.assertEqual(len(f.search_calls()), n)
            self.crawl(f, retry_gave_up=True, **ONE)
        self.assertEqual(self.q("SELECT page, state FROM crawl_tasks ORDER BY page"), [(1, "done"), (2, "done"), (3, "done")])
        self.assertEqual(self.stored_rows(), self.expected_rows(20))

    def test_stop_drains_and_marks_interrupted(self):
        slow_valid = lambda q, n: (time.sleep(0.15), None)[1]     # every page valid, but slow
        with FakeQuickShelf(script=slow_valid, totals=lambda s, k, d: 20) as f:
            out = io.StringIO()
            cr = Crawler(CrawlConfig(db_path=self.db, base_url=f.url, rps=20, workers=2, days=f"{DAY}:{DAY}",
                                     preflight=False, progress_every_s=60, install_signal_handlers=False, out=out))
            rc = {}
            t = threading.Thread(target=lambda: rc.setdefault("rc", cr.run()))
            t.start()
            time.sleep(0.6)
            cr.stop.set()
            t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(rc["rc"], 130)
        self.assertEqual(self.q("SELECT status FROM crawl_runs"), [("interrupted",)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM crawl_tasks WHERE state='in_flight'"), [(0,)])
        self.assertGreater(self.q("SELECT COUNT(*) FROM crawl_tasks WHERE state='pending'")[0][0], 0)

    def test_preflight(self):
        from part2.collector.crawler import day_range
        doc_days = day_range(*DOC_DAY_RANGE)
        with FakeQuickShelf(days=doc_days, totals=lambda s, k, d: 3) as f:
            self.assertEqual(self.crawl(f, preflight=True, days=None, **ONE), 0)
            self.assertIn("preflight:", self.output)
            pre = self.q("SELECT day, outcome FROM fetch_log WHERE detail LIKE 'preflight%' ORDER BY fetch_id")
            self.assertEqual([o for _, o in pre], [c.BAD_REQUEST, c.OK, c.OK, c.BAD_REQUEST])
            self.assertEqual(self.q("SELECT COUNT(*) FROM serp_pages")[0][0], len(doc_days))
        for p in self.tmp.glob("t.db*"):
            p.unlink()
        with FakeQuickShelf(days=doc_days[:-1], totals=lambda s, k, d: 3) as f:   # server lacks the last day
            self.assertEqual(self.crawl(f, preflight=True, days=None, **ONE), 2)
            self.assertIn("rejects", self.output)
            self.assertEqual(self.q("SELECT COUNT(*) FROM crawl_tasks"), [(0,)])


if __name__ == "__main__":
    unittest.main()
