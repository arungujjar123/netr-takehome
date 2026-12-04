"""Print the key tree of a HAR entry's JSON response (types + sample scalars,
ids masked). Usage: har_resp.py HAR IDX [maxdepth]"""
import json, re, sys, base64

ID = re.compile(r"^[0-9a-fA-F-]{16,}$|^[A-Za-z0-9_\-\.=+/]{28,}$")
E = json.load(open(sys.argv[1], encoding="utf-8"))["log"]["entries"]
e = E[int(sys.argv[2])]
maxd = int(sys.argv[3]) if len(sys.argv) > 3 else 6
c = e["response"]["content"]
t = c.get("text", "")
if c.get("encoding") == "base64":
    t = base64.b64decode(t).decode("utf-8")
obj = json.loads(t)

def show(o, p="", d=0):
    if d > maxd:
        return
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, (dict, list)):
                print(f"{'  '*d}{k}: {type(v).__name__}{'['+str(len(v))+']' if isinstance(v,list) else ''}")
                show(v, p + "." + k, d + 1)
            else:
                s = v
                if isinstance(v, str):
                    s = "<id>" if ID.match(v) else v[:60]
                print(f"{'  '*d}{k}: {s!r}")
    elif isinstance(o, list) and o:
        show(o[0], p + "[0]", d)

show(obj)
