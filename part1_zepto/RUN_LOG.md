# Part 1 run log: live collection 2026-12-05

Evidence behind [METHODOLOGY.md](METHODOLOGY.md). Numbers come from `raw/_requests.jsonl`,
`raw/_run_2026-12-05T135546p0530.json` (both local, gitignored) and the commands shown.

## 1. Session, bot checks, signing

- **WAF.** Calls without a browser session (no cookies) got `HTTP 202`, empty body, `x-amzn-waf-action: challenge`
  (AWS WAF Bot Control JS challenge) on every gateway endpoint tried. We did not solve it in code.
- **Session bootstrap (D-43).** The operator copied their own logged-in Chrome session into the gitignored
  `part1_zepto/.env`: the `cookie` header (incl. `aws-waf-token`, `accessToken`, `refreshToken`), `device_id`,
  `session_id`, `x-xsrf-token`, `x-csrf-secret` and `user-agent`. Values are never printed or logged. Token lifetime was not measured.
- **Signing.** The web app sends a per-request `request-signature` and `x-timezone` (64-hex, unique per call).
  We did not reverse-engineer or replay them. All 314 session calls were accepted without them.
- **Paging state.** The server keys pagination on `intentId`: in a HAR, reusing one intent returned another
  keyword's pages. So each search gets a fresh `intentId`, and the returned term is checked on every page (0 mismatches).
- **Rate / retries.** Sequential, 2–3 s jittered gap, ≤2 retries on 429/5xx/network errors, immediate stop
  on 202/401/403, resumable per cell. No throttling was seen.

## 2. Requests our code sent to Zepto (all of them)

| When (IST) | What | Requests | Result |
|---|---|---|---|
| 2026-12-05, discovery | Unauthenticated probes (no cookies): `autocomplete`, `get_page` | 2 | HTTP 202 WAF challenge (blocked) |
| 13:46:54–13:46:57 | Smoke test, Koramangala: `get_page` + search p0 ("protein bar") | 2 | 200, 200 |
| 13:55:46–14:08:43 | Full run `python collect.py` | 312 = 3 × (autocomplete + details + get_page) + 303 search pages | 312 × HTTP 200, 0 retries, 0 WAF actions, 0 errors |

## 3. Places resolved from the brief's address text

Zepto geocoder, first prediction containing the pincode; store from `get_page`.

| Brief address | Resolved place (public place name) | Pincode | lat, lng (3 dp) | Primary store_id |
|---|---|---|---|---|
| Koramangala 5th Block, 560095 | Koramangala, 1st A Main Road, KHB Colony, 5th Block, Koramangala, Bengaluru | 560095 | 12.935, 77.616 | `796c71f3-568e-4d6d-8767-87285ad4f23a` |
| Whitefield (ITPL Main Road), 560066 | ITPL Main Road, Whitefield, Bengaluru | 560066 | 12.987, 77.744 | `1a2ba310-07de-4a70-946c-b54f2a487646` |
| Yelahanka New Town, 560064 | Yelahanka new town, 3rd B Cross Road, Someshwara Nagar, Chikka Bommasandra, Yelahanka, Bengaluru | 560064 | 13.092, 77.581 | `99949ff5-2335-4704-bbdf-b8f86a90c811` |

Each locality also had one secondary store id. The three primary stores are distinct, and each equals (sha256 fingerprint)
the store the operator's browser got for that locality in the 2026-12-04 HARs (`ab83bd88`, `42a02a23`, `4591dedb`).
The CSV's `store_id` is the item's serving store: 11 distinct ids appear (primary, secondary and other dark stores).

## 4. Coverage: 30/30 cells

Each cell reads: pages / requests / CSV rows (Amul rows) / how it ended. `end` = `hasReachedEnd: true`; **cap 15** = stopped at our
`MAX_PAGES = 15` with `hasReachedEnd: false` (the list is truncated; not re-crawled, by decision).

| keyword | Koramangala | Whitefield | Yelahanka |
|---|---|---|---|
| protein bar | 10 / 10 / 290 (0) / end | 11 / 11 / 344 (0) / end | 12 / 12 / 345 (0) / end |
| peanut butter | 7 / 7 / 218 (9) / end | 8 / 8 / 235 (9) / end | 8 / 8 / 236 (11) / end |
| greek yogurt | 6 / 6 / 167 (22) / end | 6 / 6 / 161 (22) / end | 6 / 6 / 154 (30) / end |
| cold coffee | 13 / 13 / 371 (10) / end | 12 / 12 / 361 (15) / end | 13 / 13 / 381 (12) / end |
| energy drink | 10 / 10 / 307 (0) / end | 11 / 11 / 320 (0) / end | 10 / 10 / 306 (0) / end |
| dark chocolate | 12 / 12 / 372 (18) / end | 13 / 13 / 377 (18) / end | 13 / 13 / 383 (19) / end |
| muesli | 7 / 7 / 208 (0) / end | 9 / 9 / 247 (0) / end | 9 / 9 / 257 (0) / end |
| ice cream | 15 / 15 / 448 (53) / end | 15 / 15 / 463 (48) / **cap 15** | 15 / 15 / 459 (44) / **cap 15** |
| chips | 12 / 12 / 368 (0) / end | 15 / 15 / 440 (0) / end | 15 / 15 / 446 (0) / end |
| paneer | 3 / 3 / 91 (6) / end | 4 / 4 / 96 (7) / end | 3 / 3 / 84 (6) / end |

Totals: 303 search pages, **8,935 CSV rows**, **359 Amul rows**, 1,849 sponsored rows, 404 out-of-stock rows.
Each cell's row count equals the item count the collector logged during the crawl.

