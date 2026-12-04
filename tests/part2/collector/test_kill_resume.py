"""B-02 kill test (D-20, D-27): hard-kill the real crawler 3 times, restart, let it finish.

Runs `python -m part2.collector crawl` as a subprocess against `quickshelf_mock.py`
on a spare port, kills it with Popen.kill() (SIGKILL on POSIX, TerminateProcess
on Windows) at 3 random points, restarts it, and lets the last run finish.

Default suite: scoped to 2 stores picked at random from /v1/stores at run time.
NETR_SLOW_TESTS=1: the full crawl (every store), about 10-12 minutes.

Asserts:
  1. every accepted page's rows equal quickshelf_mock.serp() sliced to that page, and
     every expected page is done or gave_up (or follows a gave_up page, so it was never planned);
  2. no page was fetched again after it was accepted (fetch_log), across all restarts;
  3. no orphan rows: every row/page has its accepted fetch_log entry and raw response.
Then runs part2.quality and checks it generically (INTERFACES section 9).
"""
import json
import math
import os
import random
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import shutil
import unittest
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import quickshelf_mock as qm  # noqa: E402  test-only ground truth
from part2.collector.crawler import DOC_DAY_RANGE, day_range  # noqa: E402
from part2.shared import contracts as c  # noqa: E402
from tests.part2.quality.generic import assert_generic_quality  # noqa: E402

SLOW = (os.environ.get("NETR_SLOW_TESTS") or "").strip().lower() in ("1", "true", "yes")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_json(url, tries=40):
    for _ in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=12) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(float(e.headers.get("Retry-After", "1")))
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"could not GET {url}")


def log(msg):
    print(f"[kill-test] {msg}", flush=True)


