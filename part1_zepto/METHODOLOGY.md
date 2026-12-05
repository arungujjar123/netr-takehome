# Part 1 methodology

**Data.** Brand **Amul**. The CSV has every product listed (8,935 rows) so share of shelf can be computed; `amul_only.csv` has the 359 Amul rows. Evidence and checks: [RUN_LOG.md](RUN_LOG.md); endpoint details: [ENDPOINTS.md](ENDPOINTS.md).

**Endpoints.** HARs were used only for discovery. Our stdlib code calls the app's own API on `bff-gateway.zepto.com`.

**Location.** The brief's address text goes to Zepto's geocoder (`maps/place/autocomplete` → `place/details`, first prediction containing the pincode). `lms/api/v2/get_page` then returns the serving store, and later calls carry it as `store_id`/`store_ids` headers. The three addresses resolved to three different stores.

**Pagination.** `POST user-search-service/api/v3/search`, `pageNumber` from 0 until `hasReachedEnd`. One fresh `intentId` per search, because the server keys paging on it. Every page's returned term is checked against the query.

**Fields.**
- `position`: order of every listed slot across pages. A product shown twice (ad slot, then organic slot) has two rows.
- `sponsored`: `meta.tags[].type == "SPONSORED"`.
- `price`: `discountedSellingPrice` in ₹.
- `in stock`: `outOfStock`.
- `units available`: `availableQuantity` (0 exactly when out of stock).

**Run.** 2026-12-05, 312 requests, all HTTP 200, sequential at 2–3 s with jitter, ≤2 retries, stop on 202/403.

**Limitations.**
- No browser session means AWS WAF answers every call with a JS challenge. The session (cookies incl. `aws-waf-token`) was **copied from the operator's own logged-in browser**; we never solved the challenge. Daily runs need a fresh session when it expires.
- The app's per-request `request-signature` was neither computed nor sent. Zepto accepted calls without it.
- **Ice cream** in Whitefield and Yelahanka stopped at our 15-page cap with `hasReachedEnd=false`, so those two lists are truncated.
- Whether `units available` is true inventory or a capped value is unproven.
- MRP is only in the raw files.
- Amul has no results for protein bar, energy drink, muesli or chips. That is real, not missing data.
