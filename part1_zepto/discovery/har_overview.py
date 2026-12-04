"""Structural overview of a HAR: prints method, host, path, status, mime, size.
Never prints header values, cookie values, query values or bodies."""
import json, sys
from urllib.parse import urlsplit, parse_qsl
from collections import Counter

path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    har = json.load(f)
entries = har["log"]["entries"]
hosts = Counter()
rows = []
for i, e in enumerate(entries):
    req, resp = e["request"], e["response"]
    u = urlsplit(req["url"])
    hosts[u.netloc] += 1
    mime = resp.get("content", {}).get("mimeType", "")
    if u.netloc.endswith("zepto.com") or "zepto" in u.netloc or "zeptonow" in u.netloc:
        if "json" in mime or req["method"] == "POST":
            qkeys = ",".join(k for k, _ in parse_qsl(u.query))
            rows.append(f"{i:5d} {req['method']:6s} {resp['status']} {u.netloc}{u.path} q=[{qkeys}] {mime[:25]} {resp.get('content',{}).get('size')}")
print("HOSTS:")
for h, c in hosts.most_common(40):
    print(f"  {c:5d} {h}")
print("\nZEPTO JSON/POST REQUESTS:")
print("\n".join(rows))
