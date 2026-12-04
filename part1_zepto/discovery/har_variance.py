"""For each header / cookie on bff-gateway requests, count distinct values per HAR
and across HARs. Prints only counts and 8-char sha256 fingerprints, never values."""
import json, sys, hashlib
from collections import defaultdict
from urllib.parse import urlsplit

def fp(v):
    return hashlib.sha256(v.encode()).hexdigest()[:8]

per = {}
for path in sys.argv[1:]:
    E = json.load(open(path, encoding="utf-8"))["log"]["entries"]
    d = defaultdict(list)
    n = 0
    for e in E:
        r = e["request"]
        if urlsplit(r["url"]).netloc != "bff-gateway.zepto.com":
            continue
        n += 1
        for h in r["headers"]:
            if not h["name"].startswith(":") and h["name"].lower() not in ("cookie", "content-length"):
                d["H:" + h["name"].lower()].append(h["value"])
        for c in r.get("cookies", []):
            d["C:" + c["name"]].append(c["value"])
    per[path.split("/")[-1]] = (n, d)

names = sorted(set().union(*[set(d) for _, d in per.values()]))
print(f"{'name':32s} " + " ".join(f"{k[:11]:>22s}" for k in per))
for nm in names:
    cells = []
    for k, (n, d) in per.items():
        vals = d.get(nm, [])
        distinct = sorted(set(vals))
        fps = ",".join(fp(v) for v in distinct[:2]) if len(distinct) <= 2 else ""
        cells.append(f"{len(vals):3d}/{n:<3d} d={len(distinct):<3d} {fps[:17]:17s}"[:22])
    print(f"{nm:32s} " + " ".join(f"{c:>22s}" for c in cells))