class KillResumeBase:
    full = False
    n_kills = 3

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="netr-kill-"))
        self.db = self.tmp / "crawl.db"
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.mock = subprocess.Popen([sys.executable, str(REPO_ROOT / "quickshelf_mock.py"), "--port", str(self.port)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=REPO_ROOT)
        get_json(self.base + "/health")

    def tearDown(self):
        self.mock.kill()
        self.mock.wait(10)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def done_pages(self) -> int:
        if not self.db.exists():
            return 0
        try:
            conn = sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
            try:
                return conn.execute("SELECT COUNT(*) FROM crawl_tasks WHERE state='done'").fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            return 0

    def start_crawler(self, i, stores):
        cmd = [sys.executable, "-m", "part2.collector", "crawl", "--db", str(self.db), "--base-url", self.base]
        if stores:
            # scoped: 2 random stores may include a slow one; more workers keep the test short.
            # The shared limiter still caps the request rate (default 10 rps).
            cmd += ["--stores", ",".join(stores), "--workers", "12"]
        out = open(self.tmp / f"run{i}.log", "w", encoding="utf-8")
        return subprocess.Popen(cmd, cwd=REPO_ROOT, stdout=out, stderr=subprocess.STDOUT), out

    def test_kill_and_resume(self):
        all_stores = [s["store_id"] for s in get_json(self.base + "/v1/stores")["stores"]]
        keywords = [k["keyword"] for k in get_json(self.base + "/v1/keywords")["keywords"]]
        days = day_range(*DOC_DAY_RANGE)
        rng = random.Random()
        stores = sorted(all_stores) if self.full else sorted(rng.sample(all_stores, 2))
        expected_pages = sum(max(1, math.ceil(len(qm.serp(s, k, d)) / c.PAGE_SIZE))
                             for s in stores for k in keywords for d in days)
        kill_at = sorted(rng.sample(range(max(2, expected_pages // 20), max(3, int(expected_pages * 0.9))), self.n_kills))
        log(f"scope: {'ALL' if self.full else 'scoped'} stores={stores} keywords={len(keywords)} days={len(days)} "
            f"| expected pages (serp) {expected_pages} | kill after done-page counts {kill_at}")

        t0 = time.monotonic()
        for i, target in enumerate(kill_at, 1):
            proc, out = self.start_crawler(i, None if self.full else stores)
            deadline = time.monotonic() + (3600 if self.full else 900)
            while self.done_pages() < target and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(rng.uniform(0, 0.3))          # land at an arbitrary instant, not right after a commit
            self.assertIsNone(proc.poll(), f"crawler exited before kill #{i} (rc={proc.returncode})")
            proc.kill()
            proc.wait(30)
            out.close()
            log(f"kill #{i}: Popen.kill() at {self.done_pages()} done pages (target {target}), "
                f"t={time.monotonic() - t0:.0f}s")

        proc, out = self.start_crawler(len(kill_at) + 1, None if self.full else stores)
        rc = proc.wait(timeout=3600 if self.full else 1200)
        out.close()
        final_log = (self.tmp / f"run{len(kill_at) + 1}.log").read_text(encoding="utf-8")
        self.assertEqual(rc, 0, final_log[-2000:])
        log(f"final run finished rc=0 at t={time.monotonic() - t0:.0f}s; last lines:")
        for line in final_log.strip().splitlines()[-3:]:
            log("  " + line)

        conn = sqlite3.connect(self.db)
        fetches_before = conn.execute("SELECT COUNT(*) FROM fetch_log WHERE page IS NOT NULL").fetchone()[0]
        conn.close()
        # a second crawl after completion is a no-op
        proc, out = self.start_crawler(99, None if self.full else stores)
        self.assertEqual(proc.wait(timeout=120), 0)
        out.close()
        conn = sqlite3.connect(self.db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM fetch_log WHERE page IS NOT NULL").fetchone()[0],
                         fetches_before, "a crawl after completion fetched search pages")
        try:
            self.check_db(conn, stores, keywords, days, len(kill_at))
        finally:
            conn.close()

        q = subprocess.run([sys.executable, "-m", "part2.quality", "run", "--db", str(self.db)],
                           cwd=REPO_ROOT, capture_output=True, text=True, timeout=600)
        self.assertEqual(q.returncode, 0, q.stdout + q.stderr)
        conn = sqlite3.connect(self.db)
        try:
            res = assert_generic_quality(self, conn, stores)
        finally:
            conn.close()
        log(f"quality: aliases={res['aliases']} valid_empty={res['valid_empty']} "
            f"verdicts={dict(Counter(res['verdicts'].values()))}")
        if self.full:
            print(q.stdout, flush=True)

    def check_db(self, conn, stores, keywords, days, n_kills):
        runs = conn.execute("SELECT status FROM crawl_runs ORDER BY run_id").fetchall()
        self.assertEqual([r[0] for r in runs[:n_kills]], ["interrupted"] * n_kills, "killed runs are recorded")
        self.assertEqual(runs[n_kills][0], "finished")

        tasks = {tuple(r[:4]): (r[4], r[5]) for r in conn.execute(
            "SELECT store_id, keyword, day, page, state, last_outcome FROM crawl_tasks")}
        accepted = {tuple(r[:4]): (r[4], r[5]) for r in conn.execute(
            "SELECT store_id, keyword, day, page, total, fetch_id FROM serp_pages")}
        rows = defaultdict(list)
        for r in conn.execute("SELECT store_id, keyword, day, page, position, product_id, title, brand, price, mrp,"
                              " in_stock, sponsored FROM serp_rows ORDER BY position"):
            rows[tuple(r[:4])].append(tuple(r[4:]))

        # --- 1. ground truth + every expected page done/gave_up
        n_done = n_gave = n_unplanned = 0
        for s in stores:
            for k in keywords:
                for d in days:
                    truth = qm.serp(s, k, d)
                    n = max(1, math.ceil(len(truth) / c.PAGE_SIZE))
                    blocked = False
                    for p in range(1, n + 1):
                        key = (s, k, d, p)
                        if blocked:
                            self.assertNotIn(key, tasks, "a page after a gave_up page was planned")
                            n_unplanned += 1
                            continue
                        self.assertIn(key, tasks, f"expected page never planned: {key}")
                        state, last = tasks[key]
                        self.assertIn(state, (c.DONE, c.GAVE_UP), key)
                        if state == c.GAVE_UP:
                            self.assertIn(last, c.PERSISTENT_LOOKING_OUTCOMES, f"{key} gave up on a transient outcome")
                            self.assertNotIn(key, accepted)
                            n_gave += 1
                            blocked = True
                            continue
                        n_done += 1
                        self.assertEqual(accepted[key][0], len(truth), key)
                        want = [(r["position"], r["product_id"], r["title"], r["brand"], r["price"], r["mrp"],
                                 int(r["in_stock"]), int(r["sponsored"]))
                                for r in truth[(p - 1) * c.PAGE_SIZE: p * c.PAGE_SIZE]]
                        self.assertEqual(rows.get(key, []), want, f"rows differ from serp() for {key}")
        self.assertEqual(n_done, len(accepted), "accepted pages outside the expected set")
        self.assertFalse([k for k, v in tasks.items() if v[0] in (c.PENDING, c.IN_FLIGHT)])

        # --- 2. no accepted page fetched again (preflight probes are logged, never stored, and run before planning)
        fetches = defaultdict(list)
        for r in conn.execute("SELECT store_id, keyword, day, page, fetch_id, outcome, run_id FROM fetch_log "
                              "WHERE page IS NOT NULL AND (detail IS NULL OR detail NOT LIKE 'preflight%')"):
            fetches[tuple(r[:4])].append((r[4], r[5], r[6]))
        refetched = []
        for key, (_, fid) in accepted.items():
            accepted_attempts = [f for f in fetches[key] if f[1] in c.ACCEPTED_OUTCOMES]
            self.assertEqual([f[0] for f in accepted_attempts], [fid], f"{key} accepted more than once")
            refetched += [(key, f) for f in fetches[key] if f[0] > fid]
        self.assertEqual(refetched, [], "pages fetched again after they were done")
        pre = conn.execute("SELECT MAX(fetch_id) FROM fetch_log WHERE detail LIKE 'preflight%'").fetchone()[0]
        first_task_fetch = conn.execute("SELECT MIN(fetch_id) FROM fetch_log WHERE attempt IS NOT NULL").fetchone()[0]
        if pre is not None:
            self.assertLess(pre, first_task_fetch, "preflight ran after crawling had started")

        # --- 3. no orphans
        orphan_sql = {
            "rows without accepted fetch": "SELECT COUNT(*) FROM serp_rows r LEFT JOIN fetch_log f USING(fetch_id) "
                                           "WHERE f.fetch_id IS NULL OR f.outcome NOT IN ('ok','valid_empty')",
            "pages without accepted fetch": "SELECT COUNT(*) FROM serp_pages p LEFT JOIN fetch_log f USING(fetch_id) "
                                            "WHERE f.fetch_id IS NULL OR f.outcome NOT IN ('ok','valid_empty')",
            "rows without raw": "SELECT COUNT(*) FROM serp_rows r LEFT JOIN raw_responses w USING(fetch_id) "
                                "WHERE w.fetch_id IS NULL",
            "fetches without raw": "SELECT COUNT(*) FROM fetch_log f LEFT JOIN raw_responses w USING(fetch_id) "
                                   "WHERE w.fetch_id IS NULL",
            "raw without fetch": "SELECT COUNT(*) FROM raw_responses w LEFT JOIN fetch_log f USING(fetch_id) "
                                 "WHERE f.fetch_id IS NULL",
            "rows not from their page's fetch": "SELECT COUNT(*) FROM serp_rows r JOIN serp_pages p "
                                                "USING(store_id, keyword, day, page) WHERE p.fetch_id <> r.fetch_id",
        }
        for name, sql in orphan_sql.items():
            self.assertEqual(conn.execute(sql).fetchone()[0], 0, name)

        outcomes = dict(conn.execute("SELECT outcome, COUNT(*) FROM fetch_log WHERE page IS NOT NULL GROUP BY 1"))
        log(f"pages: planned={len(tasks)} done={n_done} gave_up={n_gave} never-planned-after-gave_up={n_unplanned} "
            f"| attempts by outcome {outcomes} | runs={[r[0] for r in runs]}")


class KillResumeScopedTest(KillResumeBase, unittest.TestCase):
    """Default suite: 2 stores picked at run time."""


@unittest.skipUnless(SLOW, "full-size kill test: set NETR_SLOW_TESTS=1 (about 10-12 minutes)")
class KillResumeFullTest(KillResumeBase, unittest.TestCase):
    full = True


if __name__ == "__main__":
    unittest.main()
