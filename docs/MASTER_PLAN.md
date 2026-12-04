# MASTER PLAN: source of truth for task status

Statuses: NOT_STARTED · IN_PROGRESS · BLOCKED · REVIEW_REQUIRED · COMPLETE.
COMPLETE means the acceptance criteria were **executed and evidenced** (command plus output in PROGRESS.md).

## 1. Understanding (one paragraph)
There are two independent deliverables.

**Part 1** collects real Zepto search results for one brand: 3 Bengaluru localities × 10 keywords. It has to come from Zepto's own endpoints called by our code. The output is a CSV, the code, raw responses and a half-page write-up.

**Part 2** is a pipeline for Peakfuel over a deliberately unreliable mock: crawler → storage → trust checks → one morning page → ask-box. The evaluator will **kill and restart the crawler**, **run our README commands**, and **ask the ask-box their own questions**. Judgment ("the choices you make, and why") is weighted as much as the code.

## 2. Sessions
| Session name | Role | Worktree / branch |
|---|---|---|
| `netr-coordinator` | architecture, contract, integration, release | repo root / `main` + `integration` |
| `netr-zepto` (A) | Part 1 | `../netr-part1` / `feature/part1-zepto` |
| `netr-backend` (B) | collector, storage, quality | `../netr-part2-data` / `feature/part2-data-pipeline` |
| `netr-frontend` (C) | analytics, dashboard, ask-box | `../netr-part2-ui` / `feature/part2-dashboard-askbox` |
| `netr-review` (D) | independent audit, no code | `../netr-review` (detached at `integration`) |

## 3. Tasks

| ID | Objective | Owner | Allowed files | Depends on | Acceptance criteria | Required tests / evidence | Status |
|---|---|---|---|---|---|---|---|
| COORD-01 | Freeze the contract | Coord | `docs/*`, `part2/shared/{schema.sql,db.py,contracts.py,config.py}`, `.env.example` | – | INTERFACES.md complete. schema.sql applies on an empty database. Enums in contracts.py match INTERFACES. Tagged `contract-v1` | `python -c "import part2.shared.db as d; d.connect(':memory:')"` | NOT_STARTED |
| COORD-02 | Fixture database | Coord | `part2/shared/fixtures/**` | COORD-01 | Builds `data/fixture.db` with every status in INTERFACES §8 | Script prints counts by `query_coverage.status`, all 6 present except not_collected | NOT_STARTED |
| COORD-03 | README skeleton and `.gitignore` | Coord | `README.md`, `.gitignore` | COORD-01 | Sections exist for every brief item | – | NOT_STARTED |
| A-01 | Endpoint discovery | **Human** + A | `part1_zepto/har/` (gitignored), `part1_zepto/ENDPOINTS.md` | – | Search, location/store-selection and auth/session requests identified, with the request and response shapes documented | A redacted sample request/response pair per endpoint | NOT_STARTED |
| A-02 | Direct client and location setting | A | `part1_zepto/client.py` | A-01 | Our code sets the delivery location for each of the 3 addresses and gets the store_id from the platform | 1 keyword × 3 localities succeed. The raw JSON shows different stores/results | NOT_STARTED |
| A-03 | Full collection and raw archive | A | `part1_zepto/collect.py`, `raw/` | A-02 | All 30 searches attempted. Each raw response saved with a timestamp. Paging/scroll handled. Polite rate | Coverage table: 30/30, or failures listed with the reason | NOT_STARTED |
| A-04 | CSV and verification | A | `parse.py`, `verify.py`, `output/` | A-03 | Exact brief columns. Every CSV row traceable to a raw file and an index. `units available` only if the source exposes it, otherwise blank and documented | verify.py: row counts, duplicates, nulls, random rows matched to raw | NOT_STARTED |
| A-05 | Half-page methodology | A | `part1_zepto/METHODOLOGY.md` | A-04 | How the data was collected and checked, what we ran into, what we couldn't get and why | – | NOT_STARTED |
| B-01 | HTTP client, limiter, retry policy | B | `part2/collector/**` | COORD-01 | Global limiter ≤ 10 rps. Retry-After honoured. Bounded backoff with jitter. 12 s timeout. Every outcome from INTERFACES §4.1 classified | Unit tests with a fake server for 429/500/502/timeout/soft_empty/mismatch/malformed/valid_empty | NOT_STARTED |
| B-02 | Task queue, resume, per-page transaction | B | `part2/collector/**`, `part2/storage/**` | B-01 | Page accepted + rows + raw + task state in **one transaction**. `in_flight` reset on start. Idempotent re-plan. SIGINT and SIGKILL safe | **Kill test**: kill -9 the real process at 3 random points. The final `serp_rows` equals an uninterrupted run. No completed page re-fetched (fetch_log) | NOT_STARTED |
| B-03 | Full crawl | B | – | B-02 | Every expected page is `done` or `gave_up` with a reason. `status` CLI | Status output in the handoff. Expected: 2026-11-09 pages 2–3 for S01/S02/S04/S05/S06 gave_up (502), matcha powder in Pune `valid_empty` | NOT_STARTED |
| B-04 | Quality checks | B | `part2/quality/**` | B-03, COORD-02 | Fills query_coverage (all 2,016), store_aliases (detected from the data), day_trust, check_results | Tests on the fixture: statuses equal the fixture's. On the real DB, S07 → S03 detected and 2026-11-09 `degraded` (deep) | NOT_STARTED |
| C-01 | Analytics ops | C | `part2/analytics/**` | COORD-02 | Every op in INTERFACES §6 with the envelope. Null with a reason, never 0. Aliases excluded | Tests: each metric recomputed with **independent SQL** in the test, compared on the fixture | NOT_STARTED |
| C-02 | Dashboard | C | `part2/dashboard/**` | C-01 | One page. The headline message is readable in 30 s. Organic and sponsored separate. Keyword and store tables. Stock alerts. Competitors. Coverage banner. Unmeasured shown as "—" with a reason | Screenshot. An API test per endpoint. Partial-coverage day renders the warning | NOT_STARTED |
| C-03 | Ask-box | C | `part2/askbox/**` | C-01 | LLM → allowlisted op(s) → answer with dates, scope, coverage, numbers. Numeric verifier. Deterministic fallback without a key. Key from env | Unit test of the verifier. Fallback works with no key | NOT_STARTED |
| C-04 | Ask-box evals | C | `part2/askbox/evals/**` | C-03 | 25–30 questions incl. trick ones (unknown city, out-of-range date, unmeasured, aliased store, "combined visibility"). Expected values from independent SQL | `python -m part2.askbox.evals`: pass rate in both fallback and LLM mode | NOT_STARTED |
| C-05 | Switch to the real database | C | – | B-04, C-01..04 | Everything passes on `data/quickshelf.db` | Eval rerun output | NOT_STARTED |
| COORD-04 | Integration | Coord | merges, `tests/integration/**` | B-04, C-05 | From a fresh clone, the README sequence works end to end | Integration test log | NOT_STARTED |
| D-01 | Independent audit #1 | D | `docs/REVIEW_REPORT.md` | COORD-04 | Report per the reviewer prompt | Commands and outputs inside the report | NOT_STARTED |
| COORD-05 | Fixes from the audit | Coord → owners | per owner | D-01 | Every P0/P1 fixed or explicitly accepted in DECISIONS | D re-verifies (D-02) | NOT_STARTED |
| COORD-06 | Submission | Coord | `README.md`, packaging | all | Checklist in INTEGRATION_CHECKLIST all ticked | Fresh-clone run log | NOT_STARTED |

