# README draft: Part 2 crawler (from netr-backend, 2026-12-05, at `bc6b144`)

Source: netr-backend's message. The coordinator checked its arithmetic and edited one line, marked [coord edit]. It's integrated into README.md at COORD-06. Tags: [measured] = from the full crawl in data/quickshelf.db at bc6b144; [assumed] = projection.

## (1) Running the crawl, status and quality
Python 3.10+, standard library only. On Windows use `python` or `py`; on macOS/Linux use `python3`.

    # terminal 1: the supplied server
    python quickshelf_mock.py                      # http://127.0.0.1:8765
    # terminal 2
    python -m part2.collector crawl                # writes data/quickshelf.db
    python -m part2.collector status               # pages done/pending/gave_up, attempts by outcome
    python -m part2.quality run                    # writes the quality tables, prints what was and wasn't measured

Options: `--db PATH`, `--base-url URL`, `--rps 10`, `--workers 6`, `--days 2026-11-01:2026-11-14`, `--stores S01,S02`, `--keywords "oats,granola"`, `--retry-gave-up`. NETR_DB_PATH and QUICKSHELF_BASE_URL set the defaults.

Duration: a full crawl takes about 10–15 min. We measured 857 s at an average of 7.3 req/s while another crawl ran on the same machine; 9.2 req/s early in the same run [measured]. On a quiet machine, about 10–11 min [assumed: 6,221 search requests at about 9–10 req/s].

Progress: one line about every 5 s, e.g. `[     7s] pages done=49 pending=1994 in_flight=6 gave_up=1 | requests=62 (9.2 req/s) 429=0`, ending with `run 1 finished: done=5602 gave_up=55 pending=0 | requests=6223 ...`.

Stop and resume: kill it at any point (Ctrl+C, closing the window, Task Manager / `Stop-Process -Force`, `kill -9` on macOS/Linux) and run the same command again; it carries on from the last committed page. Ctrl+C lets in-flight requests finish and marks the run `interrupted`; a second Ctrl+C forces the exit. A crawl after completion fetches no search pages. gave_up pages are retried only with `--retry-gave-up`. Exit codes: 0 finished, 130 interrupted, 2 configuration or preflight error; `part2.quality run` exits 1 if a storage-integrity check fails.

## (2) Crawler design choices
1. One SQLite transaction per HTTP attempt: fetch_log + raw response, and, if accepted, page + rows + task done + next-page task. A hard kill loses at most the request in flight; rows can't exist without their raw evidence.
2. The task table is the resume mechanism: one row per page, pending → in_flight → done | gave_up. On start, in_flight goes back to pending. Planning is INSERT OR IGNORE (idempotent).
3. An HTTP 200 is not success. Every response gets exactly one outcome after checking: echoed store/keyword/day/page, `total` present and an int, row count, contiguous positions, has_next, total equal to page 1's, unique product_ids, field types. Only `ok`/`valid_empty` are stored. A 200 without `total` is `soft_empty` and is retried, never treated as an empty search.
4. One global token bucket (10 rps, under the server's 12). A 429 pauses the whole limiter for Retry-After, because the server's bucket is global. 429s don't count as attempts; the cap is 50 in a row.
5. Retry budgets depend on the kind of failure: 6 for transient errors (500, timeout, network, soft_empty), 3 for persistent-looking ones (502, store_mismatch, malformed), 1 for 400/404. Exponential backoff with full jitter. The persistent 502 is deterministic, so a small cap avoids wasting requests.
6. 12 s timeout, 6 worker threads. One store sleeps 8 s on some requests [measured: 170 requests > 5 s, max 8.0 s]; those requests occupy a worker without stalling the crawl.
7. Pages are planned from `has_next`, deeper pages first. Pages after a gave_up page are never planned; quality counts them as unmeasured, not as zero.
8. There is no days endpoint. Days come from the API doc range (`--days` overrides it). A 4-request preflight checks the first and last days are accepted and the days either side are rejected.
9. Reference data comes from /v1/stores and /v1/keywords on every run. Nothing about stores, days or aliases is hardcoded; aliases and legitimate empties are detected from the data.
10. Standard library + SQLite (WAL): nothing to install, one file to inspect. Accepted limits: the timeout is per socket read, not the whole request (R-23); no cross-process lock, so run one crawler per database (R-24).

## (3) Inputs for 40 stores × 150 keywords × 4 runs/day
Measured on the supplied config (2,016 queries):
- 5,657 pages planned → 2.81 pages/query; a perfect crawl would fetch 5,712 (2.83) [measured]
- 6,221 search requests (incl. 4 preflight) for 5,657 planned pages: 10.0% overhead; without the 165 deterministic-502 attempts, 6,056 for 5,602 = 8.1% [measured]
- 3.09 search requests per query [measured]
- mean latency 228 ms, max 8.0 s [measured]
- 0 × 429 with the limiter set to 10 rps (actual average 7.3 req/s, peak ≈ 9.2) against a 12 rps bucket [measured]; the 429 path is unit-tested only (R-25) [coord edit: the original said "at 10 rps"]
- database 17.9 MB per full run, of which 7.3 MB is raw bodies, for 39,496 rows [measured]

Projection [assumed: same page depth and failure rates as the mock; the real platform allows about 10 rps per client]:
- One run = 6,000 queries × 3.09 ≈ 18,500 requests (≈ 16,900 pages).
- At 10 rps ≈ 31 min per run; at the measured 7.3 req/s ≈ 42 min. 4 runs/day ≈ 74,000 requests, 2–3 h of crawling inside 4 six-hour windows, leaving room for retries and backfill.
- Rate budget: one global limiter below the platform's limit, shared by all workers. With several machines, split the budget or keep it in a shared store (e.g. Redis); a per-machine limiter only knows its own requests.
- Concurrency: Little's law, 10 rps × 0.23 s ≈ 2.3 busy workers on average [measured inputs]; 6–12 workers cover slow stores. The rate limit is the bottleneck, not concurrency.
- Scheduling: one crawl per window (e.g. 00/06/12/18 local), run_id = (date, window); the task key gains a `run_slot` column, so the resume unit is unchanged. A run still unfinished when the next window starts is closed as partial, and its query_coverage says so; never two crawlers on one slot.
- Monitoring per run: pages done/gave_up, attempts by outcome, req/s, 429 rate, soft_empty rate, first-screen and deep coverage per day, plus the check_results checks; these exist today in `status`, fetch_log and check_results.
- Alerting [assumed thresholds]: first-screen coverage < 0.98 for a window; soft_empty or 5xx rate > 2× its 7-day median; any store_mismatch or malformed (a platform contract change); a new or vanished alias; a run not finished by the end of its window.
- Backfill: plan the missing keys with `--stores/--keywords/--days` and run; done pages are skipped. `--retry-gave-up` once the platform recovers. Backfill uses a lower rps budget.
- Storage [assumed]: ≈ 53 MB per run, ≈ 210 MB/day, ≈ 6.5 GB/month with raw bodies inline. At that size: move raw bodies to compressed per-run files (keeping the fetch_id link), keep SQLite per run or move to Postgres, and age out raw bodies after N days.
