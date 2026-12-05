# Part 1 run log: live collection 2026-12-05

All numbers below come from `raw/_requests.jsonl`, `raw/_run_2026-12-05T135546p0530.json`
and the commands shown (both raw files are local and gitignored).

## Requests our code sent to Zepto (all of them)

| When (IST) | What | Requests | Result |
|---|---|---|---|
| 2026-12-05, discovery | Unauthenticated probes (no cookies): `autocomplete`, `get_page` | 2 | HTTP 202, `x-amzn-waf-action: challenge` (blocked) |
| 13:46:54–13:46:57 | Smoke test, Koramangala: `get_page` + search p0 ("protein bar") | 2 | 200, 200 |
| 13:55:46–14:08:43 | Full run `python collect.py` | 312 = 3 × (autocomplete + details + get_page) + 303 search pages | 312 × HTTP 200, 0 retries, 0 WAF actions, 0 network errors |

`request-signature` / `x-timezone` were never sent. All 314 session requests were accepted.

## Places resolved from the brief's address text (Zepto geocoder, first prediction containing the pincode)

| Brief address | Resolved place (public place name) | Pincode | lat, lng (3 dp) | Primary store_id (from `get_page`) | Store ids sent |
|---|---|---|---|---|---|
| Koramangala 5th Block, 560095 | Koramangala, 1st A Main Road, KHB Colony, 5th Block, Koramangala, Bengaluru | 560095 | 12.935, 77.616 | `796c71f3-568e-4d6d-8767-87285ad4f23a` | 2 |
| Whitefield (ITPL Main Road), 560066 | ITPL Main Road, Whitefield, Bengaluru | 560066 | 12.987, 77.744 | `1a2ba310-07de-4a70-946c-b54f2a487646` | 2 |
| Yelahanka New Town, 560064 | Yelahanka new town, 3rd B Cross Road, Someshwara Nagar, Chikka Bommasandra, Yelahanka, Bengaluru | 560064 | 13.092, 77.581 | `99949ff5-2335-4704-bbdf-b8f86a90c811` | 2 |

The three primary stores are distinct, and each equals (by sha256 fingerprint) the store the operator's browser got for that
locality in the 2026-12-04 HAR (`ab83bd88`, `42a02a23`, `4591dedb`). That holds for Whitefield and Yelahanka too, even though the browser
was pinned at Kadugodi / Yelahanka Satellite Town, which the same stores serve.

## Coverage: 30/30 cells (pages / requests / CSV rows (Amul rows) / how it ended)

`end` = platform returned `hasReachedEnd: true`; `cap 15` = stopped at our `MAX_PAGES = 15`.

| keyword | Koramangala | Whitefield | Yelahanka |
|---|---|---|---|
| protein bar | 10 / 10 / 235 (0) / end | 11 / 11 / 280 (0) / end | 12 / 12 / 281 (0) / end |
| peanut butter | 7 / 7 / 185 (9) / end | 8 / 8 / 198 (9) / end | 8 / 8 / 197 (11) / end |
| greek yogurt | 6 / 6 / 153 (22) / end | 6 / 6 / 155 (22) / end | 6 / 6 / 153 (30) / end |
| cold coffee | 13 / 13 / 335 (10) / end | 12 / 12 / 326 (15) / end | 13 / 13 / 345 (12) / end |
| energy drink | 10 / 10 / 273 (0) / end | 11 / 11 / 293 (0) / end | 10 / 10 / 278 (0) / end |
| dark chocolate | 12 / 12 / 342 (18) / end | 13 / 13 / 346 (18) / end | 13 / 13 / 348 (19) / end |
| muesli | 7 / 7 / 170 (0) / end | 9 / 9 / 202 (0) / end | 9 / 9 / 211 (0) / end |
| ice cream | 15 / 15 / 403 (53) / end | 15 / 15 / 418 (48) / **cap 15** | 15 / 15 / 408 (44) / **cap 15** |
| chips | 12 / 12 / 335 (0) / end | 15 / 15 / 406 (0) / end | 15 / 15 / 412 (0) / end |
| paneer | 3 / 3 / 82 (6) / end | 4 / 4 / 88 (7) / end | 3 / 3 / 75 (6) / end |

