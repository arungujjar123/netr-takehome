"""python -m part2.collector crawl|status (INTERFACES section 2)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from part2.collector.crawler import DOC_DAY_RANGE, CrawlConfig, crawl
from part2.shared import db
from part2.shared.config import get_settings


def _csv(v: str | None):
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def status(db_path, out=sys.stdout) -> int:
    if not Path(db_path).exists():
        print(f"no database at {db_path}", file=out)
        return 1
    conn = db.connect(db_path, readonly=True)
    p = lambda *a: print(*a, file=out)  # noqa: E731
    p(f"database: {db_path}")
    states = dict(conn.execute("SELECT state, COUNT(*) FROM crawl_tasks GROUP BY state").fetchall())
    total = sum(states.values())
    p(f"pages planned: {total}  " + "  ".join(f"{s}={states.get(s, 0)}" for s in ("done", "pending", "in_flight", "gave_up")))
    p("pages by state and last outcome:")
    for st, oc, n in conn.execute("SELECT state, COALESCE(last_outcome,'-'), COUNT(*) FROM crawl_tasks "
                                  "GROUP BY 1, 2 ORDER BY 1, 3 DESC"):
        p(f"  {st:<10}{oc:<16}{n:>7}")
    q = conn.execute("SELECT COUNT(*), SUM(total = 0) FROM serp_pages WHERE page = 1").fetchone()
    p(f"queries with page 1 accepted: {q[0]}  (valid_empty: {q[1] or 0})  rows stored: "
      f"{conn.execute('SELECT COUNT(*) FROM serp_rows').fetchone()[0]}")
    p("HTTP attempts by outcome (fetch_log):")
    for oc, n, srch in conn.execute("SELECT outcome, COUNT(*), SUM(page IS NOT NULL) FROM fetch_log "
                                    "GROUP BY outcome ORDER BY 2 DESC"):
        p(f"  {oc:<16}{n:>7}   (search: {srch or 0})")
    p("runs:")
    for r in conn.execute("SELECT run_id, started_at, finished_at, status FROM crawl_runs ORDER BY run_id DESC LIMIT 10"):
        p(f"  #{r[0]:<4}{r[3] or '-':<12}{r[1]}  ->  {r[2] or '-'}")
    conn.close()
    return 0


def main(argv=None) -> int:
    s = get_settings()
    ap = argparse.ArgumentParser(prog="python -m part2.collector", description="QuickShelf crawler")
    sub = ap.add_subparsers(dest="cmd", required=True)
    cr = sub.add_parser("crawl", help="crawl (resumes where it stopped)")
    cr.add_argument("--db", default=str(s.db_path))
    cr.add_argument("--base-url", default=s.base_url)
    cr.add_argument("--rps", type=float, default=10.0)
    cr.add_argument("--workers", type=int, default=6)
    cr.add_argument("--retry-gave-up", action="store_true", help="give gave_up pages a fresh attempt budget")
    cr.add_argument("--days", default=None, help=f"A:B inclusive (default {DOC_DAY_RANGE[0]}:{DOC_DAY_RANGE[1]}, "
                                                   "from QUICKSHELF_API.md)")
    cr.add_argument("--stores", default=None, help="comma-separated store_ids (default: all from /v1/stores)")
    cr.add_argument("--keywords", default=None, help="comma-separated keywords (default: all from /v1/keywords)")
    cr.add_argument("--timeout", type=float, default=12.0, help=argparse.SUPPRESS)
    st = sub.add_parser("status", help="pages done/pending/gave_up, by outcome")
    st.add_argument("--db", default=str(s.db_path))
    a = ap.parse_args(argv)
    if a.cmd == "status":
        return status(a.db)
    return crawl(CrawlConfig(db_path=a.db, base_url=a.base_url, rps=a.rps, workers=a.workers,
                             retry_gave_up=a.retry_gave_up, days=a.days, stores=_csv(a.stores),
                             keywords=_csv(a.keywords), timeout_s=a.timeout))
