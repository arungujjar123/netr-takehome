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

## Business signals visible in the probe data (computed from responses, not from `_BLOB`)
These are **expected findings** for tests and evals. Code must detect them generically and must **never hardcode** them.

| Signal | Evidence |
|---|---|
| Peakfuel organic first-screen share drops in **Bengaluru from about 2026-11-11** | City mean (unweighted): ~0.35–0.38 on Nov 1–10 → 0.30–0.34 on Nov 11–14. Pune is flat at ~0.37–0.42 |
| **Brawn** sponsored-slot share rises in Bengaluru from about 2026-11-11 | Top sponsored brand's share is ~0.21–0.27 before, 0.28–0.36 after (Brawn) |
| Peakfuel **P001** out of stock in **S04 and S05**, 4 consecutive days ending 2026-11-14 | All its listings are OOS on each day |
| Random OOS noise | Across 528 (product, store) pairs, the longest OOS streak was: 0 → 254, 1 → 243, 2 → 28, 3 → 1, 4 → 2. **A threshold of ≥ 3 consecutive days ending on the latest day flags only P001 in S04/S05.** A 2-day streak is common noise, so show it at most as "watch" |

The effect is stronger per keyword than at city level, since the push hits only some keywords. Drill-down by keyword × city is needed.
