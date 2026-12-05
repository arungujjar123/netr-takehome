# Zepto endpoints (A-01 discovery)

Source: three HAR captures made by hand in Chrome on 2026-12-04 (one per locality; Zepto web,
`app_version` 18.3.2). They are kept outside any repository
(`C:\zepto-captures\from-netr-part1\*.har`, read-only) and were **never** committed. Everything below is redacted: no cookie, token, signature, device, session or
user value appears here. Store IDs are shown only as 8-character sha256 fingerprints. The
scripts that produced these facts are in `part1_zepto/discovery/`. They only read a HAR path
given as an argument, and print structure, header names, counts and fingerprints.

## 1. Hosts

| Host | Role |
|---|---|
| `bff-gateway.zepto.com` | **All app API calls** (Kong gateway behind CloudFront + AWS WAF) |
| `www.zepto.com` | Next.js web shell; `~partytown/proxytown` is third-party analytics proxying (ignored) |
| `faro.zeptonow.net`, `events.zepto.co.in` | Telemetry (ignored) |
| `zepto-map-tiles.zepto.co.in` | Map tiles for the address picker (ignored) |

## 2. Location → store selection

The web app's sequence when you change the delivery address:

1. `GET /api/v1/maps/place/autocomplete/?place_name=<text>&user_latitude=&user_longitude=`
   → candidate places with a `place_id`.
2. `GET /api/v1/maps/place/details/?place_id=<id>` → coordinates of the chosen place.
3. `GET /api/v1/user/customer/address/location?latitude=<lat>&longitude=<lng>` → reverse-geocoded
   address only (`label`, `formattedAddress`, `shortAddress`, `meta.sources[]`). **No store here.**
4. `GET /lms/api/v2/get_page?latitude=<lat>&longitude=<lng>&page_type=HOME&version=v2&show_new_eta_banner=true&page_size=3&enforce_platform_type=DESKTOP`
   → **this is where the store comes from**:
   ```json
   { "storeServiceableResponse": { "serviceable": true, "storeId": "<uuid>",
                                   "secondaryStoreIds": ["<uuid>"], "isNightlyStore": false },
     "storeServiceableResponseV2": [ {"serviceable": true, "...": "..."}, {"...": "..."} ],
     "pageLayout": { "...home page widgets..." } }
   ```
   The browser then sends the store on **every** later request as headers: `store_id`, `storeid`,
   `store_ids` (comma-joined primary + secondary), `store_etas`, `store_serviceability`.

There is no "set location" POST. Location is client state that gets turned into store headers.

**Evidence that the store changes per locality** (primary `storeServiceableResponse.storeId`,
fingerprinted, which equals the `store_id` header on every search in that capture):

| Capture | Primary store fp | Search requests carrying it |
|---|---|---|
| Koramangala 5th Block 560095 | `ab83bd88` | 22/22 |
| Whitefield ITPL Main Rd 560066 | `42a02a23` | all after the address switch (the HAR starts on the previous Koramangala store, `ab83bd88`, then switches) |
| Yelahanka New Town 560064 | `4591dedb` | 30/30 |

Results also differ: for `protein bar`, `totalProductCount` was 312 / 333 / 326.

## 3. Search

`POST /user-search-service/api/v3/search`, `content-type: application/json`

Request body (exactly these 5 keys were seen):
```json
{ "query": "protein bar", "pageNumber": 0, "intentId": "<uuid>", "mode": "AUTOSUGGEST",
  "userSessionId": "<uuid>" }
```
Prefix requests while typing (`"pr"`, `"prot"`, …) hit the same endpoint and return
`totalProductCount: 0` and `hasReachedEnd: true` with 2 suggestion widgets. They are not result pages.

Response (top level, abridged):
```json
{ "layout": [ { "widgetId": "PRODUCT_GRID", "widgetName": "SEARCHED_PRODUCTS_30",
                "data": { "resolver": { "type": "product_grid",
                                        "data": { "items": [ { "productResponse": { "...": "..." } } ] } },
                          "endOfList": false } } ],
  "algoliaQueryID": "protein bar", "pageProductCount": 30, "totalProductCount": 312,
  "currentPage": 0, "hasReachedEnd": false, "userSessionId": "<uuid>",
  "meta": { "total_organic_products": 200, "oos_organic_products": 29, "total_related_products": 61,
            "qcl_meta": { "final_search_term": "protein bar", "...": "..." } },
  "filters": { "...": "..." }, "footer": { "...": "..." } }
```

### Pagination
- `pageNumber` is **0-based** and incremented by 1 per scroll (seen 0…9).
- Ends when `hasReachedEnd == true` (e.g. Koramangala `protein bar`: pages 0–7; Whitefield and
  Yelahanka: 0–9). `pageProductCount` is usually 30 (14–30 on the last page).
