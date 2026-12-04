# Prompt for Session B (`netr-backend`)

Setup (only after the coordinator tags `contract-v1`): `git worktree add ../netr-part2-data -b feature/part2-data-pipeline contract-v1` → `cd ../netr-part2-data` → `claude` → `/rename netr-backend` → paste below.

---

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
  - Stdlib only. Global token-bucket limiter, default 10 rps. Timeout 12 s.
  - 429: sleep `Retry-After`; it doesn't count as an attempt.
  - Backoff with jitter. Attempt caps per INTERFACES/ARCHITECTURE.
  - Classify every response into exactly one `fetch_log.outcome` from INTERFACES §4.1, with full validation:
    - required keys; echoed store_id/keyword/day/page equal the request
    - `total` present and an int; row count == min(8, total − 8(p−1)); positions contiguous from 8(p−1)+1
    - `has_next` == (8p < total); `total` equal to page 1's; product_id unique within the query; field types
- B-02: tasks and resume.
  - `crawl_tasks` per page. Planning with `INSERT OR IGNORE` from `/v1/stores` × `/v1/keywords` × the 14 days (days from the API doc range; record that as an assumption).
  - On start: `in_flight → pending`.
  - **One transaction per attempt**: fetch_log + raw_responses, and if accepted, serp_pages + serp_rows (replace for that page) + task done + next-page task.
  - SIGINT: drain and mark the run interrupted. SIGKILL: safe through the transactions.
  - `gave_up` is only retried with `--retry-gave-up`.
- B-03: full crawl with the `crawl` and `status` CLIs exactly as in INTERFACES §2.
- B-04: `python -m part2.quality run` fills:
  - `query_coverage` for **all** expected store×keyword×day rows, statuses per INTERFACES §4.3, incl. `not_collected`
  - `store_aliases`, **detected from the data**: identical result sequences across stores on ≥ 95% of measured queries, with lat/lng as supporting evidence. Every store gets a row
  - `day_trust` per §4.4
  - `check_results`
  
  It prints a human-readable summary of what was and wasn't measured.

MUST NOT
- Decode `_BLOB` or hardcode store IDs, days or brands from it (D-12).
- Treat an HTTP 200 alone as success.
- Store rows from a `soft_empty`, `store_mismatch` or `malformed` response.
- Treat missing data as zero.
- Build any UI or metrics; that's `netr-frontend`.

TESTS (`python -m unittest discover -s tests -t .`, no network apart from local servers)
- Unit tests with a small fake HTTP server per case: 429 + Retry-After, 500, persistent 502, timeout (slow handler), soft_empty (200 without `total`), store_mismatch, malformed (bad positions/count/has_next), valid_empty, a duplicate re-run (idempotent).
- **Kill test (most important)**: start the real crawler as a subprocess against `quickshelf_mock.py` on a spare port, SIGKILL it at 3 random points, restart, and let it finish. Assert:
  1. Final `serp_rows` equal those of an uninterrupted run (accepted pages).
  2. No page with state `done` was fetched again after a restart (fetch_log).
  3. No orphan rows without a fetch_id/raw.
- Ground truth: for every accepted page, rows equal `quickshelf_mock.serp(store, kw, day)` sliced to that page (tests only).
- Quality: on `data/fixture.db` (from the coordinator), your quality code reproduces the fixture's `query_coverage` statuses. On the real crawl, expect (PROBE_FINDINGS):
  - 2026-11-09 pages 2–3 of S01/S02/S04/S05/S06 → `gave_up` → `partial`
  - matcha powder × Pune → `valid_empty`
  - S07 → S03 alias

COMMUNICATION
- Contract problem → message `netr-coordinator` **before** coding around it.
- Anything that changes what `netr-frontend` reads → message both.
- At each task's completion, send the branch, commit hash and test output.
- Push only `feature/part2-data-pipeline`. Never main, never force.

HANDOFF: task ID, summary, files changed, decisions (and any disagreement with AI-suggested code, for the README), commands actually run with real output (status CLI output, kill-test output), tests not run and why, known gaps, commit hash, integration steps, next prompt. Don't mark anything complete without evidence.
