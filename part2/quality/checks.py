"""B-04: quality tables (INTERFACES 4.3-4.6). The trust interface netr-frontend reads.

    python -m part2.quality run [--db ...]

Rewrites query_coverage, store_aliases, day_trust and check_results in one
transaction, from crawl_tasks / serp_pages / serp_rows / fetch_log only.
Nothing here knows which stores, days or brands are special: aliases and
empties are detected from the data.

Expected queries = every store (stores table) x keyword (keywords table) x
crawl day (days that appear in crawl_tasks; there is no days endpoint).
"""
from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from part2.shared import contracts as c, db


def pages_for(total: int) -> int:
    return max(1, math.ceil(total / c.PAGE_SIZE))


@dataclass
class QualityReport:
    stores: list
    keywords: list
    days: list
    coverage: dict                     # (s,k,d) -> row tuple (status, fs_ok, deep_ok, total, pexp, pok, reason)
    canonical: dict                    # store -> canonical
    alias_evidence: dict
    day_rows: list
    checks: list
    run_at: str
    not_measured: dict = field(default_factory=dict)


# ---------------------------------------------------------------------- 4.3
def compute_query_coverage(conn, stores, keywords, days) -> dict:
    tasks = defaultdict(dict)
    for s, k, d, p, st, oc in conn.execute(
            "SELECT store_id, keyword, day, page, state, last_outcome FROM crawl_tasks"):
        tasks[s, k, d][p] = (st, oc)
    accepted = defaultdict(dict)
    for s, k, d, p, total in conn.execute("SELECT store_id, keyword, day, page, total FROM serp_pages"):
        accepted[s, k, d][p] = total

    out = {}
    for cell in ((s, k, d) for s in stores for k in keywords for d in days):
        t = tasks.get(cell, {})
        p1 = t.get(1)
        if p1 is None or p1[0] in (c.PENDING, c.IN_FLIGHT):
            out[cell] = (c.NOT_COLLECTED, 0, 0, None, None, 0, "crawl incomplete: page 1 not finished")
            continue
        if p1[0] == c.GAVE_UP:
            status = c.SUSPICIOUS if p1[1] in c.SUSPICIOUS_OUTCOMES else c.FAILED
            out[cell] = (status, 0, 0, None, None, 0, f"page 1 gave up: {p1[1]}")
            continue
        total = accepted[cell].get(1)
        if total is None:   # done without an accepted page: should be impossible (one txn); never guess
            out[cell] = (c.FAILED, 0, 0, None, None, 0, "page 1 marked done but no accepted page stored")
            continue
        n = pages_for(total)
        ok_pages = [p for p in range(1, n + 1) if t.get(p, ("missing",))[0] == c.DONE and p in accepted[cell]]
        if total == 0:
            out[cell] = (c.VALID_EMPTY, 1, 1, 0, 1, 1, None)
        elif len(ok_pages) == n:
            out[cell] = (c.COMPLETE, 1, 1, total, n, n, None)
        else:
            gave = [(p, t[p][1]) for p in range(2, n + 1) if p in t and t[p][0] == c.GAVE_UP]
            reason = f"page {gave[0][0]} gave up: {gave[0][1]}" if gave else "crawl incomplete"
            out[cell] = (c.PARTIAL, 1, 0, total, n, len(ok_pages), reason)
    return out


