"""B-04: part2.quality reproduces the fixture manifest, and its rules hold on synthetic edge cases."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from part2.quality.checks import day_verdict, run_quality
from part2.shared import contracts as c, db
from tests.fixtures.build_fixture_db import build
from tests.part2.quality.generic import assert_generic_quality


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="netr-q-"))
        cls.db = cls.tmp / "fixture.db"
        cls.manifest = build(cls.db, verbose=False)
        conn = sqlite3.connect(cls.db)
        cls.reference = {t: sorted(conn.execute(f"SELECT * FROM {t}").fetchall())
                         for t in ("query_coverage", "store_aliases", "day_trust")}
        conn.close()
        conn = db.connect(cls.db)
        for t in ("query_coverage", "store_aliases", "day_trust", "check_results"):
            conn.execute(f"DELETE FROM {t}")          # prove we rebuild them, not reuse the fixture's
        cls.report = run_quality(conn)
        cls.conn = conn

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def status(self, s, k, d):
        return self.conn.execute("SELECT status FROM query_coverage WHERE store_id=? AND keyword=? AND day=?",
                                 (s, k, d)).fetchone()[0]

    def test_every_manifest_case(self):
        self.assertTrue(self.manifest["cases"])
        for case in self.manifest["cases"]:
            with self.subTest(case["case"]):
                self.assertEqual(self.status(case["store_id"], case["keyword"], case["day"]), case["expected_status"])

    def test_all_six_statuses_and_full_grid(self):
        got = {r[0] for r in self.conn.execute("SELECT DISTINCT status FROM query_coverage")}
        self.assertEqual(got, set(c.COVERAGE_STATUSES))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM query_coverage").fetchone()[0],
                         self.manifest["counts"]["queries"])

    def test_query_coverage_matches_reference_exactly(self):
        mine = sorted(tuple(r) for r in self.conn.execute("SELECT * FROM query_coverage"))
        self.assertEqual(mine, self.reference["query_coverage"])

    def test_valid_empty_and_aliases_and_days(self):
        ve = {tuple(r[:3]) for r in self.conn.execute("SELECT * FROM query_coverage WHERE status='valid_empty'")}
        self.assertEqual(ve, {tuple(x) for x in self.manifest["valid_empty"]})
        aliases = {r[0]: r[1] for r in self.conn.execute(
            "SELECT store_id, canonical_store_id FROM store_aliases WHERE store_id <> canonical_store_id")}
        self.assertEqual(aliases, {a["store_id"]: a["canonical_store_id"] for a in self.manifest["aliases"]})
        self.assertEqual(dict(self.conn.execute("SELECT day, verdict FROM day_trust").fetchall()),
                         self.manifest["day_verdicts"])

    def test_generic_rules(self):
        stores = [r[0] for r in self.conn.execute("SELECT store_id FROM stores")]
        assert_generic_quality(self, self.conn, stores)

    def test_checks_written(self):
        names = {r[0] for r in self.conn.execute("SELECT DISTINCT check_name FROM check_results")}
        self.assertTrue({"unexpected_empty", "total_changed_between_retries", "row_count_outlier",
                         "suspicious_later_page", "storage_integrity"} <= names)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM check_results WHERE severity='fail'").fetchone()[0], 0)


class RuleTest(unittest.TestCase):
    def test_day_verdict_thresholds(self):
        self.assertEqual(day_verdict(0.79, 1.0, 0), c.UNTRUSTED)
        self.assertEqual(day_verdict(0.99, 0.985, 0), c.TRUSTED)        # a few partial queries can still be trusted
        self.assertEqual(day_verdict(1.0, 0.97, 0), c.DEGRADED)         # deep coverage too low
        self.assertEqual(day_verdict(1.0, 1.0, 1), c.DEGRADED)          # any suspicious query
        self.assertEqual(day_verdict(0.80, 0.5, 0), c.DEGRADED)


class SyntheticTest(unittest.TestCase):
    """Small hand-built crawls for the rules the fixture can't reach."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="netr-q2-"))
        self.conn = db.connect(self.tmp / "s.db")
        self.fid = 0

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def page(self, s, k, d, page, total, rows, state="done", outcome="ok", body=None):
        self.fid += 1
        self.conn.execute("INSERT INTO fetch_log VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (self.fid, 1, s, k, d, page, 1, 200, outcome, None, 5, "t"))
        self.conn.execute("INSERT INTO raw_responses VALUES (?,?,?)",
                          (self.fid, "{}", json.dumps(body if body is not None else {"total": total})))
        self.conn.execute("INSERT OR REPLACE INTO crawl_tasks VALUES (?,?,?,?,?,?,?,?)",
                          (s, k, d, page, state, 1, outcome, "t"))
        if state == "done":
            self.conn.execute("INSERT INTO serp_pages VALUES (?,?,?,?,?,?,?)", (s, k, d, page, total, int(page * 8 < total), self.fid))
            for pos, pid in rows:
                self.conn.execute("INSERT INTO serp_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (s, k, d, pos, page, pid, "t", "b", 10, 10, 1, 0, self.fid))

    def ref(self, stores, keywords):
        self.conn.executemany("INSERT INTO stores VALUES (?,?,?,?,?)", [(s, s, "X", 0, 0) for s in stores])
        self.conn.executemany("INSERT INTO keywords VALUES (?,?)", [(k, 1) for k in keywords])

    def test_shared_empty_results_do_not_make_aliases(self):
        """D-18: stores identical only on empty queries are not aliases."""
        kws = [f"k{i}" for i in range(3)]
        days = [f"2030-01-{d:02d}" for d in range(1, 15)]
        self.ref(["A", "B"], kws)
        for s in ("A", "B"):
            for k in kws:
                for d in days:
                    if k == "k0":
                        self.page(s, k, d, 1, 0, [], outcome="valid_empty")          # 14 shared empties
                    else:
                        self.page(s, k, d, 1, 1, [(1, f"{s}{k}{d}")])                  # different products
        rep = run_quality(self.conn)
        self.assertEqual(rep.canonical, {"A": "A", "B": "B"})

    def test_identical_nonempty_queries_make_aliases(self):
        kws = [f"k{i}" for i in range(2)]
        days = [f"2030-01-{d:02d}" for d in range(1, 15)]
        self.ref(["A", "B", "C"], kws)
        for s in ("A", "B", "C"):
            for k in kws:
                for d in days:
                    self.page(s, k, d, 1, 1, [(1, f"{'X' if s != 'C' else 'C'}{k}{d}")])
        rep = run_quality(self.conn)
        self.assertEqual(rep.canonical, {"A": "A", "B": "A", "C": "C"})

    def test_total_changed_and_unexpected_empty_warn(self):
        self.ref(["A"], ["k"])
        self.page("A", "k", "2030-01-01", 1, 0, [], state="gave_up", outcome="malformed", body={"total": 3})
        self.conn.execute("DELETE FROM crawl_tasks")
        self.page("A", "k", "2030-01-01", 1, 0, [], outcome="valid_empty", body={"total": 0})
        self.page("A", "k", "2030-01-02", 1, 1, [(1, "p")])
        rep = run_quality(self.conn)
        warns = {x[1] for x in rep.checks if x[2] == "warn"}
        self.assertIn("total_changed_between_retries", warns)
        self.assertIn("unexpected_empty", warns)

    def test_missing_is_not_collected_never_zero(self):
        self.ref(["A", "B"], ["k"])
        self.page("A", "k", "2030-01-01", 1, 1, [(1, "p")])
        rep = run_quality(self.conn)
        self.assertEqual(rep.coverage["B", "k", "2030-01-01"][:3], (c.NOT_COLLECTED, 0, 0))
        self.assertIsNone(rep.coverage["B", "k", "2030-01-01"][3])   # total unknown, not 0


if __name__ == "__main__":
    unittest.main()
