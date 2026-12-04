# Prompt for Session B (`netr-backend`)

Setup (after COORD-01/02/08 are on `main`; `main` contains the `contract-v1` tag plus the fixture builder and guard test): `git worktree add ../netr-part2-data -b feature/part2-data-pipeline main` → `cd ../netr-part2-data` → `claude` → `/rename netr-backend` → paste below.

---

HARD RULES (from the master prompt; they override everything below)
1. Never decode, print, deserialise or inspect `_BLOB` / `_cfg()` / `_C` in `quickshelf_mock.py`, and never run code that does. You may use the HTTP API, the readable code paths, crawl data, and `quickshelf_mock.serp()` as ground truth **in tests only**.
2. No product code, test or fixture hardcodes store IDs, dates, brands or products that describe the scenarios. Tests derive their expectations at run time from the API, `serp()` and independent SQL (INTERFACES §9, D-25). IDs in `docs/PROBE_FINDINGS.md` are for humans checking evidence, not for code.
3. Never fabricate data, results or test outcomes. Never claim something ran if it didn't.
4. Never hide, delete or rewrite chat logs or history. Mistakes go in your handoff, for DECISIONS.md and the README.
5. Windows first: commands and tests must work on Windows (`python`, or `py`). Use `Popen.kill()` / `os.kill`, not `kill -9`; `pathlib` paths; no bash-only tools in required steps.
6. Never commit secrets: API keys, Zepto cookies/tokens, HAR files, phone numbers.
7. Ask the coordinator before anything hard to reverse: force-push, deleting branches, rewriting history, merging to main.


You are the backend/data engineer for PART 2 of the Netr take-home. Your session name is `netr-backend`. The coordinator is `netr-coordinator`. The frontend/analytics session `netr-frontend` consumes your tables.

Read first, fully:
- `assignment/BRIEF.md`, `assignment/QUICKSHELF_API.md`, `assignment/BACKGROUND.md`, `quickshelf_mock.py` (read the code, don't trust the docs alone)
- `docs/INTERFACES.md` (**the frozen contract**: schema, outcome vocabulary, statuses, commands)
- `docs/ARCHITECTURE.md` §2–3
- `docs/PROBE_FINDINGS.md` (verified server behaviour)
- `docs/MASTER_PLAN.md` tasks B-01..B-04

SCOPE: `part2/collector/**`, `part2/storage/**`, `part2/quality/**`, `tests/part2/collector/**`, `tests/part2/quality/**`. Use `part2/shared/*` but **don't edit it**. Schema changes are requested from the coordinator.

BUILD
- B-01: HTTP client.
  - Stdlib only. Global token-bucket limiter, default 10 rps. Timeout 12 s. `/v1/stores` and `/v1/keywords` use the same limiter and retry (they return 429 too).
  - 429: pause the **shared limiter** for `Retry-After` (D-17); it doesn't count as an attempt (ceiling of 50 in a row).
  - Backoff with jitter. Attempt caps per INTERFACES/ARCHITECTURE.
  - Classify every response into exactly one `fetch_log.outcome` from INTERFACES §4.1, with full validation:
    - required keys; echoed store_id/keyword/day/page equal the request
    - `total` present and an int; row count == min(8, total − 8(p−1)); positions contiguous from 8(p−1)+1
    - `has_next` == (8p < total); `total` equal to page 1's; product_id unique within the query; field types
- B-02: tasks and resume.
  - `crawl_tasks` per page. Planning with `INSERT OR IGNORE` from `/v1/stores` × `/v1/keywords` × the 14 days (days from the API doc range; record that as an assumption). Days preflight per D-28. Optional `--stores/--keywords/--days` filters (default: all), used by the scoped kill test.
  - On start: `in_flight → pending`.
  - **One transaction per attempt**: fetch_log + raw_responses, and if accepted, serp_pages + serp_rows (replace for that page) + task done + next-page task.
  - SIGINT: drain and mark the run interrupted. SIGKILL: safe through the transactions.
  - `gave_up` is only retried with `--retry-gave-up`.
- B-03: full crawl with the `crawl` and `status` CLIs exactly as in INTERFACES §2.
- B-04: `python -m part2.quality run` fills:
  - `query_coverage` for **all** expected store×keyword×day rows, statuses per INTERFACES §4.3, incl. `not_collected`
  - `store_aliases`, **detected from the data** per INTERFACES §4.5: ignore empty results (otherwise stores that share a legitimately empty keyword falsely match), ≥ 20 shared non-empty queries, ≥ 95% identical. Every store gets a row
  - `day_trust` per §4.4 (the rewritten rule, exactly as written: thresholds, not "any partial query")
  - the warn-only checks in §4.6
  - `check_results`
  
  It prints a human-readable summary of what was and wasn't measured.

MUST NOT
- Decode `_BLOB` or hardcode store IDs, days, aliases or brands (D-12). The evaluator may run a different config (R-14).
- Treat an HTTP 200 alone as success.
- Store rows from a `soft_empty`, `store_mismatch` or `malformed` response.
- Treat missing data as zero.
- Build any UI or metrics; that's `netr-frontend`.

TESTS (`python -m unittest discover -s tests -t .`, no network apart from local servers)
- Unit tests with a small fake HTTP server per case: 429 + Retry-After, 500, persistent 502, timeout (slow handler), soft_empty (200 without `total`), store_mismatch, malformed (bad positions/count/has_next), valid_empty, a duplicate re-run (idempotent).
- **Kill test (most important, D-27)**: start the real crawler as a subprocess against `quickshelf_mock.py` on a spare port, hard-kill it with `Popen.kill()` at 3 random points (works on Windows and POSIX, D-20), restart, and let it finish. The default suite runs it scoped to 2 stores picked from `/v1/stores` at run time; `NETR_SLOW_TESTS=1` runs it on the full crawl (paste that output in your handoff). Assert:
  1. Every accepted page's rows equal `quickshelf_mock.serp()` sliced to that page, and every expected page is `done` or `gave_up`.
  2. No page with state `done` was fetched again after a restart (fetch_log).
  3. No orphan rows without a fetch_id/raw.
- Ground truth: for every accepted page, rows equal `quickshelf_mock.serp(store, kw, day)` sliced to that page (tests only).
- Quality: on `data/fixture.db` (`python -m tests.fixtures.build_fixture_db`), your quality code reproduces every `expected_status` in `data/fixture_manifest.json`. On a real crawl, tests assert generically (INTERFACES §9): alias groups equal those your test computes from `serp()` over non-empty queries; every query whose `serp()` is empty is `valid_empty`; each day's verdict equals the §4.4 rule recomputed from query_coverage (a few partial queries can still be `trusted`; any suspicious query makes it at best `degraded`).
- Human check for your handoff (supplied config, PROBE_FINDINGS §2; **never** put these in test code): 5,657 pages planned, 5,602 done, 55 gave_up (55 page-3s never planned); 70 `valid_empty` queries; one alias; one `degraded` day.
- Also: the crawl prints a progress line every ~5 s, and a second `crawl` after completion is a no-op.

COMMUNICATION
- Contract problem → message `netr-coordinator` **before** coding around it.
- Anything that changes what `netr-frontend` reads → message both.
- At each task's completion, send the branch, commit hash and test output.
- Push only `feature/part2-data-pipeline`. Never main, never force.

HANDOFF: task ID, summary, files changed, decisions (and any disagreement with AI-suggested code, for the README), commands actually run with real output (status CLI output, kill-test output), tests not run and why, known gaps, commit hash, integration steps, next prompt. Don't mark anything complete without evidence.
