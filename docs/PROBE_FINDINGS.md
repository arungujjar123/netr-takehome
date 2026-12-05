# QuickShelf behaviour probe

Every scenario fact carries a source tag:
- `(source: probe data)`: observed in the throwaway probe crawl over HTTP on 2026-12-04 (8 threads, at most 8 attempts per page, every store × keyword × day, following `has_next`).
- `(source: serp() ground truth)`: computed in-process from `quickshelf_mock.serp()`, which the hard rules allow as ground truth for tests.
- `(source: mock code path)`: read from the readable code in `quickshelf_mock.py`. This tells us what *kinds* of behaviour exist, not their parameters.

Nothing here may come from the hidden config. D-24 records the disclosed deviation and what this audit removed.

**All IDs, dates and counts below describe the supplied config only.** They are expectations for humans checking evidence (handoffs, checklist, review). Test code derives its expectations at run time and never copies them from this file (INTERFACES §9, D-25).

## 1. Server behaviour

| Observation | Result | Source |
|---|---|---|
| Volume | 8,225 requests → 5,597 valid pages | probe data |
| Rate limit | Global token bucket of 12 rps, burst 12; 429 with `Retry-After` 1–3 s. Applies to **every path except `/health`**, including `/v1/stores`, `/v1/keywords` and 404s. 1,816 × 429 with no client limiter → **limiter at about 10 req/s** | mock code path + probe data |
| Random 500 | 3% per request in code; 183 (~2%) observed. A retry fixes them | mock code path + probe data |
| **200 without `total` (soft-empty)** | 4% per request in code; 234 (~3%) observed. Body has `results: []`, `has_next: false`, no `total`. Can hit any page, including page 1 of a legitimately empty search; only the presence of `total` separates the two. A retry fixes them. **Never store as an empty search** | mock code path + probe data |
| **Persistent 502** | Code: deterministic for one day × a set of stores, pages > 1 only, so retries can never help. Observed: **2026-11-09**, stores **S01, S02, S04, S05, S06**, pages 2–3; 8 retries never helped. Page 1 is fine, so those searches are first-screen-only | mock code path + probe data |
| **store_id mismatch** ("moved" path) | The code path exists: the response echoes a different `store_id` for some day and stores. **0 observed** in 8,225 requests. Whether it is enabled in this config can't be known from readable code. Keep the check, since the evaluator may run another config | mock code path + probe data |
| Legit empty (`total: 0`) | Code: a (keyword, city) pair can be empty. Observed: matcha powder in every Pune store (S08–S12), 14 days | mock code path + probe data |
| Slow store | Code: one store sleeps 8 s on 30% of requests, **after** taking a rate-limit token; ThreadingHTTPServer keeps serving others meanwhile. Observed: only S10 (151 slow requests). A 12 s timeout works | mock code path + probe data |
| Store alias | Code: `serp()` maps some store IDs onto another store. Observed: S07 identical to S03 on 42/42 sampled page-1s, same lat/lng | mock code path + probe data |
| Sponsored slots | Positions 1 and 5 in code. Not documented: **don't hardcode**; the `sponsored` flag is the truth | mock code path |
| Bad parameters | 400 for an unknown store/keyword, a day outside the range, or a page outside 1..3. This makes a days preflight possible (D-28) | mock code path |
| Determinism | `serp()` is seeded, so content is identical across runs and restarts. Failures use an unseeded RNG, so they differ every run | mock code path |

## 2. Ground-truth totals for the supplied config

| Fact | Value | Source |
|---|---|---|
| Queries (store × keyword × day) | 12 × 12 × 14 = **2,016** | serp() ground truth |
| Distribution of `total` | 0 → 70 queries, 6 → 98, 20 → 1,176, 24 → 672 | serp() ground truth |
| Pages a perfect crawl fetches | **5,712** | serp() ground truth |
| Pages permanently 502 | **110** = 5 stores × 11 keywords × pages 2–3 (matcha powder has `total` 6 in Bengaluru, so it has no page 2) → **5,602** accepted. A crawler following §4.3 *plans* 5,657 pages: 5,602 done + 55 gave_up (page 2); the 55 page-3s behind them are never planned (corrected 2026-12-05 after B-03 reported it; the earlier "110 gave_up" double-counted those). The probe got 5,597: it lost 5 pages to its 8-attempt cap, so treat the probe as approximate | probe data (which day/stores) + serp() ground truth (page counts) |
| Legit empty queries | 70 = matcha powder × 5 Pune stores × 14 days | serp() ground truth |
| S03 ≡ S07 | identical on 168/168 queries | serp() ground truth |
| **Alias false positive** | every pair of Pune stores is "identical" on its 14 empty matcha queries; on non-empty queries 0/154. **Alias detection must ignore empty results** (INTERFACES §4.5) | serp() ground truth |

## 3. Business signals (expected findings, for tests/evals and the reviewer only)
Code must detect these generically and must **never hardcode** them.

| Signal | Evidence | Source |
|---|---|---|
| Peakfuel organic first-screen share drops in **Bengaluru from about 2026-11-11** | City mean (unweighted): ~0.35–0.38 on Nov 1–10 → 0.30–0.34 on Nov 11–14. Pune is flat at ~0.37–0.42 | probe data |
| **Brawn** sponsored-slot share rises in Bengaluru from about 2026-11-11 | Top sponsored brand's share ~0.21–0.27 before, 0.28–0.36 after | probe data |
| Peakfuel **P001** out of stock in **S04 and S05**, 4 consecutive days ending 2026-11-14 | All its listings are OOS on each of those days | probe data |
| Random OOS noise | Longest OOS streak across 528 (product, store) pairs: 0 → 254, 1 → 243, 2 → 28, 3 → 1, 4 → 2. **≥ 3 consecutive days ending on the latest day flags only P001 in S04/S05 among Peakfuel products.** [Corrected 2026-12-05 after review P2-2: across all brands it also flags P047 (Brawn) at S05 and P180 (FitFolk) at S08, both 3-day streaks consistent with random noise. Handling: D-49.] 2-day streaks are common noise, so show them at most as "watch" | probe data |
| The effect is stronger per keyword than at city level | Drill-down by keyword × city is needed | probe data |

## 4. Removed in the 2026-12-04 audit (D-24)
- "The moved path is inactive/disabled in this config" (twice here, once in ARCHITECTURE). This did **not** come from the decoded config: the planning session wrote it from the probe (0 mismatches observed) before any decode. It was an overclaim, since 0 observed doesn't prove the path is off. Reworded to "0 observed".
- The per-keyword signal-strength row (§3). It was computed after the decode, so it isn't kept even with a warning. C-05 measures per-keyword effects from the real crawl.
- The disclosure line pointing at D-16 is superseded by D-24.
