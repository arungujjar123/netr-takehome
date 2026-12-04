"""C-04: the eval suite itself, on the fixture. Fallback mode must pass every question; an LLM run that only
gets 429s records questions as 'skipped (rate limited)', not failed."""
import json
import tempfile
import unittest
from pathlib import Path

from part2.askbox.evals import __main__ as EV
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


if __name__ == "__main__":
    unittest.main()
