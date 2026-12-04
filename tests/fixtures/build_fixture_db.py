"""COORD-02: build the fixture database and its manifest (docs/INTERFACES.md section 8).

    python -m tests.fixtures.build_fixture_db --out data/fixture.db [--seed 7]

Writes a database shaped exactly like a real crawl (every table in the schema),
built from `quickshelf_mock.serp()`, which is test-only ground truth (hard rule 1).
Then it injects one cell per failure case. Cells are chosen by a seeded RNG and
recorded in `<out dir>/fixture_manifest.json`; nothing is hardcoded (D-25, D-26).

From the mock module this file uses only `serp()` and the public lists that
the HTTP API also serves (STORES = /v1/stores, KEYWORDS = /v1/keywords, DAYS =
the documented range). Natural cases (valid_empty, store aliases) are *found*
by comparing serp() outputs, never read from the mock's internals.

The quality tables (query_coverage, store_aliases, day_trust, check_results)
are computed from what was written, using the INTERFACES rules. This makes the
fixture a reference that B's `part2.quality` must reproduce.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import quickshelf_mock as qm  # noqa: E402  test-only ground truth
from part2.shared import contracts as c, db  # noqa: E402

FIXTURE_BASE_URL = "fixture://quickshelf_mock.serp"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

# case -> (eligibility pool, expected query_coverage.status)
CASES = {
    "persistent_502": ("deep", c.PARTIAL),              # pages 2+ gave up on 502
    "crawl_incomplete": ("deep", c.PARTIAL),            # page 1 done, page 2 still pending
    "soft_empty_retried": ("nonempty", c.COMPLETE),     # 200 without total, then OK
    "soft_empty_then_valid_empty": ("empty", c.VALID_EMPTY),  # soft-empty on a legit empty search
    "store_mismatch": ("nonempty", c.SUSPICIOUS),       # page 1 echoed another store
    "failed_transient": ("nonempty", c.FAILED),         # page 1 gave up on 500/timeouts
    "not_collected": ("nonempty", c.NOT_COLLECTED),     # page 1 never finished (in_flight at kill)
}


def pages_for(total: int) -> int:
    return max(1, math.ceil(total / c.PAGE_SIZE))


def page_body(store, kw, day, page, rows):
    total = len(rows)
    return {"store_id": store, "keyword": kw, "day": day, "page": page, "total": total,
            "has_next": page * c.PAGE_SIZE < total,
            "results": rows[(page - 1) * c.PAGE_SIZE: page * c.PAGE_SIZE]}


def _row_key(rows):
    return tuple((r["position"], r["product_id"], r["price"], r["in_stock"], r["sponsored"]) for r in rows)


def find_aliases(store_ids, keywords, days, truth):
    """INTERFACES 4.5: compare only queries where both stores are non-empty."""
    parent = {s: s for s in store_ids}

    def root(s):
        while parent[s] != s:
            s = parent[s]
        return s

    evidence = {}
    for i, a in enumerate(store_ids):
        for b in store_ids[i + 1:]:
            compared = identical = 0
            for kw in keywords:
                for day in days:
                    ra, rb = truth[a, kw, day], truth[b, kw, day]
                    if not ra or not rb:
                        continue
                    compared += 1
                    identical += _row_key(ra) == _row_key(rb)
            if compared >= c.ALIAS_MIN_SHARED_NONEMPTY_QUERIES and identical / compared >= c.ALIAS_MIN_IDENTICAL_SHARE:
                ra_, rb_ = root(a), root(b)
                parent[max(ra_, rb_)] = min(ra_, rb_)
                evidence[(a, b)] = {"identical": identical, "compared": compared}
    canonical = {s: root(s) for s in store_ids}
    return canonical, evidence


class Writer:
    def __init__(self, conn, run_id):
        self.conn, self.run_id, self.tick = conn, run_id, 0

    def now(self):
        self.tick += 1
        return (T0 + timedelta(milliseconds=100 * self.tick)).isoformat().replace("+00:00", "Z")

    def log(self, cell, page, attempt, http_status, outcome, body, detail=None):
        store, kw, day = cell
        cur = self.conn.execute(
            "INSERT INTO fetch_log(run_id, store_id, keyword, day, page, attempt, http_status, outcome, detail, latency_ms, fetched_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.run_id, store, kw, day, page, attempt, http_status, outcome, detail, 50, self.now()))
        fid = cur.lastrowid
        self.conn.execute("INSERT INTO raw_responses(fetch_id, headers, body) VALUES (?,?,?)",
                          (fid, json.dumps({"Content-Type": "application/json"}) if http_status else None,
                           None if body is None else json.dumps(body)))
        return fid

    def accept(self, cell, page, attempt, rows):
        body = page_body(*cell, page, rows)
        outcome = c.OK if body["total"] > 0 else c.VALID_EMPTY
        fid = self.log(cell, page, attempt, 200, outcome, body)
        self.conn.execute("INSERT INTO serp_pages VALUES (?,?,?,?,?,?,?)",
                          (*cell, page, body["total"], int(body["has_next"]), fid))
        self.conn.executemany(
            "INSERT INTO serp_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(*cell, r["position"], page, r["product_id"], r["title"], r["brand"], r["price"], r["mrp"],
              int(r["in_stock"]), int(r["sponsored"]), fid) for r in body["results"]])
        self.task(cell, page, c.DONE, attempt, outcome)

    def task(self, cell, page, state, attempts, last_outcome):
        self.conn.execute("INSERT INTO crawl_tasks VALUES (?,?,?,?,?,?,?,?)",
                          (*cell, page, state, attempts, last_outcome, self.now()))


def write_cell(w: Writer, cell, rows, case, other_store):
    n = pages_for(len(rows))
    store, kw, day = cell
    if case == "not_collected":
        w.task(cell, 1, c.IN_FLIGHT, 0, None)
        return
    if case == "failed_transient":
        seq = [(500, c.SERVER_ERROR), (None, c.TIMEOUT), (500, c.SERVER_ERROR),
               (None, c.TIMEOUT), (500, c.SERVER_ERROR), (500, c.SERVER_ERROR)]
        for i, (status, outcome) in enumerate(seq[: c.MAX_ATTEMPTS_TRANSIENT], 1):
            w.log(cell, 1, i, status, outcome, {"error": "internal"} if status else None,
                  None if status else "no response within timeout")
        w.task(cell, 1, c.GAVE_UP, len(seq[: c.MAX_ATTEMPTS_TRANSIENT]), seq[-1][1])
        return
    if case == "store_mismatch":
        body_rows = qm.serp(other_store, kw, day)
        for i in range(1, c.MAX_ATTEMPTS_PERSISTENT + 1):
            body = page_body(other_store, kw, day, 1, body_rows)
            w.log(cell, 1, i, 200, c.STORE_MISMATCH, body,
                  f"response store_id {other_store} != requested {store}")
        w.task(cell, 1, c.GAVE_UP, c.MAX_ATTEMPTS_PERSISTENT, c.STORE_MISMATCH)
        return

    attempt = 1
    if case in ("soft_empty_retried", "soft_empty_then_valid_empty"):
        w.log(cell, 1, 1, 200, c.SOFT_EMPTY,
              {"store_id": store, "keyword": kw, "day": day, "page": 1, "has_next": False, "results": []},
              "200 without total")
        attempt = 2
    w.accept(cell, 1, attempt, rows)

    for page in range(2, n + 1):
        if case == "persistent_502" and page == 2:
            for i in range(1, c.MAX_ATTEMPTS_PERSISTENT + 1):
                w.log(cell, 2, i, 502, c.UPSTREAM_ERROR, {"error": "upstream_unavailable"})
            w.task(cell, 2, c.GAVE_UP, c.MAX_ATTEMPTS_PERSISTENT, c.UPSTREAM_ERROR)
            return  # later pages are never planned after a gave_up page
        if case == "crawl_incomplete" and page == 2:
            w.task(cell, 2, c.PENDING, 0, None)
            return
        w.accept(cell, page, 1, rows)


def compute_query_coverage(conn, cells):
    """INTERFACES 4.3, from crawl_tasks + serp_pages only."""
    tasks = {}
    for r in conn.execute("SELECT store_id, keyword, day, page, state, last_outcome FROM crawl_tasks"):
        tasks.setdefault((r[0], r[1], r[2]), {})[r[3]] = (r[4], r[5])
    totals = {(r[0], r[1], r[2]): r[3] for r in conn.execute(
        "SELECT store_id, keyword, day, total FROM serp_pages WHERE page = 1")}
    out = {}
    for cell in cells:
        t = tasks.get(cell, {})
        p1 = t.get(1)
        if p1 is None or p1[0] in (c.PENDING, c.IN_FLIGHT):
            out[cell] = (c.NOT_COLLECTED, 0, 0, None, None, 0, "crawl incomplete: page 1 not finished")
            continue
        if p1[0] == c.GAVE_UP:
            status = c.SUSPICIOUS if p1[1] in c.SUSPICIOUS_OUTCOMES else c.FAILED
            out[cell] = (status, 0, 0, None, None, 0, f"page 1 gave up: {p1[1]}")
            continue
        total = totals[cell]
        n = pages_for(total)
        done = [p for p in range(1, n + 1) if t.get(p, ("missing",))[0] == c.DONE]
        if total == 0:
            out[cell] = (c.VALID_EMPTY, 1, 1, 0, 1, 1, None)
        elif len(done) == n:
            out[cell] = (c.COMPLETE, 1, 1, total, n, n, None)
        else:
            gave = [(p, t[p][1]) for p in range(2, n + 1) if p in t and t[p][0] == c.GAVE_UP]
            reason = f"page {gave[0][0]} gave up: {gave[0][1]}" if gave else "crawl incomplete"
            out[cell] = (c.PARTIAL, 1, 0, total, n, len(done), reason)
    return out


def build(out: Path, seed: int = 7, manifest_path: Path | None = None, verbose: bool = True) -> dict:
    out = Path(out)
    manifest_path = Path(manifest_path) if manifest_path else out.with_name(out.stem + "_manifest.json")
    for suffix in ("", "-wal", "-shm"):
        Path(str(out) + suffix).unlink(missing_ok=True)

    stores = [tuple(s) for s in qm.STORES]
    store_ids = [s[0] for s in stores]
    keywords = list(qm.KEYWORDS)
    days = list(qm.DAYS)
    cells = [(s, k, d) for s in store_ids for k in keywords for d in days]
    truth = {cell: qm.serp(*cell) for cell in cells}

    canonical, alias_evidence = find_aliases(store_ids, keywords, days, truth)
    valid_empty_cells = [cell for cell in cells if not truth[cell]]

    # pick injection cells (seeded, canonical stores only, all distinct)
    rng = random.Random(seed)
    pools = {
        "deep": [x for x in cells if canonical[x[0]] == x[0] and len(truth[x]) > c.PAGE_SIZE],
        "nonempty": [x for x in cells if canonical[x[0]] == x[0] and truth[x]],
        "empty": [x for x in cells if canonical[x[0]] == x[0] and not truth[x]],
    }
    chosen, case_of, cases_out, skipped = set(), {}, [], []
    for case, (pool_name, expected) in CASES.items():
        pool = [x for x in pools[pool_name] if x not in chosen]
        if not pool:
            skipped.append({"case": case, "why": f"no eligible '{pool_name}' cell"})
            continue
        cell = rng.choice(pool)
        chosen.add(cell)
        case_of[cell] = case
        cases_out.append({"case": case, "store_id": cell[0], "keyword": cell[1], "day": cell[2],
                          "page": 2 if case in ("persistent_502", "crawl_incomplete") else 1,
                          "expected_status": expected})

    conn = db.connect(out)
    with db.transaction(conn):
        conn.executemany("INSERT INTO stores VALUES (?,?,?,?,?)", stores)
        conn.executemany("INSERT INTO keywords VALUES (?,?)", list(qm.KEYWORDS.items()))
        run_id = conn.execute(
            "INSERT INTO crawl_runs(started_at, finished_at, status, base_url) VALUES (?,?,?,?)",
            (T0.isoformat(), None, "interrupted", FIXTURE_BASE_URL)).lastrowid
        w = Writer(conn, run_id)
        for cell in cells:
            other = next(s for s in store_ids if canonical[s] != canonical[cell[0]])
            write_cell(w, cell, truth[cell], case_of.get(cell), other)

        qc = compute_query_coverage(conn, cells)
        conn.executemany("INSERT INTO query_coverage VALUES (?,?,?,?,?,?,?,?,?,?)",
                         [(*cell, *v) for cell, v in qc.items()])

        for s in store_ids:
            ev = {f"{a}~{b}": e for (a, b), e in alias_evidence.items() if s in (a, b)}
            latlng = next((x[3], x[4]) for x in stores if x[0] == s)
            same_place = [x[0] for x in stores if x[0] != s and (x[3], x[4]) == latlng]
            conn.execute("INSERT INTO store_aliases VALUES (?,?,?)",
                         (s, canonical[s], json.dumps({"pairs": ev, "same_lat_lng_as": same_place})))

        canon_stores = sorted({canonical[s] for s in store_ids})
        day_rows = []
        for day in days:
            day_cells = [(s, k, day) for s in canon_stores for k in keywords]
            fs = sum(qc[x][1] for x in day_cells) / len(day_cells)
            deep = sum(qc[x][2] for x in day_cells) / len(day_cells)
            susp = sum(qc[x][0] == c.SUSPICIOUS for x in day_cells)
            if fs < c.DAY_UNTRUSTED_BELOW_FIRST_SCREEN:
                verdict = c.UNTRUSTED
            elif fs >= c.DAY_TRUSTED_MIN_COVERAGE and deep >= c.DAY_TRUSTED_MIN_COVERAGE and susp == 0:
                verdict = c.TRUSTED
            else:
                verdict = c.DEGRADED
            counts = Counter(qc[x][0] for x in day_cells)
            notes = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()) if k not in (c.COMPLETE, c.VALID_EMPTY))
            day_rows.append((day, verdict, round(fs, 4), round(deep, 4), notes or None))
        conn.executemany("INSERT INTO day_trust VALUES (?,?,?,?,?)", day_rows)

        run_at = T0.isoformat()
        checks = []
        empty_pairs = {(s, k) for (s, k, d) in valid_empty_cells}
        for (s, k) in sorted(empty_pairs):
            if any(truth[s, k, d] for d in days):
                checks.append((run_at, "unexpected_empty", "warn", f"{s}|{k}", "valid_empty on some days, results on others"))
        per_day = {d: conn.execute("SELECT COUNT(*) FROM serp_rows WHERE day = ?", (d,)).fetchone()[0] for d in days}
        med = statistics.median(per_day.values())
        for d, n in per_day.items():
            if med and abs(n - med) / med > 0.20:
                checks.append((run_at, "row_count_outlier", "warn", d, f"{n} rows vs median {med}"))
        for cell, v in qc.items():
            if v[0] == c.PARTIAL and v[6] and v[6].split(": ")[-1] in c.SUSPICIOUS_OUTCOMES:
                checks.append((run_at, "suspicious_later_page", "warn", "|".join(cell), v[6]))
        if not any(x[2] == "warn" for x in checks):
            checks.append((run_at, "quality_summary", "pass", "all", "no warn-level findings"))
        conn.executemany("INSERT INTO check_results VALUES (?,?,?,?,?)", checks)

    status_counts = Counter(v[0] for v in qc.values())
    mismatches = [x for x in cases_out if qc[(x["store_id"], x["keyword"], x["day"])][0] != x["expected_status"]]
    missing_statuses = sorted(c.COVERAGE_STATUSES - set(status_counts))
    manifest = {
        "seed": seed,
        "source": "quickshelf_mock.serp() ground truth + seeded injected cases (tests only)",
        "counts": {"stores": len(store_ids), "keywords": len(keywords), "days": len(days),
                   "queries": len(cells), "pages_accepted": conn.execute("SELECT COUNT(*) FROM serp_pages").fetchone()[0],
                   "fetch_attempts": conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0]},
        "status_counts": dict(sorted(status_counts.items())),
        "day_verdicts": {d[0]: d[1] for d in day_rows},
        "cases": cases_out,
        "skipped_cases": skipped,
        "aliases": [{"store_id": s, "canonical_store_id": canonical[s]} for s in store_ids if canonical[s] != s],
        "alias_evidence": [{"pair": [a, b], **e} for (a, b), e in sorted(alias_evidence.items())],
        "valid_empty": [list(x) for x in valid_empty_cells],
    }
    conn.close()
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if mismatches:
        raise SystemExit(f"fixture self-check failed, computed status != expected: {mismatches}")
    if missing_statuses:
        raise SystemExit(f"fixture self-check failed, statuses missing: {missing_statuses}")
    if not manifest["aliases"] or not valid_empty_cells:
        raise SystemExit("fixture self-check failed: expected at least one alias and one valid_empty cell in serp()")

    if verbose:
        print(f"fixture: {out}")
        print(f"manifest: {manifest_path}")
        print("query_coverage.status counts:")
        for k, v in manifest["status_counts"].items():
            print(f"  {k:<14}{v:>6}")
        print("counts:", manifest["counts"])
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="data/fixture.db")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)
    build(Path(a.out), a.seed, Path(a.manifest) if a.manifest else None)


if __name__ == "__main__":
    main()