Totals: 303 search pages, 7,933 CSV rows, 359 Amul rows, 1,711 sponsored rows, 404 out-of-stock rows,
11 distinct item `store_id`s. Search-term check: 0 mismatches.

## Repeats (position policy)

A product variant can appear more than once in one result list. The CSV keeps its **first** position
and drops later ones: 1,002 dropped in total (1–64 per cell). Of these, 864 (86%) were first shown in a
**sponsored** slot and then again organically. So for those products the CSV records the ad position, not the
organic one. This is a choice, not a platform fact; keeping every displayed slot is a one-line change in
`parse.rows_for_cell` (the raw pages hold both).

## verify.py (real output, abridged)

```
> python verify.py --seed 20261205
file: ...\output\zepto_search_results.csv  rows: 7933
[ok] header == D-29
[ok] groups present: 30/30
[ok] positions contiguous 1..n in every group
[ok] duplicate (locality, keyword, position): 0
[info] same (product, store_id) twice in a group: 4      (different variant ids, same name/pack)
[info] blank cells per column: none
[ok] sponsored / in stock are yes|no
[ok] crawled_at ISO-8601 with offset
[info] sponsored rows: 1711, out of stock: 404, Amul rows: 359
[ok] amul_only.csv == Amul subset (359 rows)
[ok] 10/10 random rows match raw
RESULT: PASS
```

## Spot-check vs the operator's screenshots (read-only, outside the repo)

Koramangala "protein bar" (the screenshot was taken 2026-12-04 ≈ 23:36, about 14 h before the run) is the like-for-like comparison:

| Screenshot | Our CSV | |
|---|---|---|
| SuperYou 10g Protein Wafer Bar, 1st, ₹42 / MRP ₹65, no ad | position 1, ₹42 / ₹65, not sponsored | match |
| Stroom Choco Orange Dream 63 g × 2, ₹174 / ₹270, Ad | position 16, ₹174 / ₹270, sponsored | price + ad match; rank moved |
| Yoga Bar Protein Wafer 10g, ₹39 / ₹60 | position 4, ₹39 / ₹60 | price match |
| Yoga Bar Chocolate Chunk 35 g, ₹42 / ₹55 | position 5, ₹33 / ₹55 | MRP match; price changed |
| Chocolate Orange Protein Bar 300 g, ₹573 / ₹660, Ad | position 18, ₹531 / ₹660, sponsored | MRP + ad match; price changed |
| Stroom Cookie Crunch Delight 45 g × 2, ₹120 / ₹160, Ad | not found by name match (only the 1 pc, ₹64 / ₹80) | not found |

Whitefield and Yelahanka screenshots were pinned at Kadugodi / Yelahanka Satellite Town, not at the brief's
addresses, so differences there are expected and they were not used as a check.

## Redaction check (samples and every committable file)

```
> python make_samples.py raw/koramangala/protein_bar/0.json raw/yelahanka/ice_cream/0.json \
      raw/whitefield/paneer/3.json raw/koramangala/greek_yogurt/0.json --private-terms <local file outside repo>
[ok] raw_samples/koramangala__protein_bar__p0.json: .env values found=0 (of 15 checked), emails=0, mobile-like numbers=0, unredacted sensitive keys=[]
[ok] raw_samples/yelahanka__ice_cream__p0.json: ... 0 ... 0 ... 0 ... []
[ok] raw_samples/whitefield__paneer__p3.json: ... 0 ... 0 ... 0 ... []
[ok] raw_samples/koramangala__greek_yogurt__p0.json: ... 0 ... 0 ... 0 ... []
[ok] .env values: 15 values x 26 committable files under part1_zepto/ -> 0 hits
[ok] private terms: 10 terms x 26 committable files under part1_zepto/ -> 0 hits
```

The first attempt **failed**, and the failure was real: Zepto embeds the account's `user_id` inside every item's `uclId`
tracking string, which the key-name redaction missed. Fix: redact `uclId`, and scrub any `.env`/cookie value from any string.
The "mobile-like numbers" were digit runs inside product UUIDs and a hash; the pattern now ignores digits inside UUIDs.
The private-terms file (the operator's saved addresses, name, phone, e-mail) lives outside the repo and is never printed.
