"""The crawl: reference data, days preflight, planning, workers, progress (B-01..B-03).

Resume is the task table: every page is a crawl_tasks row, and each attempt
commits in one transaction (part2/storage/repository.py). On start, in_flight
tasks go back to pending; done pages are never fetched again; gave_up pages
are retried only with --retry-gave-up.
"""
from __future__ import annotations

import json
import random
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

from part2.collector.limiter import RateLimiter
from part2.collector.transport import DEFAULT_TIMEOUT_S, RawResponse, http_get
from part2.collector.validate import SearchRequest, classify_search, classify_status, parse_retry_after
from part2.shared import contracts as c
from part2.storage.repository import Repository, Scope, Task

# ASSUMPTION (recorded in the handoff / DECISIONS): there is no days endpoint, so the
# crawl range comes from assignment/QUICKSHELF_API.md ("2026-11-01 to 2026-11-14").
# --days overrides it; the D-28 preflight checks it against the server.
DOC_DAY_RANGE = ("2026-11-01", "2026-11-14")


class CrawlError(RuntimeError):
    """Configuration or preflight problem: stop with a clear message."""


def day_range(first: str, last: str) -> list[str]:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    if b < a:
        raise CrawlError(f"--days range is reversed: {first}:{last}")
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def parse_days(spec: str | None) -> list[str]:
    if not spec:
        return day_range(*DOC_DAY_RANGE)
    try:
        first, _, last = spec.partition(":")
        return day_range(first.strip(), (last or first).strip())
    except ValueError as e:
        raise CrawlError(f"bad --days {spec!r} (expected YYYY-MM-DD:YYYY-MM-DD): {e}") from e


def attempt_cap(outcome: str) -> int:
    if outcome in c.NO_RETRY_OUTCOMES:
        return 1
    if outcome in c.PERSISTENT_LOOKING_OUTCOMES:
        return c.MAX_ATTEMPTS_PERSISTENT
    return c.MAX_ATTEMPTS_TRANSIENT


@dataclass
class CrawlConfig:
    db_path: object
    base_url: str
    rps: float = 10.0
    workers: int = 6
    retry_gave_up: bool = False
    days: str | None = None                 # "A:B"; None -> the documented range
    stores: list[str] | None = None
    keywords: list[str] | None = None
    timeout_s: float = DEFAULT_TIMEOUT_S
    backoff_base_s: float = 0.5
    backoff_cap_s: float = 8.0
    preflight: bool = True
    progress_every_s: float = 5.0
    install_signal_handlers: bool = True
    out: object = field(default=None)


