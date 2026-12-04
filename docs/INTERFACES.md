# INTERFACES (contract v1). Frozen once the coordinator tags `contract-v1`

Owner: coordinator. Only the coordinator changes this file. Workers who need a change message `netr-coordinator` **before** implementing it.

---

## 1. Repository layout and file ownership

```
netr-takehome/
├── assignment/                     READ-ONLY. The original brief, API doc and background
├── quickshelf_mock.py              READ-ONLY. Supplied server
├── docs/                           Coordinator (D writes only docs/REVIEW_REPORT.md)
├── part1_zepto/                    Session A (netr-zepto)
│   ├── client.py  collect.py  parse.py  verify.py
│   ├── har/            (gitignored. HAR files contain cookies/tokens)
│   ├── raw/            saved raw responses (redacted samples get committed)
│   ├── output/zepto_search_results.csv
│   └── METHODOLOGY.md  (the half-page)
├── part2/
│   ├── shared/                     Coordinator: schema.sql, db.py, contracts.py, config.py
│   │   └── fixtures/build_fixture_db.py
│   ├── collector/                  Session B (netr-backend): API client, limiter, retries, task queue, CLI
│   ├── storage/                    Session B: write repository (transactions, raw archive)
│   ├── quality/                    Session B: coverage, aliases, day trust, check_results, CLI
│   ├── analytics/                  Session C (netr-frontend): allowlisted read operations (metrics)
│   ├── dashboard/                  Session C: HTTP server, JSON endpoints, static page
│   └── askbox/                     Session C: LLM adapter, tools, fallback, numeric verifier, evals/
├── tests/
│   ├── part2/collector/  tests/part2/quality/     Session B
│   ├── part2/analytics/  tests/part2/askbox/      Session C
│   └── integration/                               Coordinator
├── data/                           gitignored (SQLite databases)
├── .env.example                    Coordinator
└── README.md                       Coordinator (workers send their sections through handoffs)
```

Rule: a session edits **only** its own paths. Anything shared goes through the coordinator.

## 2. Runtime and commands (frozen)

- Python 3.10+. **Standard library only**, with one exception: the LLM call may use the official SDK, *or* raw `urllib`. C decides and records it in DECISIONS.
- Tests: `python -m unittest discover -s tests -t .`. They have to run without an API key.

| Command | Owner |
|---|---|
| `python quickshelf_mock.py` | supplied |
| `python -m part2.collector crawl [--db data/quickshelf.db] [--base-url http://127.0.0.1:8765] [--rps 10] [--workers 6] [--retry-gave-up]` | B |
| `python -m part2.collector status [--db ...]` (pages done/pending/gave_up, by outcome) | B |
| `python -m part2.quality run [--db ...]` (writes the quality tables, prints a summary) | B |
| `python -m part2.dashboard [--db ...] [--port 8000]` | C |
| `python -m part2.askbox "question" [--db ...]` | C |
| `python -m part2.askbox.evals [--db ...]` | C |
| `python -m part2.shared.fixtures.build_fixture_db --out data/fixture.db` | Coordinator |

Environment variables (`.env.example`):

| Var | Default | Used by |
|---|---|---|
| `NETR_DB_PATH` | `data/quickshelf.db` | all |
| `QUICKSHELF_BASE_URL` | `http://127.0.0.1:8765` | B |
| `ANTHROPIC_API_KEY` | (none). The ask-box falls back to deterministic mode | C |
| `NETR_LLM_MODEL` | `claude-sonnet-5-5` | C |

## 3. SQLite schema (`part2/shared/schema.sql`)

