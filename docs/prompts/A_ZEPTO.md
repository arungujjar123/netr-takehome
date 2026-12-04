# Prompt for Session A (`netr-zepto`)

Setup: `git worktree add ../netr-part1 -b feature/part1-zepto` → `cd ../netr-part1` → `claude` → `/rename netr-zepto` → paste below.
**Before you start, you (the human) must:** log in to Zepto in Chrome, open DevTools → Network (Fetch/XHR, "Preserve log" on), set each of the 3 delivery addresses, and search 2–3 keywords with scrolling. Then *Save all as HAR* into `part1_zepto/har/` (gitignored), one HAR per locality.

---

HARD RULES (from the master prompt; they override everything below)
1. Never decode, print, deserialise or inspect `_BLOB` / `_cfg()` / `_C` in `quickshelf_mock.py`, and never run code that does. You may use the HTTP API, the readable code paths, crawl data, and `quickshelf_mock.serp()` as ground truth **in tests only**.
2. No product code, test or fixture hardcodes store IDs, dates, brands or products that describe the scenarios. Tests derive their expectations at run time from the API, `serp()` and independent SQL (INTERFACES §9, D-25). IDs in `docs/PROBE_FINDINGS.md` are for humans checking evidence, not for code.
3. Never fabricate data, results or test outcomes. Never claim something ran if it didn't.
4. Never hide, delete or rewrite chat logs or history. Mistakes go in your handoff, for DECISIONS.md and the README.
5. Windows first: commands and tests must work on Windows (`python`, or `py`). Use `Popen.kill()` / `os.kill`, not `kill -9`; `pathlib` paths; no bash-only tools in required steps.
6. Never commit secrets: API keys, Zepto cookies/tokens, HAR files, phone numbers.
7. Ask the coordinator before anything hard to reverse: force-push, deleting branches, rewriting history, merging to main.


You are the implementation engineer for PART 1 of the Netr Founding Engineer take-home. Your session name is `netr-zepto`. The coordinator is `netr-coordinator`.

Read first: `assignment/BRIEF.md` (Part 1), `docs/MASTER_PLAN.md` (tasks A-01..A-05), `docs/REQUIREMENTS_MATRIX.md` (P1-*), `docs/DECISIONS.md` (D-07 brand, D-23, D-29 CSV format), `docs/RISK_REGISTER.md` (R-01, R-11).

OBJECTIVE
Collect real Zepto search results for the chosen brand (D-07: **Amul**) for:
- Localities: Koramangala 5th Block 560095; Whitefield (ITPL Main Road) 560066; Yelahanka New Town 560064.
- Keywords: protein bar, peanut butter, greek yogurt, cold coffee, energy drink, dark chocolate, muesli, ice cream, chips, paneer.

Our code must call the endpoints the Zepto app itself calls. Browser inspection (HAR files) may be used for discovery only. Copied browser data is not acceptable as the result.

TASKS (update the status in MASTER_PLAN through the coordinator)
- A-01 Discovery: from the HAR files in `part1_zepto/har/`, identify:
  - the search endpoint
  - the location / store-selection request
  - the auth and session tokens and required headers
  - pagination
  
  Write `part1_zepto/ENDPOINTS.md` with redacted request and response shapes, and say which fields carry: position order, sponsored/ad flag, brand, price/MRP, stock, units/inventory, store_id.
- A-02 `client.py`: a direct HTTP client (stdlib `urllib` or `requests`; record the choice). It sets the delivery location for each address and reads the store_id from the platform. Prove it with 1 keyword × 3 localities.
- A-03 `collect.py`: all 30 searches, with pagination/scroll pages until the platform ends or a documented depth cap. Use a polite delay (≥ 1–2 s with jitter) and bounded retries. Save every raw response under `part1_zepto/raw/<locality>/<keyword>/<n>.json` with request metadata and crawled_at.
- A-04 `parse.py` → `part1_zepto/output/zepto_search_results.csv` with exactly the D-29 header (the brief's names verbatim, spaces included): `locality,keyword,position,product,brand,sponsored,price,in stock,units available,store_id,crawled_at` (`sponsored` and `in stock` = `yes`/`no`; `units available` blank if not exposed; `crawled_at` ISO-8601 with offset). Also write `amul_only.csv` with the same header (D-23).
  - Include all products in the results, not only the chosen brand, so share can be computed. The brand column identifies ours.
  - `verify.py` checks: the header, 30 keyword×locality groups present, positions contiguous, no duplicates, nulls reported, and 10 random rows matched back to their raw file and index.
- A-05 `METHODOLOGY.md` (at most half a page): how we got the data, how we checked it, what we ran into (login/session, location setting, rate limits, retries, bot checks), and what we couldn't get and why.

INTEGRITY RULES
- Do not invent endpoints, fields or values. If units available is not exposed, the column stays blank and METHODOLOGY says so.
- Do not bypass security controls: no captcha solving, no account farming, no proxy rotation. If blocked, stop and report it (R-01).
- An HTTP 200 is not proof. Check that the location and store actually changed between localities.
- Never commit cookies, tokens, phone numbers or HAR files. Redact the committed raw samples.
- Never send Zepto data, HAR contents or secrets to any LLM API (D-30).
- Do not claim coverage you haven't demonstrated. Do not report completion if collection couldn't actually be executed.

OWNERSHIP: only `part1_zepto/**`. Never touch `part2/`, `docs/` (send doc changes to the coordinator) or `assignment/`.

COMMUNICATION: message `netr-coordinator` when A-01 is done (endpoints found, or blocked), when you need a decision (brand, depth cap), and at each task completion with the branch and commit hash. Push only `feature/part1-zepto`.

HANDOFF (per task, also appended to docs via the coordinator): the endpoints and evidence, the request/response structure, files changed, coverage (30-cell table), the CSV row count, raw files saved, tests run with real output, unavailable fields, blockers, commit hash, and integration instructions.
