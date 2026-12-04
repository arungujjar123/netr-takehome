"""COORD-01 contract smoke test: schema.sql, db.py, contracts.py, config.py.

Runs anywhere with no network and no key:
    python -m unittest tests.integration.test_contract -v
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from part2.shared import config, contracts as c, db


def _try_insert(conn, sql, params):
    try:
        conn.execute(sql, params)
        return True
    except sqlite3.IntegrityError:
        return False


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_all_tables_exist(self):
        names = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(set(db.TABLES), names)

    def test_schema_version(self):
        self.assertEqual(self.conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)

    def test_schema_is_idempotent(self):
        self.conn.executescript(db.SCHEMA_PATH.read_text(encoding="utf-8"))

    def _check_vocab(self, sql, make_params, allowed):
        for value in sorted(allowed):
            self.assertTrue(_try_insert(self.conn, sql, make_params(value)), f"rejected valid value {value!r}")
        self.assertFalse(_try_insert(self.conn, sql, make_params("not_a_real_value")), "accepted a bogus value")

    def test_fetch_outcomes_match_contracts(self):
        self._check_vocab(
            "INSERT INTO fetch_log(outcome, fetched_at) VALUES (?, '2026-01-01T00:00:00Z')",
            lambda v: (v,), c.FETCH_OUTCOMES)

    def test_task_states_match_contracts(self):
        n = iter(range(1000))
        self._check_vocab(
            "INSERT INTO crawl_tasks(store_id, keyword, day, page, state) VALUES ('s','k','d',?,?)",
            lambda v: (next(n), v), c.TASK_STATES)

    def test_coverage_statuses_match_contracts(self):
        n = iter(range(1000))
        self._check_vocab(
            "INSERT INTO query_coverage(store_id, keyword, day, status, first_screen_ok, deep_ok) VALUES ('s','k',?,?,0,0)",
            lambda v: (str(next(n)), v), c.COVERAGE_STATUSES)

    def test_day_verdicts_match_contracts(self):
        n = iter(range(1000))
        self._check_vocab("INSERT INTO day_trust(day, verdict) VALUES (?, ?)",
                          lambda v: (str(next(n)), v), c.DAY_VERDICTS)

    def test_run_statuses_and_severities_match_contracts(self):
        self._check_vocab("INSERT INTO crawl_runs(started_at, status) VALUES ('t', ?)",
                          lambda v: (v,), c.RUN_STATUSES)
        self._check_vocab("INSERT INTO check_results(severity) VALUES (?)",
                          lambda v: (v,), c.SEVERITIES)

    def test_contract_sets_are_consistent(self):
        self.assertTrue(c.ACCEPTED_OUTCOMES <= c.FETCH_OUTCOMES)
        self.assertTrue(c.TRANSIENT_OUTCOMES <= c.FETCH_OUTCOMES)
        self.assertTrue(c.PERSISTENT_LOOKING_OUTCOMES <= c.FETCH_OUTCOMES)
        self.assertFalse(c.ACCEPTED_OUTCOMES & (c.TRANSIENT_OUTCOMES | c.PERSISTENT_LOOKING_OUTCOMES))
        self.assertIn(c.VALID_EMPTY, c.COVERAGE_STATUSES)
        self.assertEqual(c.MAX_TOTAL, 24)

    def test_serp_rows_primary_key_prevents_duplicates(self):
        row = ("S", "k", "2026-01-01", 1, 1, "P", "t", "b", 1, 1, 1, 0, 1)
        sql = "INSERT INTO serp_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
        self.conn.execute(sql, row)
        self.assertFalse(_try_insert(self.conn, sql, row))

    def test_raw_response_needs_fetch_log_row(self):
        self.assertFalse(_try_insert(self.conn, "INSERT INTO raw_responses(fetch_id, body) VALUES (999, '{}')", ()))


class TransactionTest(unittest.TestCase):
    def test_rollback_on_error_and_commit_on_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            conn = db.connect(path)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            with self.assertRaises(RuntimeError):
                with db.transaction(conn):
                    conn.execute("INSERT INTO keywords VALUES ('a', 1)")
                    raise RuntimeError("simulated crash mid-transaction")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM keywords").fetchone()[0], 0)
            with db.transaction(conn):
                conn.execute("INSERT INTO keywords VALUES ('a', 1)")
            ro = db.connect(path, readonly=True)
            self.assertEqual(ro.execute("SELECT COUNT(*) FROM keywords").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                ro.execute("INSERT INTO keywords VALUES ('b', 2)")
            ro.close()
            conn.close()


class ConfigTest(unittest.TestCase):
    def test_no_key_means_fallback(self):
        self.assertEqual(config.select_llm({}).provider, config.FALLBACK)

    def test_selection_order_gemini_anthropic_openai(self):
        all_keys = {"GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o"}
        self.assertEqual(config.select_llm(all_keys).provider, "gemini")
        self.assertEqual(config.select_llm({"ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o"}).provider, "anthropic")
        self.assertEqual(config.select_llm({"OPENAI_API_KEY": "o"}).provider, "openai")

    def test_explicit_provider_wins(self):
        env = {"GEMINI_API_KEY": "g", "OPENAI_API_KEY": "o", "NETR_LLM_PROVIDER": "openai", "NETR_LLM_MODEL": "m"}
        s = config.select_llm(env)
        self.assertEqual((s.provider, s.api_key, s.model), ("openai", "o", "m"))

    def test_explicit_provider_without_key_falls_back(self):
        s = config.select_llm({"NETR_LLM_PROVIDER": "anthropic", "GEMINI_API_KEY": "g"})
        self.assertEqual(s.provider, config.FALLBACK)
        self.assertIn("ANTHROPIC_API_KEY", s.reason)

    def test_unknown_provider_falls_back(self):
        self.assertEqual(config.select_llm({"NETR_LLM_PROVIDER": "nope", "GEMINI_API_KEY": "g"}).provider,
                         config.FALLBACK)

    def test_key_never_in_repr(self):
        s = config.select_llm({"GEMINI_API_KEY": "secret-value-123"})
        self.assertNotIn("secret-value-123", repr(s))
        self.assertNotIn("secret-value-123", repr(config.get_settings({"GEMINI_API_KEY": "secret-value-123"})))

    def _load(self, data: bytes):
        import contextlib, io, os
        name = "NETR_TEST_DOTENV_KEY"
        os.environ.pop(name, None)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / ".env"
            p.write_bytes(data)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                config.load_dotenv(p)
        return os.environ.pop(name, None), err.getvalue()

    def test_dotenv_encodings_from_windows_editors(self):
        line = "# comment\nNETR_TEST_DOTENV_KEY=abc123\n"
        cases = {
            "utf-8": line.encode("utf-8"),
            "utf-8 BOM (PS 5.1 Set-Content -Encoding utf8)": b"\xef\xbb\xbf" + line.encode("utf-8"),
            "utf-16 LE BOM (PS 5.1 '>')": line.encode("utf-16"),
            "utf-8 CRLF": line.replace("\n", "\r\n").encode("utf-8"),
        }
        for label, data in cases.items():
            value, err = self._load(data)
            self.assertEqual(value, "abc123", label)
            self.assertEqual(err, "", label)

    def test_dotenv_undecodable_warns_and_never_crashes_or_leaks(self):
        value, err = self._load(b"NETR_TEST_DOTENV_KEY=\xff\xfa\xfb secret-ish\n")
        self.assertIsNone(value)
        self.assertIn("ignoring it", err)
        self.assertNotIn("secret-ish", err)

    def test_settings_defaults(self):
        s = config.get_settings({})
        self.assertEqual(s.base_url, "http://127.0.0.1:8765")
        self.assertTrue(s.db_path.is_absolute())
        self.assertFalse(s.llm_evals or s.slow_tests)


if __name__ == "__main__":
    unittest.main()
