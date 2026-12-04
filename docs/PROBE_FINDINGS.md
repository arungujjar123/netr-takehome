# QuickShelf behaviour probe (verified by running it, 2026-12-04)

Method: a throwaway script (not part of the submission) with 8 threads and up to 8 attempts per page.
It crawled every store × keyword × day and followed `has_next`.

| Observation | Result |
|---|---|
| Total requests / pages OK | 8,225 requests → 5,597 valid pages |
| 429 rate limited | 1,816. Without a client-side limiter, 8 threads hit the limit constantly. **Need a limiter at about 10 req/s** |
| 500 random | 183 (~2%). A retry fixes them |
| **200 without `total` (soft-empty)** | 234 (~3%). A retry fixes them. Must never be stored as an empty search |
| **502 persistent** | Only **2026-11-09**, stores **S01, S02, S04, S05, S06**, pages 2–3 only. Retrying 8 times did not help. Page 1 is OK, so these searches are first-screen-only |
| **store_id mismatch** | **0 observed.** The "moved" code path is inactive in this config. Keep the check, since it's cheap and the server code supports it |
| Legit empty (`total: 0`) | matcha powder in all Pune stores (S08–S12): 5 store-keyword pairs × 14 days |
| Slow (>5 s) | Only S10 (151 requests). A timeout of about 12 s works |
| S03 vs S07 | Identical page 1 in 42 of 42 samples, with the same lat/lng. **S07 is an alias of S03, so count it once** |
