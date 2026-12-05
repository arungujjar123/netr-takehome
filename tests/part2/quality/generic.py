"""Generic assertions on a real crawl's quality tables (INTERFACES section 9).

Nothing scenario-specific: every expectation comes from `quickshelf_mock.serp()`
(test-only ground truth), the DB's reference tables, or the 4.4 rule recomputed
from query_coverage.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import quickshelf_mock as qm  # noqa: E402  test-only ground truth
from part2.shared import contracts as c  # noqa: E402


def row_key(rows):
    return tuple((r["position"], r["product_id"], r["price"], int(r["in_stock"]), int(r["sponsored"])) for r in rows)


def serp_alias_groups(stores, keywords, days, truth=None):
    """Canonical store per store, computed from serp() over non-empty queries only."""
    truth = truth or {}
    get = lambda s, k, d: truth[s, k, d] if (s, k, d) in truth else truth.setdefault((s, k, d), qm.serp(s, k, d))
    parent = {s: s for s in stores}

    def root(s):
        while parent[s] != s:
            s = parent[s]
        return s
    for i, a in enumerate(stores):
        for b in stores[i + 1:]:
            compared = identical = 0
            for k in keywords:
                for d in days:
                    ra, rb = get(a, k, d), get(b, k, d)
                    if ra and rb:
                        compared += 1
                        identical += row_key(ra) == row_key(rb)
            if compared >= c.ALIAS_MIN_SHARED_NONEMPTY_QUERIES and identical / compared >= c.ALIAS_MIN_IDENTICAL_SHARE:
                x, y = root(a), root(b)
                parent[max(x, y)] = min(x, y)
    return {s: root(s) for s in stores}


def recompute_verdict(fs, deep, suspicious):
    if fs < c.DAY_UNTRUSTED_BELOW_FIRST_SCREEN:
        return c.UNTRUSTED
    if fs >= c.DAY_TRUSTED_MIN_COVERAGE and deep >= c.DAY_TRUSTED_MIN_COVERAGE and suspicious == 0:
        return c.TRUSTED
    return c.DEGRADED


def assert_generic_quality(tc, conn, crawled_stores):
    """tc: a TestCase. conn: sqlite connection after `part2.quality` ran. crawled_stores: stores in the crawl scope."""
    stores = [r[0] for r in conn.execute("SELECT store_id FROM stores ORDER BY store_id")]
    keywords = [r[0] for r in conn.execute("SELECT keyword FROM keywords ORDER BY keyword")]
    days = sorted({r[0] for r in conn.execute("SELECT DISTINCT day FROM crawl_tasks")})
    qc = {(r[0], r[1], r[2]): r[3:] for r in conn.execute(
        "SELECT store_id, keyword, day, status, first_screen_ok, deep_ok, total FROM query_coverage")}

    # every expected query has exactly one row
    tc.assertEqual(set(qc), {(s, k, d) for s in stores for k in keywords for d in days})

    # serp() empty <=> valid_empty, wherever page 1 was measured
    truth = {}
    for s in crawled_stores:
        for k in keywords:
            for d in days:
                truth[s, k, d] = qm.serp(s, k, d)
                st = qc[s, k, d][0]
                if st in (c.FAILED, c.SUSPICIOUS, c.NOT_COLLECTED):
                    continue
                tc.assertEqual(st == c.VALID_EMPTY, not truth[s, k, d], (s, k, d, st))
                tc.assertEqual(qc[s, k, d][3], len(truth[s, k, d]), (s, k, d))
    for s in set(stores) - set(crawled_stores):
        tc.assertTrue(all(qc[s, k, d][0] == c.NOT_COLLECTED for k in keywords for d in days), s)

    # alias groups equal those computed from serp() over non-empty queries
    want = serp_alias_groups(sorted(crawled_stores), keywords, days, truth)
    got = dict(conn.execute("SELECT store_id, canonical_store_id FROM store_aliases").fetchall())
    tc.assertEqual(set(got), set(stores), "every store has a store_aliases row")
    for s in stores:
        tc.assertEqual(got[s], want.get(s, s), f"canonical of {s}")

    # day verdicts recomputed with the 4.4 rule from query_coverage
    canon = sorted(set(got.values()))
    verdicts = dict(conn.execute("SELECT day, verdict FROM day_trust").fetchall())
    tc.assertEqual(set(verdicts), set(days))
    for d in days:
        cells = [qc[s, k, d] for s in canon for k in keywords]
        fs = sum(x[1] for x in cells) / len(cells)
        deep = sum(x[2] for x in cells) / len(cells)
        susp = sum(x[0] == c.SUSPICIOUS for x in cells)
        tc.assertEqual(verdicts[d], recompute_verdict(fs, deep, susp), d)
        if susp:
            tc.assertNotEqual(verdicts[d], c.TRUSTED, d)
    return {"aliases": {s: k for s, k in got.items() if s != k}, "verdicts": verdicts,
            "valid_empty": sum(v[0] == c.VALID_EMPTY for v in qc.values())}
