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
| COORD-01 | Freeze the contract | Coord | `docs/*`, `part2/shared/{schema.sql,db.py,contracts.py,config.py}`, `.env.example` | – | INTERFACES.md complete. schema.sql applies on an empty database. Enums in contracts.py match INTERFACES. Tagged `contract-v1` | `python -c "import part2.shared.db as d; d.connect(':memory:')"` + `tests/integration/test_contract.py` | **COMPLETE** (evidence in PROGRESS, 2026-12-04) |
| COORD-02 | Fixture database | Coord | `tests/fixtures/**` | COORD-01 | Builds `data/fixture.db` + `data/fixture_manifest.json` per INTERFACES §8. Injection cells picked by seeded RNG, no hardcoded IDs (D-26) | Script prints counts by `query_coverage.status`; all 6 present, including not_collected; `tests/integration/test_fixture.py` | **COMPLETE** (evidence in PROGRESS, 2026-12-04) |
| COORD-03 | README skeleton and `.gitignore` | Coord | `README.md`, `.gitignore` | COORD-01 | Sections exist for every brief item | – | **COMPLETE** (README draft + .gitignore) |
| COORD-08 | Hidden-config guard test | Coord | `tests/integration/test_no_hidden_config.py` | COORD-01 | Fails if any file under `part2/` or `tests/` (except the guard itself) references `_BLOB`, `_cfg` or `_C[` | Run it green. Plant a file to show it fails, then delete the plant | **COMPLETE** (evidence in PROGRESS, 2026-12-04) |
| A-01 | Endpoint discovery | **Human** + A | `part1_zepto/har/` (gitignored), `part1_zepto/ENDPOINTS.md` | – | Search, location/store-selection and auth/session requests identified, with the request and response shapes documented | A redacted sample request/response pair per endpoint | **COMPLETE** (reported by netr-zepto at `365d4d4`; **not independently verified**: Part 1 files are off-limits to the coordinator) |
| A-02 | Direct client and location setting | A | `part1_zepto/client.py` | A-01 | Our code sets the delivery location for each of the 3 addresses and gets the store_id from the platform | 1 keyword × 3 localities succeed. The raw JSON shows different stores/results | **COMPLETE** (live 2026-12-05; 312/312 HTTP 200; distinct primary store per locality) |
| A-03 | Full collection and raw archive | A | `part1_zepto/collect.py`, `raw/` | A-02 | All 30 searches attempted. Each raw response saved with a timestamp. Paging/scroll handled. Polite rate | Coverage table: 30/30, or failures listed with the reason | **COMPLETE** (30/30 cells; full raw archive local; 4 redacted samples in `raw_samples/`) |
| A-04 | CSV and verification | A | `parse.py`, `verify.py`, `output/` | A-03 | Exact brief columns. Every CSV row traceable to a raw file and an index. `units available` only if the source exposes it, otherwise blank and documented | verify.py: row counts, duplicates, nulls, random rows matched to raw | **COMPLETE** (`4bb2dc3`: 8,935 / 359 rows; verify.py PASS reported; coordinator re-checked the CSVs and ran a secret scan) |
| A-05 | Half-page methodology | A | `part1_zepto/METHODOLOGY.md` | A-04 | How the data was collected and checked, what we ran into, what we couldn't get and why | – | **COMPLETE** (METHODOLOGY.md 301 words + RUN_LOG.md; ENDPOINTS §6 updated) |
| B-01 | HTTP client, limiter, retry policy | B | `part2/collector/**` | COORD-01 | Global limiter ≤ 10 rps. Retry-After honoured. Bounded backoff with jitter. 12 s timeout. Every outcome from INTERFACES §4.1 classified. Reference endpoints use the same limiter and retry. Days preflight (D-28) | Unit tests with a fake server for 429/500/502/timeout/soft_empty/mismatch/malformed/valid_empty | **COMPLETE** (verified by coordinator 2026-12-05 at `bc6b144`; evidence in PROGRESS) |
| B-02 | Task queue, resume, per-page transaction | B | `part2/collector/**`, `part2/storage/**` | B-01 | Page accepted + rows + raw + task state in **one transaction**. `in_flight` reset on start. Idempotent re-plan. SIGINT and SIGKILL safe | **Kill test** (`Popen.kill()`, D-20, D-27): kill the real crawler at 3 random points, restart, let it finish. Assert that every accepted page equals `serp()`, no `done` page was re-fetched (fetch_log), and there are no orphan rows. The scoped version (2 stores picked from the API at run time) runs in the default suite; the full-size version runs with `NETR_SLOW_TESTS=1`, output pasted in PROGRESS | **COMPLETE** (verified by coordinator 2026-12-05 at `bc6b144`; evidence in PROGRESS) |
| B-03 | Full crawl | B | – | B-02 | Every expected page is `done` or `gave_up` with a reason. `status` CLI | Status output in the handoff. Automated (generic): every gave_up page failed only on persistent outcomes; every accepted page equals `serp()`. Human check for the supplied config (PROBE_FINDINGS §2): 5,657 pages planned = **5,602 done + 55 gave_up** (page 2, 502); the 55 page-3s behind them are never planned (§4.3), 70 `valid_empty` queries | **COMPLETE** (verified by coordinator 2026-12-05 at `bc6b144`; evidence in PROGRESS) |
| B-04 | Quality checks | B | `part2/quality/**` | B-03, COORD-02 | Fills query_coverage (all 2,016), store_aliases (detected from the data), day_trust, check_results | Tests on the fixture: statuses equal the manifest's. On the real DB (generic, INTERFACES §9): alias groups equal those computed from `serp()` in the test, no false positives from empty-only matches; each day's verdict equals the §4.4 rule recomputed from query_coverage (a few partial queries can still be `trusted`; any suspicious query makes it at best `degraded`). Human check (supplied config): one alias, 2026-11-09 `degraded` | **COMPLETE** (verified by coordinator 2026-12-05 at `bc6b144`; evidence in PROGRESS) |
| C-01 | Analytics ops | C | `part2/analytics/**` | COORD-02 | Every op in INTERFACES §6 with the envelope. Null with a reason, never 0. Aliases excluded | Tests: each metric recomputed with **independent SQL** in the test, compared on the fixture | **COMPLETE** (verified by coordinator 2026-12-05 at `6be1b6b`; evidence in PROGRESS) |
| C-02 | Dashboard | C | `part2/dashboard/**` | C-01 | One page. The headline message is readable in 30 s. Organic and sponsored separate. Keyword and store tables. Stock alerts. Competitors. Coverage banner. Unmeasured shown as "—" with a reason | Screenshot. An API test per endpoint. Partial-coverage day renders the warning | **COMPLETE** (verified by coordinator 2026-12-05 at `f7d0964`; C-04 = fallback mode; the LLM-mode run needs the Gemini key) |
| C-03 | Ask-box | C | `part2/askbox/**` | C-01 | LLM → allowlisted op(s) → answer with dates, scope, coverage, numbers. Numeric verifier. Deterministic fallback without a key. Provider adapter per D-30: Gemini (P0, live) and Anthropic (P0) behind one tool-calling interface; selection by env; keys from env; model names from official docs. A provider 429 or error degrades to the fallback answer, labelled | Unit test of the verifier. Fallback works with no key. Provider-selection tests. Anthropic adapter tested on mocked API responses. One live Gemini question with its real output in the handoff | **COMPLETE** (verified at `9a8fd6e`; live LLM 18/28 → 26/28 by the eval, 23/28 honest; the 9a8fd6e follow-up isn't yet measured live) |
| C-04 | Ask-box evals | C | `part2/askbox/evals/**` | C-03 | 25–30 questions incl. trick ones (unknown city, out-of-range date, unmeasured, aliased store, "combined visibility", prompt injection). Expected values from independent SQL. Scenario subjects (which brand, store, day) are found by SQL at run time, not hardcoded (D-25) | `python -m part2.askbox.evals`: pass rate in fallback mode (default). LLM mode only with `NETR_LLM_EVALS=1` (Gemini, rate-limited, 429-tolerant), output recorded | **COMPLETE** (verified by coordinator 2026-12-05 at `f7d0964`; C-04 = fallback mode; the LLM-mode run needs the Gemini key) |
| C-05 | Switch to the real database | C | – | B-04, C-01..04 | Everything passes on `data/quickshelf.db` | Eval rerun output | **COMPLETE** (verified by coordinator 2026-12-05 at `b2c8361`, fallback mode; evidence in PROGRESS) |
| C-06 | OpenAI adapter (P1) | C | `part2/askbox/**` (adapter module), its tests | C-03 | Same interface as the other two; selected per D-30 | Unit tests against mocked OpenAI responses; README states it wasn't tested live | NOT_STARTED |
| COORD-04 | Integration | Coord | merges, `tests/integration/**` | B-04, C-05 | From a fresh clone, the README sequence works end to end | Integration test log | **COMPLETE** (`integration` = main + B + C + Part 1 `4bb2dc3`; root 155 OK (skipped=1), Part 1 6 OK) |
| D-01 | Independent audit #1 | D | `docs/REVIEW_REPORT.md` | COORD-04 | Report per the reviewer prompt | Commands and outputs inside the report | **COMPLETE** (`docs/REVIEW_REPORT.md`, committed unchanged; DO NOT SHIP until P0s close) |
| COORD-05 | Fixes from the audit | Coord → owners | per owner | D-01 | Every P0/P1 fixed or explicitly accepted in DECISIONS | D re-verifies (D-02) | IN_PROGRESS (P1-1, P1-2, D-49, P2-8, P2-9 fixed at `29a583d`, verified and merged; final LLM run 27/30 merged `6fc2771`; ask-box frozen (D-51); reviewer re-check D-02 running; P2-1/4/5 not done) |
| COORD-06 | Submission | Coord | `README.md`, packaging | all | Checklist in INTEGRATION_CHECKLIST all ticked | Fresh-clone run log | NOT_STARTED |
| COORD-07 | Chat logs | Coord | `chat_logs/` | all sessions done | A transcript from every session (coordinator, A, B, C, D), secrets redacted | `ls chat_logs/`; a grep for tokens finds nothing | NOT_STARTED |

## 4. Dependency graph
```
COORD-01 ─┬─► COORD-02 ─┬─► C-01 ─► C-02
          │             │      └──► C-03 ─► C-04 ─┐
          │             └──────────────► B-04 ◄───┼── B-03 ◄─ B-02 ◄─ B-01 ◄─ COORD-01
          │                                       ▼
          │                              C-05 ─► COORD-04 ─► D-01 ─► COORD-05 ─► COORD-06
A-01 ─► A-02 ─► A-03 ─► A-04 ─► A-05 ──────────────────────────────────────────┘ (independent)
```
These are truly parallel after COORD-01/02: **A-* ‖ B-01..03 ‖ C-01..04**. COORD-03 and COORD-08 hang off COORD-01 and block nothing.

## 5. Four-day schedule
| Day | Coordinator | A (Zepto) | B (data) | C (UI/AI) | D |
|---|---|---|---|---|---|
| 1 | COORD-01, 02, 03, 08 by midday | **You do the HAR capture**, then A-01, A-02 | B-01, B-02 | C-01 on the fixture | – |
| 2 | Track, answer interface questions | A-03, A-04 | B-02 kill test, B-03, B-04 | C-02, C-03 | – |
| 3 | COORD-04 integration | A-05 | Fix integration issues | C-04, C-05, C-06 (P1) | **D-01 in the evening** |
| 4 | COORD-05, 06, README, chat logs | Fixes | Fixes | Fixes | D-02 re-verify |

## 6. Out of scope (we will not build these)
- Docker, Postgres, Redis, queues, microservices, Kubernetes, auth, multi-user.
- Free-form LLM-to-SQL. A chat history database. Streaming responses.
- More than one page. A chart library or JS framework. A build step.
- Forecasting or "AI insights" beyond the defined metrics.
- A Part 2 scheduler/cron. The 40 × 150 × 4 design is **written** in the README, not built.
- For Part 1: bypassing bot checks, account farming, or proxy rotation.
