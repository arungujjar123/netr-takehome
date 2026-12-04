"""COORD-02: the fixture database is internally consistent and matches its manifest.

Builds a fresh fixture in a temp dir (a few seconds). Expectations come from the
manifest, serp() and the DB itself; nothing scenario-specific is hardcoded (D-25).
"""
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import quickshelf_mock as qm
from part2.shared import contracts as c, db
from tests.fixtures import build_fixture_db as fx


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = Path(cls.tmp.name) / "fixture.db"
        cls.manifest = fx.build(cls.path, seed=7, verbose=False)
        cls.conn = db.connect(cls.path, readonly=True)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()

    def q(self, sql, *args):
        return self.conn.execute(sql, args).fetchall()

    def test_manifest_written_next_to_db(self):
        on_disk = json.loads((self.path.parent / "fixture_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk, self.manifest)

    def test_all_six_statuses_present(self):
        present = {r[0] for r in self.q("SELECT DISTINCT status FROM query_coverage")}
        self.assertEqual(present, set(c.COVERAGE_STATUSES))

    def test_every_case_has_expected_status(self):
        for case in self.manifest["cases"]:
            row = self.q("SELECT status FROM query_coverage WHERE store_id=? AND keyword=? AND day=?",
                         case["store_id"], case["keyword"], case["day"])
            self.assertEqual(row[0][0], case["expected_status"], case)

    def test_one_coverage_row_per_store_keyword_day(self):
        expected = self.q("SELECT (SELECT COUNT(*) FROM stores) * (SELECT COUNT(*) FROM keywords)")[0][0] * len(qm.DAYS)
        self.assertEqual(self.q("SELECT COUNT(*) FROM query_coverage")[0][0], expected)

    def test_accepted_pages_equal_serp_ground_truth(self):
        pages = self.q("SELECT store_id, keyword, day, page, total FROM serp_pages")
        self.assertTrue(pages)
        for store, kw, day, page, total in pages:
            truth = qm.serp(store, kw, day)
            self.assertEqual(total, len(truth))
            want = [(r["position"], r["product_id"], r["price"], int(r["in_stock"]), int(r["sponsored"]))
                    for r in truth[(page - 1) * c.PAGE_SIZE: page * c.PAGE_SIZE]]
            got = [tuple(r) for r in self.q(
                "SELECT position, product_id, price, in_stock, sponsored FROM serp_rows"
                " WHERE store_id=? AND keyword=? AND day=? AND page=? ORDER BY position", store, kw, day, page)]
            self.assertEqual(got, want, (store, kw, day, page))

    def test_rows_only_from_accepted_attempts(self):
        bad = self.q("SELECT COUNT(*) FROM serp_rows r JOIN fetch_log f USING(fetch_id) WHERE f.outcome NOT IN ('ok','valid_empty')")
        self.assertEqual(bad[0][0], 0)
        for case in self.manifest["cases"]:
            if case["expected_status"] in (c.FAILED, c.SUSPICIOUS, c.NOT_COLLECTED):
                n = self.q("SELECT COUNT(*) FROM serp_rows WHERE store_id=? AND keyword=? AND day=?",
                           case["store_id"], case["keyword"], case["day"])[0][0]
                self.assertEqual(n, 0, case)

    def test_every_attempt_has_raw_evidence(self):
        orphans = self.q("SELECT COUNT(*) FROM fetch_log f LEFT JOIN raw_responses r USING(fetch_id) WHERE r.fetch_id IS NULL")
        self.assertEqual(orphans[0][0], 0)

    def test_soft_empty_never_stored_as_empty(self):
        for case in self.manifest["cases"]:
            if case["case"].startswith("soft_empty"):
                outcomes = [r[0] for r in self.q(
                    "SELECT outcome FROM fetch_log WHERE store_id=? AND keyword=? AND day=? AND page=1 ORDER BY attempt",
                    case["store_id"], case["keyword"], case["day"])]
                self.assertEqual(outcomes[0], c.SOFT_EMPTY)
                self.assertIn(outcomes[-1], c.ACCEPTED_OUTCOMES)

    def test_valid_empty_list_matches_serp(self):
        for store, kw, day in self.manifest["valid_empty"]:
            self.assertEqual(qm.serp(store, kw, day), [])

    def test_aliases_are_supported_by_nonempty_evidence(self):
        aliased = {a["store_id"]: a["canonical_store_id"] for a in self.manifest["aliases"]}
        self.assertTrue(aliased)
        rows = dict(self.q("SELECT store_id, canonical_store_id FROM store_aliases"))
        for s, canon in rows.items():
            self.assertEqual(canon, aliased.get(s, s))
        for ev in self.manifest["alias_evidence"]:
            self.assertGreaterEqual(ev["compared"], c.ALIAS_MIN_SHARED_NONEMPTY_QUERIES)
            self.assertGreaterEqual(ev["identical"] / ev["compared"], c.ALIAS_MIN_IDENTICAL_SHARE)

    def test_day_trust_rule(self):
        """INTERFACES 4.4 recomputed independently from query_coverage over canonical stores."""
        canon = sorted({r[0] for r in self.q("SELECT canonical_store_id FROM store_aliases")})
        marks = ",".join("?" * len(canon))
        for day, verdict, fs, deep, _ in self.q("SELECT * FROM day_trust"):
            n, fs_ok, deep_ok, susp = self.q(
                f"SELECT COUNT(*), SUM(first_screen_ok), SUM(deep_ok), SUM(status='suspicious') FROM query_coverage"
                f" WHERE day=? AND store_id IN ({marks})", day, *canon)[0]
            self.assertAlmostEqual(fs, fs_ok / n, places=3)
            self.assertAlmostEqual(deep, deep_ok / n, places=3)
            if fs_ok / n < c.DAY_UNTRUSTED_BELOW_FIRST_SCREEN:
                want = c.UNTRUSTED
            elif min(fs_ok, deep_ok) / n >= c.DAY_TRUSTED_MIN_COVERAGE and susp == 0:
                want = c.TRUSTED
            else:
                want = c.DEGRADED
            self.assertEqual(verdict, want, day)
        suspicious_day = next(x["day"] for x in self.manifest["cases"] if x["expected_status"] == c.SUSPICIOUS)
        self.assertEqual(self.q("SELECT verdict FROM day_trust WHERE day=?", suspicious_day)[0][0], c.DEGRADED)

    def test_deterministic_for_same_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            again = fx.build(Path(tmp) / "f.db", seed=7, verbose=False)
        self.assertEqual(again, self.manifest)

    def test_task_states_follow_contract(self):
        counts = Counter(r[0] for r in self.q("SELECT state FROM crawl_tasks"))
        self.assertTrue(set(counts) <= c.TASK_STATES)
        self.assertIn(c.GAVE_UP, counts)


if __name__ == "__main__":
    unittest.main()