- Some pages carry an extra widget of 15 out-of-stock items in addition to `pageProductCount`
  (e.g. 26 counted + 15 OOS = 41 items).
- **Server-side session context:** in the Yelahanka capture, requests whose body said
  `"query":"panner"` on pages 1–9 came back with `algoliaQueryID: "Protein bar"` and protein-bar
  products. Pages ≥ 1 follow the session's previous search, not the body's query. A collector
  must use one `userSessionId` + `intentId` per (locality, keyword), fetch page 0 first, and
  reject any page whose `algoliaQueryID` / `meta.qcl_meta.final_search_term` doesn't match.
- Auto-correction: `panner` → `final_search_term: "paneer"`. Record the final term.

## 4. Field map (inside `layout[*].data.resolver.data.items[*].productResponse`)

| CSV need | Field | Notes |
|---|---|---|
| position | order of items across `layout[]` widgets, then page order | Flatten `layout` in order and only count items that have a `productResponse`. Ads keep `meta.ads_deboosting_*_position` / `ads_flywheel_*_position` (debug, not display order) |
| product | `product.name` (+ `productVariant.formattedPacksize`) | |
| brand | `product.brand` | Present on every item seen |
| sponsored | `meta.tags[].type == "SPONSORED"` | Also a P3 tag image "Ad icon.png"; `productVariant.meta.is_fly_wheel_ad` |
| price | `discountedSellingPrice` (= `sellingPrice` in all samples) | **Paise**: 7600 → ₹76.00 |
| MRP | `mrp` (also `productVariant.mrp`) | Paise |
| in stock | `outOfStock` (bool) | |
| units available | `availableQuantity` | **Exposed** on every item seen (also `allocatedQuantity`, `stockoutThresholdQuantity`). Whether it is true store inventory or a capped value is not proven |
| store_id | `storeId` on the item | Items can come from **secondary stores** (seen 1–4 distinct store fps per page). The primary store is from `get_page` |
| extra | `discountPercent`, `productVariant.{id,packsize,unitOfMeasure,weightInGms}`, `product.{id,brandId,productType}` | |

## 5. Auth, session and required headers (names only)

Cookies sent to the gateway: `accessToken`, `refreshToken`, `isAuth`, `user_id`, **`aws-waf-token`**,
plus analytics (`_ga*`, `_fbp`, `_gcl_au`). The capture was made while logged in.

Headers on every gateway call (values constant across all 3 captures unless noted):
`platform: WEB`, `app_version`/`appversion`, `app_sub_platform`, `tenant: ZEPTO`, `marketplace_type`,
`source`, `compatible_components` (feature-flag list), `device_id`/`deviceid`, `session_id`/`sessionid`,
`auth_from_cookie`, `auth_revamp_flow`, `x-csrf-secret`, `x-xsrf-token` (2–3 values per capture),
the store headers above, `x-widget-id`, and on search `x-without-bearer: true`.

**Per-request values (unique on every one of 125 gateway calls):** `request_id`/`requestid` (uuid4),
**`request-signature`** (64 hex) and **`x-timezone`** (64 hex; despite the name it is not a timezone).
Both look like a client-computed request signature (R-01).

## 6. Live access: WAF on cookieless calls, then collection with the operator's session

**Cookieless client: blocked.** `part1_zepto/discovery/waf_probe.py` sends plain `urllib` requests
(browser-like headers, fresh random device id, **no** cookies, tokens or signature). Both probes
(`autocomplete`, `get_page`; 2 requests on 2026-12-05) got:

```
HTTP 202, body 0 bytes, content-type text/html
x-amzn-waf-action: challenge
Server: CloudFront ; X-Cache: Error from cloudfront
```

That is an AWS WAF Bot Control **JS challenge**, issued before auth, signing or location are evaluated.

**Live collection: done with the operator's own logged-in session (D-43).** The operator copied their
own Chrome session (the `cookie` header incl. `aws-waf-token`, plus `device_id`, `session_id`, CSRF headers
and user-agent) into the gitignored `part1_zepto/.env`. With it, `client.py` / `collect.py` called the
endpoints above directly:
- smoke test: 2 requests, both HTTP 200;
- full run 2026-12-05 13:55–14:08 IST: 312 requests, all HTTP 200, 30/30 cells.

We did **not** solve the WAF challenge in code, and did **not** compute, reverse-engineer or replay
`request-signature` / `x-timezone`. They were never sent, and Zepto accepted all 314 session calls without them.
Request table, resolved stores, coverage and checks: [RUN_LOG.md](RUN_LOG.md).

**Status: endpoints identified; live collection complete (session bootstrapped from the operator's browser).**
