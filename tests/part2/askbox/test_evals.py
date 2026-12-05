"""C-04: the eval suite itself, on the fixture. Fallback mode must pass every question; an LLM run that only
gets 429s records questions as 'skipped (rate limited)', not failed."""
import json
import tempfile
import unittest
from pathlib import Path

from part2.askbox.evals import __main__ as EV
from part2.askbox.evals import indep_sql as X
from part2.shared.config import LLMSettings
from tests.part2.askbox import fakes as F
from tests.part2.fixture_db import fixture

QUESTIONS = json.loads((Path(EV.__file__).parent / "questions.json").read_text(encoding="utf-8"))["questions"]


class EvalSuiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path, _ = fixture()
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_question_set_shape(self):
        self.assertTrue(25 <= len(QUESTIONS) <= 30, len(QUESTIONS))
        ids = [q["id"] for q in QUESTIONS]
        self.assertEqual(len(ids), len(set(ids)))
        templates = " ".join(q["template"] for q in QUESTIONS)
        self.assertIn("how did we do on protein bar this week?", templates)
        for needed in ("trick_unknown_city", "trick_date_after", "trick_unknown_brand", "trick_combined",
                       "trick_alias", "trick_partial_day", "trick_since", "trick_injection"):
            self.assertIn(needed, ids)

    def test_fallback_mode_passes_everything(self):
        summary, rows = EV.run(self.path, "fallback", None, QUESTIONS, 0, False, Path(self.tmp.name) / "r.json")
        failed = [(r["id"], r.get("fails")) for r in rows if r["status"] != "pass"]
        self.assertEqual(failed, [])
        self.assertEqual(summary["pass_rate"], 1.0)

    def test_llm_mode_rate_limited_is_skipped_not_failed(self):
        EV.RETRY_BASE_S, old = 0.0, EV.RETRY_BASE_S
        try:
            qs = QUESTIONS[:2]
            t = F.ScriptedTransport([F.rate_limited("60")] * (len(qs) * (EV.MAX_429_RETRIES + 1)))
            summary, rows = EV.run(self.path, "llm", LLMSettings("gemini", "k", None, "test"), qs, 0, False, None,
                                   transport=t)
        finally:
            EV.RETRY_BASE_S = old
        self.assertEqual([r["status"] for r in rows], ["skipped (rate limited)"] * 2)
        self.assertEqual((summary["scored"], summary["skipped"]), (0, 2))



class CoverageScopeCheckTest(unittest.TestCase):
    """D-45 eval tightening: an answer's "X of Y searches measured" must match the question's scope. The live rerun at
    b21cc0c appended whole-range coverage to narrower answers and to refusals; those shapes must now fail."""

    @classmethod
    def setUpClass(cls):
        cls.path, _ = fixture()
        cls.conn = X.connect(cls.path)
        cls.s = EV.subjects(cls.conn)
        P = cls.s["P"]
        ex, me, _ = X.coverage(cls.conn, P["first"], P["last"])
        cls.whole = f"Coverage: {me} of {ex} searches measured."

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def run_check(self, qid, answer):
        q = next(q for q in QUESTIONS if q["id"] == qid)
        if q.get("params"):
            q = {**q, "params": {k: EV.fill(v, self.s) for k, v in q["params"].items()}}
        e = EV.expect(q["expect"], self.conn, self.s, q)
        e["cov_pairs"] = EV.allowed_cov_pairs(self.conn, q["expect"], self.s, q)
        calls = [{"op": q["ops"][0]}] if q.get("ops") else []
        return [f for f in EV.check({"answer": answer, "tool_calls": calls}, e, q) if "coverage" in f]

    def test_whole_range_coverage_on_narrower_answers_fails(self):
        P, city = self.s["P"], self.s["city0"]
        tw = P["this_week"]
        ex, me, _ = X.coverage(self.conn, tw[0], tw[1])
        cex, cme, _ = X.coverage(self.conn, P["first"], P["last"], city=city)
        for qid, right in (("presence", f"{me} of {ex} searches measured."),
                           ("who_took_top", f"{me} of {ex} searches measured."),
                           ("sponsored_trend_city", f"{cme} of {cex} searches measured.")):
            self.assertEqual(self.run_check(qid, "Answer. " + right), [], qid)
            bad = self.run_check(qid, "Answer. " + self.whole)
            self.assertTrue(bad and "wrong scope" in bad[0], (qid, bad))

    def test_refusal_with_coverage_fails(self):
        for qid in ("trick_unknown_city", "trick_unknown_brand"):
            self.assertEqual(self.run_check(qid, "We don't have data for that."), [])
            bad = self.run_check(qid, "We don't have data for that. " + self.whole)
            self.assertTrue(bad and "refusal states coverage" in bad[0], (qid, bad))


if __name__ == "__main__":
    unittest.main()