class Crawler:
    def __init__(self, cfg: CrawlConfig):
        self.cfg = cfg
        self.base_url = cfg.base_url.rstrip("/")
        self.out = cfg.out or sys.stdout
        self.repo = Repository(cfg.db_path)
        self.limiter = RateLimiter(cfg.rps)
        self.stop = threading.Event()
        self.run_id: int | None = None
        self._busy = 0
        self._busy_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self.requests = 0
        self.n429 = 0
        self.outcomes: dict[str, int] = {}
        self._rng = random.Random()

    # ---- output ----------------------------------------------------------
    def say(self, msg: str) -> None:
        print(msg, file=self.out, flush=True)

    def _count(self, outcome: str) -> None:
        with self._stats_lock:
            self.requests += 1
            self.outcomes[outcome] = self.outcomes.get(outcome, 0) + 1
            if outcome == c.RATE_LIMITED:
                self.n429 += 1

    # ---- HTTP with the shared limiter ------------------------------------
    def _get(self, path: str, params: dict | None = None) -> RawResponse | None:
        if not self.limiter.acquire(self.stop):
            return None
        return http_get(self.base_url, path, params, self.cfg.timeout_s)

    def _backoff(self, attempts: int) -> bool:
        """Exponential backoff with full jitter. Returns False if interrupted by stop."""
        ceiling = min(self.cfg.backoff_cap_s, self.cfg.backoff_base_s * (2 ** max(0, attempts - 1)))
        return not self.stop.wait(self._rng.uniform(0, ceiling))

    def fetch_reference(self, path: str, key: str) -> list:
        """/v1/stores, /v1/keywords: same limiter, same 429 handling, bounded retries."""
        attempts = consecutive_429 = 0
        while True:
            resp = self._get(path)
            if resp is None:
                raise KeyboardInterrupt
            outcome = classify_status(resp.status, resp.error)
            detail = f"GET {path}"
            payload = None
            if outcome is None:
                try:
                    payload = json.loads(resp.body.decode("utf-8"))[key]
                    if not isinstance(payload, list) or not payload:
                        raise ValueError(f"{key} is empty or not a list")
                    outcome = c.OK
                except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as e:
                    outcome, detail = c.MALFORMED, f"GET {path}: {e}"
            self._count(outcome)
            self.repo.record_aux(self.run_id, (None, None, None, None), resp, outcome, detail)
            if outcome == c.OK:
                return payload
            if outcome == c.RATE_LIMITED:
                consecutive_429 += 1
                self.limiter.pause(parse_retry_after(resp.headers))
                if consecutive_429 >= c.MAX_CONSECUTIVE_429:
                    raise CrawlError(f"GET {path}: {consecutive_429} consecutive 429s")
                continue
            consecutive_429 = 0
            attempts += 1
            if attempts >= attempt_cap(outcome):
                raise CrawlError(f"GET {path} failed after {attempts} attempts (last: {outcome}, {resp.status})")
            if not self._backoff(attempts):
                raise KeyboardInterrupt

    def probe_search(self, store: str, keyword: str, day: str) -> str:
        """Preflight helper: page 1, retried like a task but never stored as data. Returns the final outcome."""
        req = SearchRequest(store, keyword, day, 1)
        attempts = consecutive_429 = 0
        while True:
            resp = self._get("/v1/search", req.params())
            if resp is None:
                raise KeyboardInterrupt
            v = classify_search(req, resp.status, resp.body, resp.error)
            self._count(v.outcome)
            self.repo.record_aux(self.run_id, (store, keyword, day, 1), resp, v.outcome,
                                 "preflight (not stored as data)" + (f": {v.detail}" if v.detail else ""))
            if v.outcome == c.RATE_LIMITED:
                consecutive_429 += 1
                self.limiter.pause(parse_retry_after(resp.headers))
                if consecutive_429 >= c.MAX_CONSECUTIVE_429:
                    return v.outcome
                continue
            consecutive_429 = 0
            attempts += 1
            if v.accepted or v.outcome == c.BAD_REQUEST or v.outcome in (c.STORE_MISMATCH, c.MALFORMED) \
                    or attempts >= attempt_cap(v.outcome):
                return v.outcome
            if not self._backoff(attempts):
                raise KeyboardInterrupt

    def preflight(self, store: str, keyword: str, days: list[str], explicit_days: bool) -> None:
        """D-28: the first and last day must be accepted; the day either side should be rejected (400)."""
        first, last = days[0], days[-1]
        before = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
        after = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
        results = {d: self.probe_search(store, keyword, d) for d in (before, first, last, after)}
        self.say("preflight: " + ", ".join(f"{d} -> {o}" for d, o in results.items()))
        bad_inside = [d for d in (first, last) if results[d] == c.BAD_REQUEST]
        if bad_inside:
            raise CrawlError(f"preflight: the server rejects {', '.join(bad_inside)} (HTTP 400), which is inside "
                             f"the crawl range {first}:{last}. Pass the right range with --days A:B.")
        open_outside = [d for d in (before, after) if results[d] != c.BAD_REQUEST]
        if open_outside:
            msg = (f"preflight: the server did not reject {', '.join(open_outside)} (outside {first}:{last}); "
                   f"it may have data the range misses.")
            if not explicit_days:
                raise CrawlError(msg + " The documented range looks wrong; pass --days A:B explicitly.")
            self.say("WARNING " + msg + " Continuing because --days was given explicitly.")

    # ---- workers -----------------------------------------------------------
    def process(self, task: Task) -> None:
        attempts, consecutive_429 = task.attempts, 0
        req = SearchRequest(*task.key)
        while True:
            if self.stop.is_set():
                self.repo.release(task)
                return
            page1_total, seen = self.repo.query_context(task)
            resp = self._get("/v1/search", req.params())
            if resp is None:                       # stop requested while waiting for a token
                self.repo.release(task)
                return
            v = classify_search(req, resp.status, resp.body, resp.error,
                                page1_total=page1_total if task.page > 1 else None, seen_product_ids=seen)
            self._count(v.outcome)
            if v.outcome == c.RATE_LIMITED:
                consecutive_429 += 1
                self.limiter.pause(parse_retry_after(resp.headers))
                state = c.GAVE_UP if consecutive_429 >= c.MAX_CONSECUTIVE_429 else c.IN_FLIGHT
                self.repo.record_attempt(self.run_id, task, attempts + 1, resp, v, state, attempts)
                if state == c.GAVE_UP:
                    return
                continue
            consecutive_429 = 0
            attempts += 1
            if v.accepted:
                self.repo.record_attempt(self.run_id, task, attempts, resp, v, c.DONE, attempts)
                return
            state = c.GAVE_UP if attempts >= attempt_cap(v.outcome) else c.IN_FLIGHT
            self.repo.record_attempt(self.run_id, task, attempts, resp, v, state, attempts)
            if state == c.GAVE_UP:
                return
            if not self._backoff(attempts):
                self.repo.release(task)
                return

    def _busy_delta(self, d: int) -> int:
        with self._busy_lock:
            self._busy += d
            return self._busy

    def worker(self, scope: Scope) -> None:
        while not self.stop.is_set():
            task = self.repo.claim(scope)
            if task is None:
                if self._busy_delta(0) == 0:
                    # another worker may have just committed a next-page task before going idle
                    task = self.repo.claim(scope)
                    if task is None:
                        return
                else:
                    time.sleep(0.05)
                    continue
            self._busy_delta(+1)
            try:
                self.process(task)
            except Exception as e:      # never leave a claimed task stuck in_flight
                self.say(f"worker error on {task.key}: {type(e).__name__}: {e}")
                try:
                    self.repo.release(task)
                finally:
                    self.stop.set()
                raise
            finally:
                self._busy_delta(-1)

    def progress_line(self, scope: Scope, t0: float) -> str:
        n = self.repo.task_counts(scope)
        el = time.monotonic() - t0
        return (f"[{el:6.0f}s] pages done={n[c.DONE]} pending={n[c.PENDING]} in_flight={n[c.IN_FLIGHT]} "
                f"gave_up={n[c.GAVE_UP]} | requests={self.requests} ({self.requests / max(el, 1e-9):.1f} req/s) "
                f"429={self.n429}")

    # ---- the run -----------------------------------------------------------
    def _on_sigint(self, signum, frame):
        if self.stop.is_set():
            raise KeyboardInterrupt
        self.say("stop requested: finishing in-flight requests (press Ctrl+C again to force)")
        self.stop.set()

    def run(self) -> int:
        cfg = self.cfg
        old_handlers = {}
        if cfg.install_signal_handlers and threading.current_thread() is threading.main_thread():
            for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
                sig = getattr(signal, name, None)
                if sig is not None:
                    try:
                        old_handlers[sig] = signal.signal(sig, self._on_sigint)
                    except (ValueError, OSError):
                        pass
        t0 = time.monotonic()
        status = "interrupted"
        try:
            self.run_id, stale = self.repo.start_run(self.base_url)
            reset = self.repo.reset_in_flight()
            self.say(f"run {self.run_id}: base_url={self.base_url} rps={cfg.rps} workers={cfg.workers}"
                     + (f" | {stale} earlier run(s) had died (marked interrupted)" if stale else "")
                     + (f" | {reset} in_flight page(s) reset to pending" if reset else ""))

            days = parse_days(cfg.days)
            stores = self.fetch_reference("/v1/stores", "stores")
            keywords = self.fetch_reference("/v1/keywords", "keywords")
            self.repo.upsert_reference(stores, keywords)
            store_ids = [s["store_id"] for s in stores]
            kw_names = [k["keyword"] for k in keywords]
            sel_stores = self._select("--stores", cfg.stores, store_ids)
            sel_kws = self._select("--keywords", cfg.keywords, kw_names)
            scope = Scope(tuple(sel_stores) if cfg.stores else None,
                          tuple(sel_kws) if cfg.keywords else None,
                          tuple(days))

            if cfg.preflight and not set(days) <= self.repo.planned_days():
                self.preflight(sel_stores[0], sel_kws[0], days, explicit_days=bool(cfg.days))
            planned = self.repo.plan(sel_stores, sel_kws, days)
            reopened = self.repo.reopen_gave_up(scope) if cfg.retry_gave_up else 0
            n = self.repo.task_counts(scope)
            self.say(f"scope: {len(sel_stores)} stores x {len(sel_kws)} keywords x {len(days)} days "
                     f"({days[0]}..{days[-1]}) | new page-1 tasks planned: {planned}"
                     + (f" | gave_up reopened: {reopened}" if cfg.retry_gave_up else "")
                     + f" | pending={n[c.PENDING]} done={n[c.DONE]} gave_up={n[c.GAVE_UP]}")
            if n[c.PENDING] == 0:
                self.say("nothing to do: every page in scope is done or gave_up"
                         + ("" if cfg.retry_gave_up else " (use --retry-gave-up to retry gave_up pages)"))

            threads = [threading.Thread(target=self.worker, args=(scope,), name=f"w{i}", daemon=True)
                       for i in range(max(1, cfg.workers))]
            for t in threads:
                t.start()
            next_progress = time.monotonic() + cfg.progress_every_s
            while any(t.is_alive() for t in threads):
                for t in threads:
                    t.join(0.2)
                if time.monotonic() >= next_progress:
                    self.say(self.progress_line(scope, t0))
                    next_progress += cfg.progress_every_s
            self.say(self.progress_line(scope, t0))
            n = self.repo.task_counts(scope)
            if self.stop.is_set():
                status = "interrupted"
            elif n[c.PENDING] == 0 and n[c.IN_FLIGHT] == 0:
                status = "finished"
            self.say(f"run {self.run_id} {status}: done={n[c.DONE]} gave_up={n[c.GAVE_UP]} pending={n[c.PENDING]} "
                     f"| requests={self.requests} by outcome: "
                     + ", ".join(f"{k}={v}" for k, v in sorted(self.outcomes.items())))
            return 0 if status == "finished" else 130
        except KeyboardInterrupt:
            self.say("interrupted")
            return 130
        finally:
            if self.run_id is not None:
                try:
                    self.repo.finish_run(self.run_id, status)
                except Exception:
                    pass
            for sig, h in old_handlers.items():
                try:
                    signal.signal(sig, h)
                except (ValueError, OSError):
                    pass
            self.repo.close()

    @staticmethod
    def _select(flag: str, wanted, available: list[str]) -> list[str]:
        if not wanted:
            return list(available)
        unknown = [w for w in wanted if w not in available]
        if unknown:
            raise CrawlError(f"{flag}: not served by the API: {', '.join(unknown)}")
        return [a for a in available if a in set(wanted)]


def crawl(cfg: CrawlConfig) -> int:
    try:
        return Crawler(cfg).run()
    except CrawlError as e:
        print(f"error: {e}", file=cfg.out or sys.stderr, flush=True)
        return 2
