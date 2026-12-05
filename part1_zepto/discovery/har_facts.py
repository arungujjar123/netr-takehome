"""Per-HAR summary of get_page store and search pages (pagination, sponsored, OOS, store fingerprints)."""
import json, sys, base64, hashlib
from urllib.parse import urlsplit
fp = lambda v: hashlib.sha256(str(v).encode()).hexdigest()[:8]
def body(e):
    c = e["response"]["content"]; t = c.get("text", "")
    if c.get("encoding") == "base64": t = base64.b64decode(t).decode()
    return json.loads(t) if t else None
for path in sys.argv[1:]:
    E = json.load(open(path, encoding="utf-8"))["log"]["entries"]
    print("=====", path.split("/")[-1])
    for i, e in enumerate(E):
        r = e["request"]; u = urlsplit(r["url"])
        if u.netloc != "bff-gateway.zepto.com": continue
        if u.path.endswith("get_page"):
            b = body(e); s = (b or {}).get("storeServiceableResponse") or {}
            print(f"  #{i} get_page storeId={fp(s.get('storeId'))} serviceable={s.get('serviceable')} v2n={len(b.get('storeServiceableResponseV2') or [])}")
        if u.path.endswith("/v3/search"):
            req = json.loads(r["postData"]["text"]); b = body(e)
            if not b or b.get("totalProductCount") is None: 
                print(f"  #{i} search q={req.get('query')!r} p={req.get('pageNumber')} mode={req.get('mode')} -> autosuggest-type (no totalProductCount)"); continue
            items, wids, spons, aq, oos, stores = 0, {}, 0, 0, 0, set()
            for w in b.get("layout") or []:
                its = (((w.get("data") or {}).get("resolver") or {}).get("data") or {}).get("items") or []
                wids[w.get("widgetName")] = len(its)
                for it in its:
                    pr = it.get("productResponse") or {}
                    if not pr: continue
                    items += 1; stores.add(fp(pr.get("storeId")))
                    tags = [t.get("type") for t in ((pr.get("meta") or {}).get("tags") or [])]
                    spons += "SPONSORED" in tags; oos += bool(pr.get("outOfStock"))
                    aq += pr.get("availableQuantity") is not None
            hdr_store = fp(next((h["value"] for h in r["headers"] if h["name"].lower()=="store_id"), None))
            print(f"  #{i} search q={req.get('query')!r} p={req.get('pageNumber')} cur={b.get('currentPage')} end={b.get('hasReachedEnd')} "
                  f"pageCnt={b.get('pageProductCount')} total={b.get('totalProductCount')} items={items} spons={spons} oos={oos} aq={aq} "
                  f"itemStores={sorted(stores)} hdrStore={hdr_store} widgets={len(wids)}")