```sql
PRAGMA journal_mode=WAL;

-- reference data (B writes from /v1/stores, /v1/keywords)
CREATE TABLE IF NOT EXISTS stores   (store_id TEXT PRIMARY KEY, name TEXT, city TEXT, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS keywords (keyword TEXT PRIMARY KEY, monthly_searches INTEGER NOT NULL);

-- crawl bookkeeping (B)
CREATE TABLE IF NOT EXISTS crawl_runs (
  run_id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT CHECK(status IN ('running','finished','interrupted')), base_url TEXT);

CREATE TABLE IF NOT EXISTS crawl_tasks (           -- one row per PAGE; the resume mechanism
  store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  state TEXT NOT NULL CHECK(state IN ('pending','in_flight','done','gave_up')),
  attempts INTEGER NOT NULL DEFAULT 0, last_outcome TEXT, updated_at TEXT,
  PRIMARY KEY (store_id, keyword, day, page));

CREATE TABLE IF NOT EXISTS fetch_log (             -- one row per HTTP ATTEMPT, never deleted
  fetch_id INTEGER PRIMARY KEY, run_id INTEGER, store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  attempt INTEGER, http_status INTEGER, outcome TEXT NOT NULL, detail TEXT,
  latency_ms INTEGER, fetched_at TEXT NOT NULL,
  CHECK (outcome IN ('ok','valid_empty','rate_limited','server_error','upstream_error','timeout','network_error',
                     'soft_empty','store_mismatch','malformed','bad_request')));

CREATE TABLE IF NOT EXISTS raw_responses (         -- raw evidence, written in the same txn as fetch_log
  fetch_id INTEGER PRIMARY KEY REFERENCES fetch_log(fetch_id), headers TEXT, body TEXT);

-- accepted data (B). Written ONLY for outcome IN ('ok','valid_empty')
CREATE TABLE IF NOT EXISTS serp_pages (
  store_id TEXT, keyword TEXT, day TEXT, page INTEGER,
  total INTEGER NOT NULL, has_next INTEGER NOT NULL, fetch_id INTEGER NOT NULL,
  PRIMARY KEY (store_id, keyword, day, page));

CREATE TABLE IF NOT EXISTS serp_rows (
  store_id TEXT, keyword TEXT, day TEXT, position INTEGER, page INTEGER,
  product_id TEXT, title TEXT, brand TEXT, price INTEGER, mrp INTEGER,
  in_stock INTEGER NOT NULL, sponsored INTEGER NOT NULL, fetch_id INTEGER NOT NULL,
  PRIMARY KEY (store_id, keyword, day, position));

-- quality outputs (B writes; C reads). THE trust interface
CREATE TABLE IF NOT EXISTS query_coverage (        -- one row per store x keyword x day (all 2,016 expected)
  store_id TEXT, keyword TEXT, day TEXT,
  status TEXT NOT NULL CHECK(status IN ('complete','partial','valid_empty','failed','suspicious','not_collected')),
  first_screen_ok INTEGER NOT NULL,   -- 1 if positions 1-8 are trustworthy
  deep_ok INTEGER NOT NULL,           -- 1 if ALL positions are trustworthy
  total INTEGER, pages_expected INTEGER, pages_ok INTEGER, reason TEXT,
  PRIMARY KEY (store_id, keyword, day));

CREATE TABLE IF NOT EXISTS store_aliases (         -- every store has a row; canonical = itself if no alias
  store_id TEXT PRIMARY KEY, canonical_store_id TEXT NOT NULL, evidence TEXT);

CREATE TABLE IF NOT EXISTS day_trust (
  day TEXT PRIMARY KEY, verdict TEXT CHECK(verdict IN ('trusted','degraded','untrusted')),
  first_screen_coverage REAL, deep_coverage REAL, notes TEXT);

CREATE TABLE IF NOT EXISTS check_results (
  run_at TEXT, check_name TEXT, severity TEXT CHECK(severity IN ('pass','warn','fail')), scope TEXT, detail TEXT);
```

## 4. Status vocabularies (`part2/shared/contracts.py`)