# ---------------------------------------------------------------------- 4.5
def detect_aliases(conn, stores, keywords, days, coverage):
    """Two stores alias when >= ALIAS_MIN_IDENTICAL_SHARE of >= ALIAS_MIN_SHARED_NONEMPTY_QUERIES shared
    non-empty, first-screen-measured queries have identical rows. Empty results never count (D-18)."""
    rows = defaultdict(list)
    for s, k, d, pos, pid, price, ins, sp in conn.execute(
            "SELECT store_id, keyword, day, position, product_id, price, in_stock, sponsored FROM serp_rows "
            "ORDER BY store_id, keyword, day, position"):
        rows[s, k, d].append((pos, pid, price, ins, sp))

    def signature(cell, deep: bool):
        r = rows.get(cell, [])
        return tuple(r if deep else [x for x in r if x[0] <= c.FIRST_SCREEN_MAX_POSITION])

    parent = {s: s for s in stores}

    def root(s):
        while parent[s] != s:
            s = parent[s]
        return s

    evidence = {}
    for i, a in enumerate(stores):
        for b in stores[i + 1:]:
            compared = identical = 0
            for k in keywords:
                for d in days:
                    ca, cb = coverage[a, k, d], coverage[b, k, d]
                    if not (ca[1] and cb[1] and (ca[3] or 0) > 0 and (cb[3] or 0) > 0):
                        continue
                    compared += 1
                    deep = bool(ca[2] and cb[2])   # compare every position only when both are fully measured
                    identical += ca[3] == cb[3] and signature((a, k, d), deep) == signature((b, k, d), deep)
            if compared >= c.ALIAS_MIN_SHARED_NONEMPTY_QUERIES and identical / compared >= c.ALIAS_MIN_IDENTICAL_SHARE:
                ra, rb = root(a), root(b)
                parent[max(ra, rb)] = min(ra, rb)
                evidence[a, b] = {"identical": identical, "compared": compared}
    return {s: root(s) for s in stores}, evidence


# ---------------------------------------------------------------------- 4.4
def day_verdict(first_screen: float, deep: float, suspicious: int) -> str:
    if first_screen < c.DAY_UNTRUSTED_BELOW_FIRST_SCREEN:
        return c.UNTRUSTED
    if first_screen >= c.DAY_TRUSTED_MIN_COVERAGE and deep >= c.DAY_TRUSTED_MIN_COVERAGE and suspicious == 0:
        return c.TRUSTED
    return c.DEGRADED


def compute_day_trust(coverage, canonical, keywords, days):
    canon = sorted(set(canonical.values()))
    out = []
    for d in days:
        cells = [(s, k, d) for s in canon for k in keywords]
        fs = sum(coverage[x][1] for x in cells) / len(cells)
        deep = sum(coverage[x][2] for x in cells) / len(cells)
        susp = sum(coverage[x][0] == c.SUSPICIOUS for x in cells)
        counts = Counter(coverage[x][0] for x in cells)
        notes = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()) if k not in (c.COMPLETE, c.VALID_EMPTY))
        out.append((d, day_verdict(fs, deep, susp), round(fs, 4), round(deep, 4), notes or None))
    return out