## 5. Repeated products: every listed slot is a row

Decision 2026-12-05: one row per listed slot. **Repeat slot (single definition, used by `parse.py` and `verify.py`):
a row whose `(product, store_id)` already appeared earlier in the same locality × keyword list**, where `product`
is the CSV's product text (name + pack size). Anyone can recount it from the CSV alone.
Count: **1,006 repeat slots** (1–64 per cell), all kept. **865** of them follow a **sponsored** first appearance: typically
the ad slot near the top, then the same product's organic slot further down (e.g. Koramangala "protein bar": Stroom Choco Orange
Dream 63 g × 2 at position 19 as an ad and at 278 organically). `sponsored` tells the two apart.

Earlier drafts said 1,002 / 864. That counted by Zepto's internal `variant_id`. The 4 extra slots under the CSV
definition are distinct variants with an identical name, pack and store: "Red Bull Assorted Pack (4 combo)" in the
energy-drink lists of all 3 localities, and one Beyond Snack banana-chips pack in Yelahanka "chips". An earlier parse that kept only
first appearances produced 7,933 rows; it was replaced before delivery.

## 6. verify.py (real output)

With the local raw archive:
```
> python verify.py --seed 20261205
file: ...\output\zepto_search_results.csv  rows: 8935
[ok] header == D-29
[ok] groups present: 30/30
[ok] positions contiguous 1..n in every group
[ok] duplicate (locality, keyword, position): 0
[info] repeat slots (row whose product+store_id already appeared earlier in the same list): 1006
[info] blank cells per column: none
[ok] sponsored / in stock are yes|no
[ok] crawled_at ISO-8601 with offset
[info] sponsored rows: 1849, out of stock: 404, Amul rows: 359
[ok] amul_only.csv == Amul subset (359 rows)
[ok] 10/10 random rows match raw
RESULT: PASS          (exit 0)
```

On a fresh clone (`raw/` is gitignored), the same command prints the same lines up to `amul_only.csv`, then:
```
[skip] raw files not present (gitignored); checked against raw_samples/ instead
[ok] 91/91 rows covered by raw_samples/ (4 pages) match their sample
RESULT: PASS          (exit 0)
```
Before this fix, `verify.py` crashed on a fresh clone with `FileNotFoundError` on `raw/…/7.json` (exit 1), as the re-review found.

The parser was also run on the browser HAR responses: `output/har_parser_demo.csv`, 1,048 rows. Its first line labels it
as *not* collected by our code. `verify.py` passes on it too (10/10 rows re-derived from the HAR entries).

## 7. Spot-check vs the operator's screenshots (read-only, outside the repo)

Koramangala "protein bar" is the like-for-like comparison (screenshot 2026-12-04 ≈ 23:36, about 14 h before the run):

| Screenshot | Our CSV | |
|---|---|---|
| SuperYou 10g Protein Wafer Bar, 1st, ₹42 / MRP ₹65, no ad | position 1, ₹42, not sponsored (MRP ₹65 in raw) | match |
| Stroom Choco Orange Dream 63 g × 2, ₹174 / ₹270, Ad | position 19, ₹174, sponsored (+ organic slot at 278) | price + ad match; rank moved |
| Yoga Bar Protein Wafer 10g, ₹39 / ₹60 | position 4, ₹39 | price match |
| Yoga Bar Chocolate Chunk 35 g, ₹42 / ₹55 | position 5, ₹33 (MRP ₹55 in raw) | MRP match; price changed |
| Chocolate Orange Protein Bar 300 g, ₹573 / ₹660, Ad | position 21, ₹531, sponsored (+ organic at 141) | MRP + ad match; price changed |
| Stroom Cookie Crunch Delight 45 g × 2, ₹120 / ₹160, Ad | not found by name match | not found |

The Whitefield and Yelahanka screenshots were pinned at Kadugodi / Yelahanka Satellite Town, not the brief's addresses,
so differences there are expected and they were not used as a check.

## 8. Redaction check (samples + every committable file)

```
> python make_samples.py raw/koramangala/protein_bar/0.json raw/yelahanka/ice_cream/0.json \
      raw/whitefield/paneer/3.json raw/koramangala/greek_yogurt/0.json --private-terms <local file outside repo>
[ok] raw_samples/koramangala__protein_bar__p0.json: .env values found=0 (of 15 checked), emails=0, mobile-like numbers=0, unredacted sensitive keys=[]
[ok] raw_samples/yelahanka__ice_cream__p0.json: .env values found=0 (of 15 checked), emails=0, mobile-like numbers=0, unredacted sensitive keys=[]
[ok] raw_samples/whitefield__paneer__p3.json: .env values found=0 (of 15 checked), emails=0, mobile-like numbers=0, unredacted sensitive keys=[]
[ok] raw_samples/koramangala__greek_yogurt__p0.json: .env values found=0 (of 15 checked), emails=0, mobile-like numbers=0, unredacted sensitive keys=[]
[ok] .env values: 15 values x 28 committable files under part1_zepto/ -> 0 hits
[ok] private terms: 10 terms x 28 committable files under part1_zepto/ -> 0 hits
```

The first attempt **failed**, and the failure was real: Zepto embeds the account's `user_id` inside every item's `uclId`
tracking string, which the key-name redaction missed. Fix: redact `uclId`, and scrub any `.env`/cookie value from any string.
The "mobile-like numbers" were digit runs inside product UUIDs and a hash; the pattern now ignores digits inside UUIDs. The
private-terms file (the operator's saved addresses, name, phone, e-mail) lives outside the repo and is never printed.
Local raw files under `raw/` still contain the `uclId` values. They are gitignored and never committed.