## 4. Dependency graph
```
COORD-01 ─┬─► COORD-02 ─┬─► C-01 ─► C-02
          │             │      └──► C-03 ─► C-04 ─┐
          │             └──────────────► B-04 ◄───┼── B-03 ◄─ B-02 ◄─ B-01 ◄─ COORD-01
          │                                       ▼
          │                              C-05 ─► COORD-04 ─► D-01 ─► COORD-05 ─► COORD-06
A-01 ─► A-02 ─► A-03 ─► A-04 ─► A-05 ──────────────────────────────────────────┘ (independent)
```
These are truly parallel after COORD-01/02: **A-* ‖ B-01..03 ‖ C-01..04**.

## 5. Four-day schedule
| Day | Coordinator | A (Zepto) | B (data) | C (UI/AI) | D |
|---|---|---|---|---|---|
| 1 | COORD-01, 02, 03 by midday | **You do the HAR capture**, then A-01, A-02 | B-01, B-02 | C-01 on the fixture | – |
| 2 | Track, answer interface questions | A-03, A-04 | B-02 kill test, B-03, B-04 | C-02, C-03 | – |
| 3 | COORD-04 integration | A-05 | Fix integration issues | C-04, C-05 | **D-01 in the evening** |
| 4 | COORD-05, 06, README, chat logs | Fixes | Fixes | Fixes | D-02 re-verify |

## 6. Out of scope (we will not build these)
- Docker, Postgres, Redis, queues, microservices, Kubernetes, auth, multi-user.
- Free-form LLM-to-SQL. A chat history database. Streaming responses.
- More than one page. A chart library or JS framework. A build step.
- Forecasting or "AI insights" beyond the defined metrics.
- A Part 2 scheduler/cron. The 40 × 150 × 4 design is **written** in the README, not built.
- For Part 1: bypassing bot checks, account farming, or proxy rotation.