# ---------------------------------------------------------------------- 4.6 + integrity
def compute_checks(conn, coverage, stores, keywords, days, run_at):
    checks = []

    def add(name, severity, scope, detail):
        checks.append((run_at, name, severity, scope, detail))

    # warn: unexpected empty
    by_sk = defaultdict(lambda: {"empty": [], "nonempty": 0})
    for (s, k, d), v in coverage.items():
        if v[0] == c.VALID_EMPTY:
            by_sk[s, k]["empty"].append(d)
        elif (v[3] or 0) > 0:
            by_sk[s, k]["nonempty"] += 1
    found = 0
    for (s, k), x in sorted(by_sk.items()):
        if x["empty"] and x["nonempty"]:
            found += 1
            add("unexpected_empty", "warn", f"{s}|{k}",
                f"valid_empty on {len(x['empty'])} day(s) ({', '.join(sorted(x['empty']))}), results on {x['nonempty']}")
    if not found:
        add("unexpected_empty", "pass", "all", "no (store, keyword) is empty on some days and non-empty on others")

    # warn: page-1 total changed between retries (identity-matching 200s that carried a total)
    totals = defaultdict(set)
    for s, k, d, body in conn.execute(
            "SELECT f.store_id, f.keyword, f.day, r.body FROM fetch_log f JOIN raw_responses r USING(fetch_id) "
            "WHERE f.page = 1 AND f.http_status = 200 AND f.outcome NOT IN (?, ?)", (c.STORE_MISMATCH, c.SOFT_EMPTY)):
        try:
            t = json.loads(body).get("total")
        except (TypeError, ValueError, AttributeError):
            continue
        if isinstance(t, int) and not isinstance(t, bool):
            totals[s, k, d].add(t)
    changed = {cell: ts for cell, ts in totals.items() if len(ts) > 1}
    for cell, ts in sorted(changed.items()):
        add("total_changed_between_retries", "warn", "|".join(cell), f"page-1 totals seen: {sorted(ts)}")
    if not changed:
        add("total_changed_between_retries", "pass", "all", f"{len(totals)} queries: page-1 total stable across attempts")

    # warn: accepted rows per day vs the median day
    per_day = dict.fromkeys(days, 0)
    for d, n in conn.execute("SELECT day, COUNT(*) FROM serp_rows GROUP BY day"):
        if d in per_day:
            per_day[d] = n
    med = statistics.median(per_day.values()) if per_day else 0
    outliers = [(d, n) for d, n in per_day.items() if med and abs(n - med) / med > 0.20]
    for d, n in outliers:
        add("row_count_outlier", "warn", d, f"{n} accepted rows vs median day {med:g} ({(n - med) / med:+.0%})")
    if not outliers:
        add("row_count_outlier", "pass", "all", f"every day within 20% of the median ({med:g} rows)")

    # warn: a later page gave up on store_mismatch / malformed (page 1 of the same query may be unreliable too)
    later = [(cell, v) for cell, v in coverage.items()
             if v[0] == c.PARTIAL and v[6] and v[6].split(": ")[-1] in c.SUSPICIOUS_OUTCOMES]
    for cell, v in sorted(later):
        add("suspicious_later_page", "warn", "|".join(cell), v[6])
    if not later:
        add("suspicious_later_page", "pass", "all", "no later page gave up on store_mismatch/malformed")

    # fail: storage integrity (one-transaction guarantees, re-verified)
    integrity = {
        "rows without an accepted fetch": "SELECT COUNT(*) FROM serp_rows r LEFT JOIN fetch_log f USING(fetch_id) "
                                          "WHERE f.fetch_id IS NULL OR f.outcome NOT IN ('ok','valid_empty')",
        "pages without an accepted fetch": "SELECT COUNT(*) FROM serp_pages p LEFT JOIN fetch_log f USING(fetch_id) "
                                           "WHERE f.fetch_id IS NULL OR f.outcome NOT IN ('ok','valid_empty')",
        "fetches without raw evidence": "SELECT COUNT(*) FROM fetch_log f LEFT JOIN raw_responses r USING(fetch_id) "
                                        "WHERE r.fetch_id IS NULL",
        "rows whose page is not accepted": "SELECT COUNT(*) FROM serp_rows r LEFT JOIN serp_pages p "
                                           "USING(store_id, keyword, day, page) WHERE p.fetch_id IS NULL "
                                           "OR p.fetch_id <> r.fetch_id",
        "done tasks without an accepted page": "SELECT COUNT(*) FROM crawl_tasks t LEFT JOIN serp_pages p "
                                               "USING(store_id, keyword, day, page) WHERE t.state='done' "
                                               "AND p.fetch_id IS NULL",
        "accepted pages with the wrong row count": (
            "SELECT COUNT(*) FROM serp_pages p WHERE (SELECT COUNT(*) FROM serp_rows r WHERE r.store_id=p.store_id "
            "AND r.keyword=p.keyword AND r.day=p.day AND r.page=p.page) <> "
            f"MAX(0, MIN({c.PAGE_SIZE}, p.total - {c.PAGE_SIZE} * (p.page - 1)))"),
    }
    bad = {name: conn.execute(sql).fetchone()[0] for name, sql in integrity.items()}
    for name, n in bad.items():
        if n:
            add("storage_integrity", "fail", name, f"{n} found")
    if not any(bad.values()):
        add("storage_integrity", "pass", "all", "; ".join(f"{k}: 0" for k in bad))
    return checks


