"""Detail one or more HAR entries with secrets masked.
Usage: har_detail.py HAR IDX [IDX...]
Header values are printed only for an allowlist of non-secret names; others show
length + shape. Body strings that look like ids/tokens are masked."""
import json, re, sys
from urllib.parse import urlsplit, parse_qsl

SAFE_HEADERS = {"content-type", "accept", "origin", "referer", "platform", "app_version",
                "appversion", "x-requested-with", "accept-language", "sec-fetch-mode",
                "sec-fetch-site", "sec-fetch-dest", "compatible_components", "tenant",
                "x-without-bearer", "request-signature-version", "marketplace_type",
                "x-timezone", "content-length", "user-agent", "sec-ch-ua-platform",
                "sec-ch-ua-mobile", "sec-ch-ua", "priority", "accept-encoding", "x-csrf-secret-present"}
UUIDISH = re.compile(r"^[0-9a-fA-F-]{16,}$")
TOKENISH = re.compile(r"^[A-Za-z0-9_\-\.=+/]{24,}$")

def shape(v):
    kind = "uuid" if UUIDISH.match(v) else ("token" if TOKENISH.match(v) else "str")
    return f"<{kind} len={len(v)}>"

def mask(o):
    if isinstance(o, dict):
        return {k: mask(v) for k, v in o.items()}
    if isinstance(o, list):
        return [mask(v) for v in o]
    if isinstance(o, str) and (UUIDISH.match(o) or TOKENISH.match(o)):
        return shape(o)
    return o

har = json.load(open(sys.argv[1], encoding="utf-8"))
E = har["log"]["entries"]
for idx in map(int, sys.argv[2:]):
    e = E[idx]; r = e["request"]; u = urlsplit(r["url"])
    print(f"===== #{idx} {r['method']} {u.netloc}{u.path}  status={e['response']['status']}  t={e['startedDateTime']}")
    for k, v in parse_qsl(u.query):
        print(f"  q {k} = {v if k in ('page_type','version','page_size','show_new_eta_banner','enforce_platform_type') else shape(v) if len(v)>12 else v}")
    print("  REQUEST HEADERS:")
    for h in r["headers"]:
        n = h["name"].lower()
        if n.startswith(":"):
            continue
        val = h["value"] if n in SAFE_HEADERS else shape(h["value"])
        print(f"    {h['name']}: {val}")
    print("  COOKIE NAMES:", sorted({c["name"] for c in r.get("cookies", [])}))
    pd = r.get("postData")
    if pd and pd.get("text"):
        try:
            print("  BODY:", json.dumps(mask(json.loads(pd["text"])), ensure_ascii=False)[:1500])
        except Exception:
            print("  BODY(non-json) len", len(pd["text"]))
    print("  RESPONSE HEADERS (names):", [h["name"] for h in e["response"]["headers"]])
