"""Live WAF check: one unsigned GET to get_page with no cookies/tokens. Prints status and WAF headers."""
import json, time, uuid, urllib.request, urllib.error
from urllib.parse import urlencode
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
def go(path, q):
    d = str(uuid.uuid4())
    h = {"accept": "application/json, text/plain, */*", "origin": "https://www.zepto.com", "referer": "https://www.zepto.com/",
         "user-agent": UA, "platform": "WEB", "app_version": "18.3.2", "tenant": "ZEPTO", "device_id": d, "deviceid": d}
    req = urllib.request.Request("https://bff-gateway.zepto.com" + path + "?" + urlencode(q), headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=20); st, rh, b = r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        st, rh, b = e.code, dict(e.headers), e.read()
    print(path, st, len(b))
    for k, v in rh.items():
        if k.lower().startswith(("x-amzn", "x-cache", "server", "content-type", "x-kong")):
            print("   ", k, "=", v if "waf" in k.lower() or k.lower() in ("server","content-type","x-cache") else "<present>")
go("/lms/api/v2/get_page", {"latitude": "12.9352", "longitude": "77.6245", "page_type": "HOME", "version": "v2",
   "show_new_eta_banner": "true", "page_size": "3", "enforce_platform_type": "DESKTOP"})