# ---------------------------------------------------------------------- driver
def run_quality(conn) -> QualityReport:
    stores = [r[0] for r in conn.execute("SELECT store_id FROM stores ORDER BY store_id")]
    keywords = [r[0] for r in conn.execute("SELECT keyword FROM keywords ORDER BY keyword")]
    days = sorted({r[0] for r in conn.execute("SELECT DISTINCT day FROM crawl_tasks")})
    run_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if not stores or not keywords or not days:
        raise SystemExit("nothing to assess: run the crawler first (stores, keywords or crawl_tasks are empty)")

    coverage = compute_query_coverage(conn, stores, keywords, days)
    canonical, evidence = detect_aliases(conn, stores, keywords, days, coverage)
    day_rows = compute_day_trust(coverage, canonical, keywords, days)
    checks = compute_checks(conn, coverage, stores, keywords, days, run_at)

    latlng = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT store_id, lat, lng FROM stores")}
    with db.transaction(conn):
        for t in ("query_coverage", "store_aliases", "day_trust", "check_results"):
            conn.execute(f"DELETE FROM {t}")
        conn.executemany("INSERT INTO query_coverage VALUES (?,?,?,?,?,?,?,?,?,?)",
                         [(*cell, *v) for cell, v in coverage.items()])
        for s in stores:
            ev = {f"{a}~{b}": e for (a, b), e in evidence.items() if s in (a, b)}
            same = [o for o in stores if o != s and latlng[o] == latlng[s] and latlng[s] != (None, None)]
            conn.execute("INSERT INTO store_aliases VALUES (?,?,?)",
                         (s, canonical[s], json.dumps({"pairs": ev, "same_lat_lng_as": same,
                                                       "rule": "INTERFACES 4.5, non-empty queries only"})))
        conn.executemany("INSERT INTO day_trust VALUES (?,?,?,?,?)", day_rows)
        conn.executemany("INSERT INTO check_results VALUES (?,?,?,?,?)", checks)
    return QualityReport(stores, keywords, days, coverage, canonical, evidence, day_rows, checks, run_at)


def summary(rep: QualityReport) -> str:
    L = []
    n = len(rep.coverage)
    counts = Counter(v[0] for v in rep.coverage.values())
    L.append(f"quality run at {rep.run_at}")
    L.append(f"expected queries: {n} = {len(rep.stores)} stores x {len(rep.keywords)} keywords x {len(rep.days)} days "
             f"({rep.days[0]}..{rep.days[-1]})")
    L.append("query_coverage:")
    for st in (c.COMPLETE, c.VALID_EMPTY, c.PARTIAL, c.FAILED, c.SUSPICIOUS, c.NOT_COLLECTED):
        L.append(f"  {st:<14}{counts.get(st, 0):>6}")
    fs = sum(v[1] for v in rep.coverage.values())
    deep = sum(v[2] for v in rep.coverage.values())
    L.append(f"measured: first screen (positions 1-8) {fs}/{n}; every position {deep}/{n}")

    aliases = {s: k for s, k in rep.canonical.items() if s != k}
    if aliases:
        for s, k in sorted(aliases.items()):
            ev = rep.alias_evidence.get((min(s, k), max(s, k)))
            L.append(f"alias: {s} -> {k}" + (f" ({ev['identical']}/{ev['compared']} non-empty queries identical)" if ev else "")
                     + "; counted once, as the canonical store")
    else:
        L.append("aliases: none detected")

    L.append("day_trust (coverage over canonical stores):")
    for d, verdict, f1, f2, notes in rep.day_rows:
        L.append(f"  {d}  {verdict:<10} first_screen={f1:.3f} deep={f2:.3f}" + (f"  [{notes}]" if notes else ""))

    L.append("NOT measured:")
    groups = defaultdict(list)
    for (s, k, d), v in sorted(rep.coverage.items()):
        if v[0] in (c.PARTIAL, c.FAILED, c.SUSPICIOUS, c.NOT_COLLECTED):
            groups[v[0], v[6]].append((s, k, d))
    if not groups:
        L.append("  nothing: every expected query is complete or a valid empty result")
    for (st, reason), cells in sorted(groups.items(), key=lambda x: -len(x[1])):
        what = "positions 9+ not measured" if st == c.PARTIAL else "no positions measured"
        days = sorted({x[2] for x in cells})
        stores = sorted({x[0] for x in cells})
        L.append(f"  {len(cells)} {st} ({what}; {reason}): days {', '.join(days[:6])}{' ...' if len(days) > 6 else ''}; "
                 f"stores {', '.join(stores[:8])}{' ...' if len(stores) > 8 else ''}")
    L.append(f"valid_empty (measured, no results): {counts.get(c.VALID_EMPTY, 0)} queries")

    sev = Counter(x[2] for x in rep.checks)
    L.append(f"checks: pass={sev.get('pass', 0)} warn={sev.get('warn', 0)} fail={sev.get('fail', 0)}")
    for _, name, s, scope, detail in rep.checks:
        if s != "pass":
            L.append(f"  {s.upper():<5}{name}: {scope}: {detail}")
    return "\n".join(L)
