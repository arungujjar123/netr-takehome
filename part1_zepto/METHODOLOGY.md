# Part 1: how we got the Zepto data and how we checked it

**Brand: Amul** (D-07). The CSV keeps *every* product in the results, so share of shelf can be computed; `amul_only.csv` is the Amul subset (359 rows).

**How.** I captured three HARs by hand in Chrome and used them only to find the endpoints (`ENDPOINTS.md`). Our own stdlib-`urllib` code then calls the same API the web app calls, on `bff-gateway.zepto.com`. For each address, the brief's text goes to Zepto's own geocoder (`maps/place/autocomplete` → `place/details`), and we take the first prediction that contains the pincode. The coordinates go to `lms/api/v2/get_page`, which returns the serving store. The store headers on later calls are built only from that response. Search is `POST user-search-service/api/v3/search`, 0-based `pageNumber`, until `hasReachedEnd`. Every page is saved with its request and `crawled_at` (`raw/`, local; 4 redacted samples in `raw_samples/`). Run: 2026-12-05 13:55–14:08 IST. 312 requests, all HTTP 200, 0 retries. 30/30 cells. 7,933 rows. Per-cell table: `RUN_LOG.md`.

**What we ran into.**
- *Bot check / login.* Without a browser session, every gateway call gets AWS WAF's JS challenge (`HTTP 202`, `x-amzn-waf-action: challenge`). We did **not** solve it in code. The session was **bootstrapped from the operator's own logged-in Chrome**: the cookies (incl. `aws-waf-token`, `accessToken`), `device_id`, `session_id`, CSRF headers and user-agent were copied into a gitignored `.env`. This is the one non-automated step; a daily crawl would need a fresh session whenever the token expires (lifetime not measured).
- *Request signing.* The web app sends a per-request `request-signature` and `x-timezone` (64-hex, unique per call). We did not reverse-engineer or replay them. Zepto accepted all 314 session calls without them (2 smoke-test calls + 312 in the run).
- *Location.* There is no "set location" call; location is client state turned into `store_id`/`store_ids`/`store_serviceability` headers. The three addresses resolved to three different stores. Each matches the store the browser got for that locality.
- *Paging state.* The server keys pagination on `intentId`: reusing it returned another keyword's results (seen in the HAR). So each (locality, keyword) gets a fresh `intentId`, and every page's returned term is checked against the query. 0 mismatches in the run.
- *Rate / retries.* Sequential, 2–3 s jittered gap, ≤2 retries on 429/5xx/network errors, hard stop on 202/401/403. Resumable per cell. No throttling was seen.

**How we checked it.** `verify.py` passes: exact D-29 header, 30/30 groups, positions contiguous, no duplicate positions, no blanks, yes/no values valid, offsets present, `amul_only.csv` == Amul subset, and 10 random rows re-derived from their raw file and item index (10/10). The parser was also run on the HAR responses (`output/har_parser_demo.csv`, labelled as *not* collected by our code). Spot-check vs the operator's 2026-12-04 Koramangala screenshot: same products and MRPs (e.g. SuperYou wafer bar at position 1, ₹42/₹65 in both); some prices and ranks had moved overnight. The Whitefield/Yelahanka screenshots were pinned at Kadugodi / Yelahanka Satellite Town, so differences there are expected and not compared.

**Field notes and what we couldn't get.**
- `price` = `discountedSellingPrice` (paise → ₹); MRP is in the raw files only.
- `units available` = `availableQuantity`, exposed on every item. It is 0 exactly when out of stock, max 224. Whether it is true store inventory or capped is **not proven**.
- `store_id` is the item's serving store; 11 distinct stores appear (primary + secondary/dark stores).
- `sponsored` = `meta.tags[].type == "SPONSORED"`.
- 1,002 repeats of the same variant later in a list were dropped (first position kept). 86% of them were a sponsored slot followed by the same product's organic slot, so the CSV keeps the ad position (see RUN_LOG).
- **Ice cream** in Whitefield and Yelahanka hit our 15-page depth cap before `hasReachedEnd` (≈ 418/408 rows each).
- Amul has **no results** for protein bar, energy drink, muesli or chips at any locality. That is real, not missing data.
- Privacy: Zepto embeds the account's user ID inside every item's `uclId`. It is redacted from the samples, and nothing personal or secret is committed (check in RUN_LOG).
