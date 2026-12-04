# REQUIREMENTS MATRIX (traced to `assignment/BRIEF.md`, `QUICKSHELF_API.md`, `BACKGROUND.md`)

| ID | Requirement (source) | What the evaluator does | Task | Acceptance test | Status |
|---|---|---|---|---|---|
| P1-1 | Pick one brand on Zepto (brief) | reads the CSV | A-04 | The brand is named in METHODOLOGY. The CSV contains all products seen, with brand marked (decision D-07) | NOT_STARTED |
| P1-2 | 3 addresses × 10 keywords (brief) | counts rows | A-03 | 30 searches attempted; per-cell outcome in METHODOLOGY | NOT_STARTED |
| P1-3 | Use the endpoints the app calls, not browser driving (brief) | reads the code | A-02 | The code uses HTTP only; no Selenium/Playwright in the collection path | NOT_STARTED |
| P1-4 | Our code pulls the data, not copied by hand (brief) | runs/reads the code | A-03 | `collect.py` reproduces the raw files | NOT_STARTED |
| P1-5 | CSV columns: locality, keyword, position, product, brand, sponsored (yes/no), price, in stock, units available, store_id, crawled_at (brief) | opens the CSV | A-04 | `verify.py` asserts the exact header (D-29) and the yes/no values | NOT_STARTED |
| P1-6 | Code and a few raw responses (brief) | looks in the repo | A-03 | `part1_zepto/raw/` has redacted samples | NOT_STARTED |
| P1-7 | Half page: how we got it and how we checked it (brief) | reads it | A-05 | METHODOLOGY.md, under 1 page | NOT_STARTED |
| P1-8 | Plus: built like a daily crawl; rate limits, retries, sessions, bot checks, location; what we couldn't get (brief) | reads it | A-05 | Each topic covered with facts | NOT_STARTED |
| P2-1 | Crawler gets **all** the data (brief) | runs it | B-03 | `status`: every expected page done or gave_up with a reason | NOT_STARTED |
| P2-2 | **Stop halfway, restart, it carries on** (brief) | **kill and restart** | B-02 | Kill test (MASTER_PLAN B-02) | NOT_STARTED |
| P2-3 | Storage that the rest of the system reads from (brief) | inspects it | COORD-01 | Single SQLite DB, schema in INTERFACES | NOT_STARTED |
| P2-4 | Checks: decide trust before showing; say what was and wasn't measured (brief) | looks at the page | B-04, C-02 | Coverage banner; not-measured list; nothing unmeasured shown as 0 | NOT_STARTED |
| P2-5 | One page a brand manager opens every morning (brief) | opens it | C-02 | 30-second test: the headline answers "how visible yesterday, up/down, where, why" | NOT_STARTED |
| P2-6 | Ask-box answers plain-English questions from our data (brief) | **asks its own questions** | C-03 | Evals and adversarial questions from D | NOT_STARTED |
| P2-7 | Show how we know its answers are right (brief) | reads it | C-04 | Eval report; tool-call evidence in the UI; numeric verifier | NOT_STARTED |
| P2-8 | Model key from an env var (brief) | sets their key | C-03 | `grep` finds no keys; `.env.example` | NOT_STARTED |
| P2-9 | Handle 429 / Retry-After; failures that aren't loud (API doc) | watches /health | B-01 | Unit tests; 429 count stays modest | NOT_STARTED |
| P2-10 | `total` is always present on a valid response; total 0 is legitimate (API doc) | – | B-01 | soft_empty vs valid_empty tests | NOT_STARTED |
| P2-11 | All 14 days via `day`, pages 1–3 at most (API doc) | – | B-02 | 2,016 queries planned; `total > 24` → malformed | NOT_STARTED |
| P2-12 | "Each piece feeding the next" (brief) | runs the README in order | COORD-04 | Dashboard and ask-box read only what crawler + quality wrote; no separate data path | NOT_STARTED |
| P2-13 | Crawler works on the evaluator's machine and maybe their config (implicit: "we run your code") | runs it | B / D | Cross-platform kill test; nothing hardcoded from the config (R-14, R-15, R-19); COORD-08 guard test green | NOT_STARTED |
| P1-9 | `price` = selling price shown to the shopper; MRP noted in METHODOLOGY if also available (brief, implied) | reads the CSV | A-04 | METHODOLOGY states which field | NOT_STARTED |
| BG-1 | First screen = positions 1–8 (background) | – | C-01 | Metric definitions | NOT_STARTED |
| BG-2 | Keep organic and sponsored apart; no single combined number (background) | – | C-01/02 | No combined metric exists | NOT_STARTED |
| BG-3 | Weight by search volume (background) | – | C-01 | Test of the weighting maths | NOT_STARTED |
| BG-4 | Check stock before blaming competition (background) | – | C-01/02 | stock_issues shown next to the drops | NOT_STARTED |
| BG-5 | Competitors: who took my slots, where, **since when** (background) | – | C-01 | slot_changes returns `since` (INTERFACES §5); test: the `since` for the brand with the largest share gain (found by SQL at run time, D-25) matches independent SQL | NOT_STARTED |
| BG-6 | Unmeasured is never shown as zero (background) | – | C-01/02/03 | Tests on the fixture's failed/suspicious cells | NOT_STARTED |
| BG-7 | One clear message; 30 seconds (background) | – | C-02 | The headline sentence is generated from data | NOT_STARTED |
| S-1 | README: how to run (brief) | runs it | COORD-06 | Fresh-clone run | NOT_STARTED |
| S-2 | README: main choices and why | reads it | COORD-06 | From DECISIONS | NOT_STARTED |
| S-3 | README: what we left out | reads it | COORD-06 | From MASTER_PLAN §6 | NOT_STARTED |
| S-4 | README: 40 stores × 150 kw × 4/day nightly | reads it | COORD-06 | Throughput, rate budget, scheduling, monitoring, backfill | NOT_STARTED |
| S-5 | README: where we disagreed with the AI's code | reads it | COORD-06 | From DECISIONS "AI disagreement" entries and REVIEW_REPORT | NOT_STARTED |
| S-6 | AI chat logs from every session | reads them | COORD-06 | Exported logs in the submission | NOT_STARTED |
| S-7 | Repo or zip runnable with README commands; link emailed | – | COORD-06 | – | NOT_STARTED |
