"""Write repository for the crawler (ARCHITECTURE sections 1 and 3).

One SQLite connection, one lock: every write is serialised, and every HTTP
attempt is recorded in exactly one transaction:

    fetch_log + raw_responses
    (+ serp_pages + serp_rows for that page, task -> done, next-page task)   if accepted
    (task attempts / last_outcome / state)                                   otherwise

So a hard kill at any instant leaves either the whole attempt or none of it,
and a row can never exist without its fetch_log entry and raw response.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

from part2.shared import contracts as c, db


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Task:
    store_id: str
    keyword: str
    day: str
    page: int
    attempts: int

    @property
    def key(self):
        return (self.store_id, self.keyword, self.day, self.page)


@dataclass(frozen=True)
class Scope:
    """Optional crawl filters (None = everything planned)."""
    stores: tuple | None = None
    keywords: tuple | None = None
    days: tuple | None = None

    def where(self, alias: str = "") -> tuple[str, list]:
        p = f"{alias}." if alias else ""
        clauses, args = [], []
        for col, vals in (("store_id", self.stores), ("keyword", self.keywords), ("day", self.days)):
            if vals is not None:
                clauses.append(f"{p}{col} IN ({','.join('?' * len(vals))})")
                args.extend(vals)
        return (" AND ".join(clauses) or "1=1"), args


class Repository:
    def __init__(self, path):
        self.conn = db.connect(path)
        self.lock = threading.RLock()

    def close(self):
        with self.lock:
            self.conn.close()

    # ---- reference data -------------------------------------------------
    def upsert_reference(self, stores: list[dict], keywords: list[dict]) -> None:
        with self.lock, db.transaction(self.conn):
            self.conn.executemany(
                "INSERT INTO stores(store_id, name, city, lat, lng) VALUES (?,?,?,?,?) "
                "ON CONFLICT(store_id) DO UPDATE SET name=excluded.name, city=excluded.city, lat=excluded.lat, lng=excluded.lng",
                [(s["store_id"], s.get("name"), s.get("city"), s.get("lat"), s.get("lng")) for s in stores])
            self.conn.executemany(
                "INSERT INTO keywords(keyword, monthly_searches) VALUES (?,?) "
                "ON CONFLICT(keyword) DO UPDATE SET monthly_searches=excluded.monthly_searches",
                [(k["keyword"], k["monthly_searches"]) for k in keywords])

    # ---- runs -----------------------------------------------------------
    def start_run(self, base_url: str) -> tuple[int, int]:
        """Returns (run_id, number of stale 'running' runs marked interrupted, i.e. killed earlier)."""
        with self.lock, db.transaction(self.conn):
            stale = self.conn.execute(
                "UPDATE crawl_runs SET status='interrupted' WHERE status='running'").rowcount
            run_id = self.conn.execute(
                "INSERT INTO crawl_runs(started_at, status, base_url) VALUES (?,?,?)",
                (utcnow(), "running", base_url)).lastrowid
        return run_id, stale

    def finish_run(self, run_id: int, status: str) -> None:
        assert status in c.RUN_STATUSES
        with self.lock, db.transaction(self.conn):
            self.conn.execute("UPDATE crawl_runs SET status=?, finished_at=? WHERE run_id=?",
                              (status, utcnow(), run_id))

    # ---- planning / resume ----------------------------------------------
    def reset_in_flight(self) -> int:
        """Startup: anything in_flight was interrupted (killed) mid-request."""
        with self.lock, db.transaction(self.conn):
            return self.conn.execute(
                "UPDATE crawl_tasks SET state='pending', updated_at=? WHERE state='in_flight'", (utcnow(),)).rowcount

    def reopen_gave_up(self, scope: Scope) -> int:
        """--retry-gave-up: give gave_up pages a fresh attempt budget."""
        where, args = scope.where()
        with self.lock, db.transaction(self.conn):
            return self.conn.execute(
                f"UPDATE crawl_tasks SET state='pending', attempts=0, updated_at=? WHERE state='gave_up' AND {where}",
                [utcnow(), *args]).rowcount

    def planned_days(self) -> set[str]:
        with self.lock:
            return {r[0] for r in self.conn.execute("SELECT DISTINCT day FROM crawl_tasks")}

    def plan(self, stores, keywords, days) -> int:
        """INSERT OR IGNORE a page-1 task for every store x keyword x day. Idempotent."""
        now = utcnow()
        rows = [(s, k, d, 1, c.PENDING, 0, None, now) for s in stores for k in keywords for d in days]
        with self.lock, db.transaction(self.conn):
            before = self.conn.total_changes
            self.conn.executemany("INSERT OR IGNORE INTO crawl_tasks VALUES (?,?,?,?,?,?,?,?)", rows)
            return self.conn.total_changes - before

    def claim(self, scope: Scope) -> Task | None:
        """Take one pending task (deeper pages first, so started queries finish) and mark it in_flight."""
        where, args = scope.where()
        with self.lock, db.transaction(self.conn):
            r = self.conn.execute(
                f"SELECT store_id, keyword, day, page, attempts FROM crawl_tasks "
                f"WHERE state='pending' AND {where} ORDER BY page DESC, rowid LIMIT 1", args).fetchone()
            if r is None:
                return None
            self.conn.execute(
                "UPDATE crawl_tasks SET state='in_flight', updated_at=? "
                "WHERE store_id=? AND keyword=? AND day=? AND page=?", (utcnow(), *tuple(r)[:4]))
            return Task(r[0], r[1], r[2], r[3], r[4])

    def release(self, task: Task) -> None:
        """Graceful stop: put an unfinished claimed task back."""
        with self.lock, db.transaction(self.conn):
            self.conn.execute(
                "UPDATE crawl_tasks SET state='pending', updated_at=? "
                "WHERE store_id=? AND keyword=? AND day=? AND page=? AND state='in_flight'", (utcnow(), *task.key))

    def query_context(self, task: Task) -> tuple[int | None, frozenset]:
        """(accepted page-1 total, product_ids accepted on the query's *other* pages)."""
        s, k, d, p = task.key
        with self.lock:
            row = self.conn.execute(
                "SELECT total FROM serp_pages WHERE store_id=? AND keyword=? AND day=? AND page=1", (s, k, d)).fetchone()
            ids = frozenset(r[0] for r in self.conn.execute(
                "SELECT product_id FROM serp_rows WHERE store_id=? AND keyword=? AND day=? AND page<>?", (s, k, d, p)))
        return (row[0] if row else None), ids

    # ---- the per-attempt transaction --------------------------------------
    def _log(self, run_id, key, attempt, resp, outcome, detail) -> int:
        s, k, d, p = key
        fid = self.conn.execute(
            "INSERT INTO fetch_log(run_id, store_id, keyword, day, page, attempt, http_status, outcome, detail,"
            " latency_ms, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, s, k, d, p, attempt, resp.status, outcome, detail, resp.latency_ms, utcnow())).lastrowid
        body = None if resp.body is None else resp.body.decode("utf-8", errors="replace")
        self.conn.execute("INSERT INTO raw_responses(fetch_id, headers, body) VALUES (?,?,?)",
                          (fid, None if resp.headers is None else json.dumps(resp.headers), body))
        return fid

    def record_attempt(self, run_id: int, task: Task, attempt: int, resp, verdict, state: str, attempts: int) -> int:
        """Write one search attempt. `state`/`attempts` are the task's values after this attempt."""
        s, k, d, p = task.key
        with self.lock, db.transaction(self.conn):
            fid = self._log(run_id, task.key, attempt, resp, verdict.outcome, verdict.detail)
            if verdict.accepted:
                assert state == c.DONE
                self.conn.execute("DELETE FROM serp_rows WHERE store_id=? AND keyword=? AND day=? AND page=?", task.key)
                self.conn.execute("INSERT OR REPLACE INTO serp_pages VALUES (?,?,?,?,?,?,?)",
                                  (s, k, d, p, verdict.total, int(bool(verdict.has_next)), fid))
                self.conn.executemany(
                    "INSERT INTO serp_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(s, k, d, r["position"], p, r["product_id"], r["title"], r["brand"], r["price"], r["mrp"],
                      int(r["in_stock"]), int(r["sponsored"]), fid) for r in verdict.rows])
                if verdict.has_next and p < c.MAX_PAGES:
                    self.conn.execute("INSERT OR IGNORE INTO crawl_tasks VALUES (?,?,?,?,?,?,?,?)",
                                      (s, k, d, p + 1, c.PENDING, 0, None, utcnow()))
            self.conn.execute(
                "UPDATE crawl_tasks SET state=?, attempts=?, last_outcome=?, updated_at=? "
                "WHERE store_id=? AND keyword=? AND day=? AND page=?",
                (state, attempts, verdict.outcome, utcnow(), *task.key))
        return fid

    def record_aux(self, run_id: int, key: tuple, resp, outcome: str, detail: str) -> int:
        """Reference/preflight requests: logged with raw evidence, never touch tasks or data."""
        with self.lock, db.transaction(self.conn):
            return self._log(run_id, key, None, resp, outcome, detail)

    # ---- reporting ------------------------------------------------------
    def task_counts(self, scope: Scope | None = None) -> dict:
        where, args = (scope or Scope()).where()
        with self.lock:
            out = {st: 0 for st in (c.PENDING, c.IN_FLIGHT, c.DONE, c.GAVE_UP)}
            for st, n in self.conn.execute(
                    f"SELECT state, COUNT(*) FROM crawl_tasks WHERE {where} GROUP BY state", args):
                out[st] = n
            return out