### 4.1 Per-attempt `fetch_log.outcome`
| outcome | Condition | Retry? | Data stored? |
|---|---|---|---|
| `ok` | 200, all fields valid, identity matches, `total > 0` | – | yes |
| `valid_empty` | 200, `total == 0`, `results == []`, `has_next == false` | – | yes (serp_pages only) |
| `rate_limited` | 429 | wait `Retry-After`. **Doesn't count** toward the attempt cap | no |
| `server_error` | 500 / other 5xx except 502 | yes, backoff and jitter | no |
| `upstream_error` | 502 | yes, a **small cap** (it was persistent in the probe) | no |
| `timeout` / `network_error` | no response within 12 s / connection error | yes | no |
| `soft_empty` | 200 but `total` missing (the silent failure) | yes | no |
| `store_mismatch` | 200 but echoed `store_id`/`keyword`/`day`/`page` ≠ the request | yes (small cap), then flagged suspicious | no |
| `malformed` | Bad JSON or schema, wrong positions, count ≠ `min(8, total-8(p-1))`, `has_next` inconsistent, `total` disagrees with page 1, duplicate product_id | yes (small cap) | no |
| `bad_request` | 400/404 | no (it's a bug), log it | no |

### 4.2 Per-page `crawl_tasks.state`
`pending → in_flight → done | gave_up`. On startup, `in_flight` becomes `pending`. A `done` page with `has_next` inserts the next page as `pending` **in the same transaction**.

### 4.3 Per-query `query_coverage.status` (what metrics use)
| status | Meaning | first_screen_ok | deep_ok |
|---|---|---|---|
| `complete` | page 1 and every expected page accepted | 1 | 1 |
| `valid_empty` | page 1 accepted with total = 0 | 1 | 1 |
| `partial` | page 1 accepted, a later page gave up | 1 | 0 |
| `failed` | page 1 gave up (transient causes) | 0 | 0 |
| `suspicious` | page 1 gave up on store_mismatch/malformed | 0 | 0 |
| `not_collected` | no task finished (crawl incomplete) | 0 | 0 |

### 4.4 `day_trust.verdict`
- `trusted`: first_screen_coverage ≥ 0.98 and no suspicious queries.
- `degraded`: first_screen_coverage ≥ 0.80, or deep_coverage < 0.98.
- `untrusted`: otherwise.

Coverage is computed over **canonical** stores.

## 5. Metric definitions (C implements them in `part2/analytics/`. They may not be redefined)

Common rules:
- Brand = `Peakfuel` by default, and any brand is allowed.
- **First screen** = positions 1–8.
- **Measured observation** = a (canonical store, keyword, day) with `first_screen_ok = 1`.
- **Aliased stores** (`store_aliases.canonical_store_id ≠ store_id`) are excluded. Only the canonical one counts.
- **Weighting**:
  - Each keyword's value is averaged over its measured (store, day) observations.
  - Keywords are then combined with weight `monthly_searches`, using only keywords that have at least one measured observation.
  - Stores and days get equal weight. There's no store-level demand data, and this is recorded in DECISIONS.
- **Missing data**: an operation with no measured observations returns `value: null` and a `reason`. **Never 0.**
- `valid_empty` observations count as measured for coverage. Their share is *undefined* (there was no list to appear in), so they're excluded from the share average and reported as "no results".
- **Coverage disclosure**: every result carries `coverage = {expected_obs, measured_obs, weighted_coverage}`, where `weighted_coverage = Σ_k w_k·(measured_k/expected_k) / Σ_k w_k`.
  - Display rule: ≥ 0.8 shown normally; 0.5–0.8 shown with a "low coverage" badge; < 0.5 shown as "insufficient coverage".

| Metric | Numerator | Denominator | Notes |
|---|---|---|---|
| **Organic first-screen share** | brand rows with `sponsored = 0`, position ≤ 8 | all rows with `sponsored = 0`, position ≤ 8 | per observation, then aggregated as above |
| **Sponsored first-screen share** | brand rows with `sponsored = 1`, position ≤ 8 | all rows with `sponsored = 1`, position ≤ 8 | null if the observation had no sponsored slots |
| **First-screen presence** | measured observations where the brand has ≥ 1 organic row in 1–8 | measured observations with total > 0 | a simple "are we there at all" |
| **Best organic position** | min position of a brand organic row | – | if absent from 1–8 and `deep_ok = 0`, report "> 8 (positions 9+ not measured)" and not a number |
| **First-screen in-stock rate** | brand rows in 1–8 with `in_stock = 1` | brand rows in 1–8 | |
| **Persistent stock-out** | (product_id, canonical store) OOS in **all** its observed listings on each of ≥ 3 consecutive measured days ending on the latest measured day → `alert`. Exactly 2 → `watch` | – | Threshold validated on the data (D-11). Return `since` = the first day of the streak |
| **Competitor share** | the same two share metrics, per other brand | | |

**Headline message** (dashboard, rule-based, no LLM): the largest volume-weighted change in organic share between the last 7 days and the previous 7. Name the keyword × city/store and the brand that gained the most of those slots, and attach any `alert` stock-out in the same scope. If coverage < 0.8, prefix it with the coverage warning.

Periods: anchor = **D = the latest day with data** (2026-11-14), **not the wall clock**.
- "yesterday/latest" = D.
- "this week" = D-6..D. "last week" = D-13..D-7.
- "trend" = D vs the mean of D-7..D-1.
- Every answer states the absolute dates.

## 6. Allowlisted analytics operations (`part2/analytics/ops.py`)

Used by **both** the dashboard and the ask-box. The ask-box can call nothing else, and the LLM never writes SQL.

```
visibility(start, end, keywords=None, stores=None, city=None, brand="Peakfuel")
    -> organic_share, sponsored_share, presence, in_stock_rate (+ per-keyword breakdown)
compare_periods(a_start, a_end, b_start, b_end, by="keyword"|"store"|"city"|None, brand="Peakfuel")
top_changes(a_start, a_end, b_start, b_end, by="keyword"|"store"|"keyword_store", n=5, brand="Peakfuel")
competitors(start, end, keywords=None, stores=None, city=None, kind="organic"|"sponsored", n=5)
slot_changes(keyword, a_start, a_end, b_start, b_end, store=None, city=None)
                                   -> which brands gained/lost first-screen slots
stock_issues(start, end, stores=None, brand="Peakfuel")
                                   -> persistent stock-outs with since-date, keywords affected
coverage(start, end)               -> query_coverage / day_trust summary, aliases, not-measured list
list_scope()                       -> valid stores, cities, keywords, brands, day range (for validation)
```

Return envelope (every op):
```json
{"op": "visibility", "args": {...validated...},
 "scope": {"days": ["2026-11-08", "2026-11-14"], "stores": ["S01", "..."], "keywords": ["..."], "excluded_aliases": ["S07"]},
 "value": {...} ,
 "coverage": {"expected_obs": 0, "measured_obs": 0, "weighted_coverage": 0.0},
 "caveats": ["2026-11-09: positions 9-24 not measured for S01,S02,S04,S05,S06 (persistent 502)"],
 "sql": ["SELECT ..."]}
```
Argument validation: unknown store/keyword/city/brand, or a day outside the data range, raises `ScopeError(message)`. The ask-box turns that into "we don't have data for X" and never guesses.

## 7. Dashboard HTTP API (C-internal, listed so D can test it)

| Endpoint | Returns |
|---|---|
| `GET /` | the single page |
| `GET /api/summary?day=YYYY-MM-DD` | headline: latest vs previous 7-day, organic and sponsored, coverage, the one-line message |
| `GET /api/keywords?day=` | per-keyword table (weight, organic, sponsored, Δ, best position, coverage) |
| `GET /api/stores?day=` | per-store table |
| `GET /api/stock?day=` | persistent stock-outs |
| `GET /api/competitors?day=` | top brands by organic and sponsored share, Δ |
| `GET /api/coverage` | day_trust, not-measured list, aliases |
| `POST /api/ask {"question": "..."}` | `{"answer", "mode": "llm"|"fallback", "tool_calls": [envelopes], "verified": bool, "unverified_numbers": []}` |

## 8. Fixture database (coordinator, COORD-02)

`build_fixture_db.py` imports `quickshelf_mock.serp()` and writes **every table above** for all 12 × 12 × 14, then injects:
- a persistent 502 (pages 2–3 gave up → `partial`)
- a soft-empty that was later retried OK
- a `store_mismatch` → `suspicious`
- one `failed` page 1
- `valid_empty` (matcha powder in Pune)
- S07 aliased to S03

C builds against it. B's integration test asserts that the real crawl produces the **same `query_coverage` statuses** for the same kinds of situation.
