# ARCHITECTURE

## 1. Part 2 data flow
```
quickshelf_mock (HTTP, :8765)
      │  GET /v1/stores, /v1/keywords, /v1/search (page 1..3)
      ▼
part2/collector  ── limiter (≤10 rps) → HTTP (12 s timeout) → validate → classify outcome
      │                one SQLite transaction per attempt: fetch_log + raw_responses
      │                (+ serp_pages + serp_rows + task done + next-page task, if accepted)
      ▼
data/quickshelf.db (SQLite, WAL)  ◄── part2/quality: query_coverage, store_aliases, day_trust, check_results
      ▼
part2/analytics  (allowlisted read ops, metric definitions, coverage envelope)
      ├──► part2/dashboard  (stdlib http.server: JSON API + one static HTML page, vanilla JS, inline SVG)
      └──► part2/askbox     (LLM picks op+args → ops execute → LLM writes → numeric verifier; fallback w/o key)
```

**Why this shape.** The evaluator runs it on a laptop, so there's nothing to install: the LLM is called over stdlib `urllib` (D-30). A single SQLite file is enough at about 6k pages. Transactions give us resumability almost for free. Storing raw evidence in the same transaction means a row can never exist without its raw response.

## 2. QuickShelf server, verified behaviour
Source: reading `quickshelf_mock.py`, plus a full probe crawl on 2026-12-04 (`docs/PROBE_FINDINGS.md`, every fact source-tagged). Nothing in this table comes from the hidden config (D-24).

| # | Behaviour | Verified how | Rule |
|---|---|---|---|
| 1 | 12 stores (S01–S07 Bengaluru, S08–S12 Pune), 12 keywords, 14 days, ≤ 3 pages × 8 | API + probe | Enumerate from the API, never hardcode |
| 2 | Global token bucket of 12 rps, burst 12. 429 with Retry-After 1–3 s | code + probe (1,816 × 429 with no limiter) | Client limiter ≤ 10 rps; obey Retry-After; 429 doesn't count as an attempt. `/v1/stores` and `/v1/keywords` are rate limited too (only `/health` is exempt), so reference fetches use the same limiter and retry |
| 3 | Random 500 (~3% in code, ~2% observed) | code + probe | Retry with bounded backoff |
| 4 | **200 without `total`** (~4% in code, ~3% observed) | code + probe | `soft_empty`, retry, never store |
| 5 | **Persistent 502 on pages > 1** for one (day, set of stores) | probe: 2026-11-09, S01/S02/S04/S05/S06 | Small cap, then gave_up. The query is `partial` (first screen is still OK) |
| 6 | One store's requests take 8 s 30% of the time | probe: S10 | 12 s timeout; doesn't block other workers |
| 7 | Response `store_id` can differ from the request ("moved" path) | code path exists. **0 observed in the probe.** Whether it's enabled can't be known from readable code (the earlier "inactive in this config" claim came from the decoded config and was removed, D-24) | Check anyway: `store_mismatch` → suspicious. Tested with a fake server |
| 8 | `total: 0` legitimately, for a keyword in a whole city | probe: matcha powder in all of Pune | `valid_empty` |
| 9 | A store aliased to another (identical SERPs) | probe: S07 ≡ S03, 42/42 samples, same lat/lng | Quality detects it from the data and analytics counts it once |
| 10 | Business events: a competitor ad push in one city from some date, and a Peakfuel SKU out of stock in some stores from some date | code (generic shape only) | **Must be detected from the data.** The `_BLOB` config is not decoded and nothing is hardcoded |
| 11 | Positions 1 and 5 are sponsored in the code | code | Observed, not documented. Don't hardcode; the `sponsored` flag is the truth |

Ground-truth totals for the supplied config (PROBE_FINDINGS §2; source: serp() ground truth + probe data; for humans checking evidence, never hardcoded in tests, D-25): 2,016 queries, 5,712 pages for a perfect crawl, 110 of them unreachable because of the persistent 502 → 5,602 accepted. Our crawler plans 5,657 pages planned = **5,602 done + 55 gave_up** (page 2, 502); the 55 page-3s behind them are never planned (§4.3). The 502 is deterministic; retrying it can't help.

Assumptions that aren't verified, and are therefore not relied on: that the server stays deterministic across restarts (it is seeded, but `CHAOS` isn't); that page boundaries are stable (they are in the code, but we validate `total` across pages anyway).

## 3. Crawler design (B)
- **Planning**: `INSERT OR IGNORE` page-1 tasks for every store × keyword × day. This is idempotent.
- **Workers**: a ThreadPoolExecutor (6 threads) sharing one token-bucket limiter. A single writer thread or lock serialises SQLite writes.
- **Attempt caps**:
  - transient (500, timeout, network, soft_empty): 6
  - persistent-looking (502, store_mismatch, malformed): 3
  - 429: not counted, but each one pauses the shared limiter for Retry-After (D-17); safety ceiling of 50 in a row.
- **Days** come from the API doc's stated range (there is no days endpoint), as a CLI option `--days 2026-11-01:2026-11-14`. Recorded as an assumption. A preflight (D-28) checks that the first and last day are accepted and the days either side return 400, and stops with a clear message if not. Optional `--stores` / `--keywords` filters (default: all) serve the scoped kill test (D-27) and backfills.
- **Progress**: one line every 5 s (done/pending/gave_up, req/s, 429 count).
- **Resume**: on start, `in_flight → pending`, then process every `pending`. `gave_up` pages are only retried with `--retry-gave-up`.
- **Graceful stop**: on SIGINT, finish in-flight requests and mark the run interrupted. SIGKILL is covered by the transactions.

## 4. Ask-box design (C)
1. A tool-use call with tools = the ops in INTERFACES §6 and a system prompt containing the metric definitions, the dataset's day range, and the rule "relative dates are anchored on D".
2. Ops validate their arguments (`ScopeError` gives an honest "no data").
3. The model writes the answer **only from the tool results**.
4. **Numeric verifier**: extract every number from the answer. Each must match a number in that turn's tool results, within rounding. If any doesn't, return the deterministic templated answer and flag it.
5. The UI shows the answer, a "how we got this" drawer (ops, args, scope, coverage, caveats, SQL) and the mode (llm or fallback).
6. **Fallback with no key**: a rule-based parser (keyword, store, city, period and intent matched against `list_scope()`), the same ops, and a templated answer.
7. **Providers (D-30)**: one adapter module, three providers (Gemini, Anthropic, OpenAI) behind the same tool-calling interface, picked by `NETR_LLM_PROVIDER` or the first key present (Gemini → Anthropic → OpenAI). Only crawl-derived analytics and the user's question are sent; never Part 1 data or secrets.

How we know it's right: evals with expected values from independent SQL, cross-checked against `quickshelf_mock.serp()`; honesty cases; the verifier; and visible evidence.

## 5. Part 1 design (A)
HAR capture (by the human) → document the endpoints → `client.py` (session, location, search) → `collect.py` (3 × 10, polite delay, raw saved per request) → `parse.py` → CSV → `verify.py`. Secrets, cookies and HAR files are gitignored. Committed raw samples are redacted.
