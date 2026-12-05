"""Direct HTTP client for Zepto's web API (A-02). Standard library only (urllib).

Session secrets are read from part1_zepto/.env (gitignored) and are never printed,
logged or written to raw files. We do NOT compute `request-signature`, and we do not
solve WAF challenges: a challenge (HTTP 202 + x-amzn-waf-action) or a 401/403 raises
ZeptoBlocked and the caller stops.

Usage (Windows: `py` or `python`):
    python client.py --smoke --lat 12.9352 --lng 77.6245
                                             # Koramangala: get_page + search page 0 (2 requests)
    python client.py --keyword "protein bar" # A-02 proof: 1 keyword x 3 localities, page 0
"""
from __future__ import annotations

import argparse
import gzip
import json
import random
import sys
import time
import uuid
import zlib
from datetime import datetime
from urllib import error, request
from urllib.parse import urlencode

import zepto_config as cfg

ENV_KEYS = ["ZEPTO_COOKIE", "ZEPTO_XSRF_TOKEN", "ZEPTO_CSRF_SECRET", "ZEPTO_DEVICE_ID",
            "ZEPTO_SESSION_ID", "ZEPTO_USER_AGENT"]
REQUIRED_ENV = ["ZEPTO_COOKIE", "ZEPTO_DEVICE_ID", "ZEPTO_SESSION_ID", "ZEPTO_USER_AGENT"]


class ZeptoBlocked(RuntimeError):
    """WAF challenge, 401 or 403. Never retried."""


class ZeptoError(RuntimeError):
    """Non-transient failure or retries exhausted."""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_env(path=cfg.ENV_PATH) -> dict:
    """Minimal KEY=VALUE parser (no dependency). Values may be wrapped in quotes."""
    if not path.exists():
        raise SystemExit(f"Missing {path}. See METHODOLOGY.md / ENDPOINTS.md for the keys.")
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.strip()] = v
    missing = [k for k in REQUIRED_ENV if not env.get(k)]
    if missing:
        raise SystemExit(f".env is missing: {', '.join(missing)} (values are never printed)")
    return env


def _decode(raw: bytes, enc: str | None) -> bytes:
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        return zlib.decompress(raw)
    return raw


class ZeptoClient:
    def __init__(self, env: dict, delay_range=cfg.DELAY_RANGE_S, log_path=cfg.REQUEST_LOG):
        self.env = env
        self.delay_range = delay_range
        self.log_path = log_path
        self._last_request = 0.0
        self.store: dict | None = None
        self.request_count = 0

    # ---------- transport ----------
    def _headers(self, extra: dict | None = None) -> dict:
        rid = str(uuid.uuid4())
        e = self.env
        h = {
            "accept": "application/json, text/plain, */*",
            "accept-encoding": "gzip, deflate",
            "accept-language": "en-US,en;q=0.9",
            "origin": "https://www.zepto.com",
            "referer": "https://www.zepto.com/",
            "user-agent": e["ZEPTO_USER_AGENT"],
            "cookie": e["ZEPTO_COOKIE"],
            "platform": "WEB", "app_sub_platform": "WEB",
            "app_version": cfg.APP_VERSION, "appversion": cfg.APP_VERSION,
            "tenant": "ZEPTO", "marketplace_type": "SUPER_SAVER", "source": "DIRECT",
            "auth_from_cookie": "true", "auth_revamp_flow": "v2",
            "cache-control": "no-cache", "pragma": "no-cache",
            "compatible_components": cfg.COMPATIBLE_COMPONENTS,
            "device_id": e["ZEPTO_DEVICE_ID"], "deviceid": e["ZEPTO_DEVICE_ID"],
            "session_id": e["ZEPTO_SESSION_ID"], "sessionid": e["ZEPTO_SESSION_ID"],
            "request_id": rid, "requestid": rid,
        }
        if e.get("ZEPTO_XSRF_TOKEN"):
            h["x-xsrf-token"] = e["ZEPTO_XSRF_TOKEN"]
        if e.get("ZEPTO_CSRF_SECRET"):
            h["x-csrf-secret"] = e["ZEPTO_CSRF_SECRET"]
        if self.store:
            s = self.store
            h.update({"store_id": s["store_id"], "storeid": s["store_id"],
                      "store_ids": ",".join(s["store_ids"]),
                      "store_etas": json.dumps(s["store_etas"], separators=(",", ":"))})
            if s.get("store_serviceability"):
                h["store_serviceability"] = s["store_serviceability"]
        h.update(extra or {})
        return h

    def _pace(self):
        wait = random.uniform(*self.delay_range) - (time.monotonic() - self._last_request)
        if self._last_request and wait > 0:
            time.sleep(wait)

    def _log(self, rec: dict):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def call(self, method: str, path: str, query: dict | None = None, body: dict | None = None,
             extra_headers: dict | None = None, tag: str = ""):
        """Returns (json, response_headers, meta). Raises ZeptoBlocked / ZeptoError."""
        url = cfg.BASE_URL + path + ("?" + urlencode(query) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        attempt = 0
        while True:
            self._pace()
            hdrs = self._headers(extra_headers)
            if data is not None:
                hdrs["content-type"] = "application/json"
            req = request.Request(url, data=data, headers=hdrs, method=method)
            started = now_iso()
            self._last_request = time.monotonic()
            self.request_count += 1
            status, rh, raw, err = None, {}, b"", None
            try:
                with request.urlopen(req, timeout=cfg.TIMEOUT_S) as r:
                    status, rh, raw = r.status, dict(r.headers), r.read()
            except error.HTTPError as ex:
                status, rh, raw = ex.code, dict(ex.headers), ex.read()
            except (error.URLError, TimeoutError, ConnectionError) as ex:
                err = type(ex).__name__
            rh_l = {k.lower(): v for k, v in rh.items()}
            waf = rh_l.get("x-amzn-waf-action")
            self._log({"t": started, "tag": tag, "method": method, "path": path, "status": status,
                       "bytes": len(raw), "waf_action": waf, "error": err, "attempt": attempt})
            if waf or status in (401, 403):
                raise ZeptoBlocked(f"{method} {path}: status={status} waf_action={waf}")
            transient = err is not None or status in (429, 500, 502, 503, 504)
            if transient:
                if attempt >= cfg.MAX_RETRIES:
                    raise ZeptoError(f"{method} {path}: gave up after {attempt + 1} attempts "
                                     f"(status={status} error={err})")
                attempt += 1
                ra = rh_l.get("retry-after")
                back = float(ra) if ra and ra.isdigit() else random.uniform(*cfg.RETRY_BACKOFF_S) * attempt
                time.sleep(back)
                continue
            if status != 200:
                raise ZeptoError(f"{method} {path}: unexpected status {status}")
            try:
                obj = json.loads(_decode(raw, rh_l.get("content-encoding")))
            except ValueError as ex:
                raise ZeptoError(f"{method} {path}: non-JSON body ({ex})") from None
            return obj, rh_l, {"status": status, "requested_at": started, "attempts": attempt + 1}

    # ---------- location / store ----------
    def resolve_place(self, text: str, pincode: str) -> dict:
        """Platform geocoder: autocomplete -> details. Picks the first prediction whose
        description contains the pincode; refuses to guess otherwise."""
        ac, _, _ = self.call("GET", "/api/v1/maps/place/autocomplete/",
                             {"place_name": text, "user_latitude": "", "user_longitude": ""},
                             tag="autocomplete")
        preds = ac.get("predictions") or []
        match = next((p for p in preds if pincode in (p.get("description") or "")), None)
        if not match:
            raise ZeptoError(f"no autocomplete prediction contains {pincode} for {text!r} "
                             f"({len(preds)} predictions)")
        det, _, _ = self.call("GET", "/api/v1/maps/place/details/",
                              {"place_id": match["place_id"]}, tag="place_details")
        res = det.get("result") or {}
        loc = (res.get("geometry") or {}).get("location") or {}
        if loc.get("lat") is None:
            raise ZeptoError(f"place details for {text!r} have no coordinates")
        return {"description": match.get("description"),
                "formatted_address": res.get("formatted_address"),
                "lat": loc["lat"], "lng": loc["lng"]}

    def set_location(self, lat: float, lng: float) -> dict:
        """Calls get_page for the coordinates; the platform answers with the serving store.
        Store headers for later calls are built only from this response."""
        self.store = None  # never carry the previous locality's store into this call
        gp, rh, meta = self.call("GET", "/lms/api/v2/get_page", {
            "latitude": lat, "longitude": lng, "page_type": "HOME", "version": "v2",
            "show_new_eta_banner": "true", "page_size": "3", "enforce_platform_type": "DESKTOP"},
            tag="get_page")
        ssr = gp.get("storeServiceableResponse") or {}
        if not ssr.get("serviceable") or not ssr.get("storeId"):
            raise ZeptoError(f"location ({lat},{lng}) not serviceable: serviceable={ssr.get('serviceable')}")
        store_ids = [ssr["storeId"]] + list(ssr.get("secondaryStoreIds") or [])
        serv_raw = rh.get("store_serviceability")
        etas = {}
        if serv_raw:
            try:
                for sid, v in (json.loads(serv_raw).get("data") or {}).items():
                    etas[sid] = v.get("eta")
            except ValueError:
                pass
        self.store = {"store_id": ssr["storeId"], "store_ids": store_ids,
                      "store_etas": {k: etas[k] for k in store_ids if k in etas},
                      "store_serviceability": serv_raw}
        return {"store_id": ssr["storeId"], "store_ids": store_ids,
                "storeServiceableResponse": ssr,
                "storeServiceableResponseV2": gp.get("storeServiceableResponseV2"),
                "store_serviceability_header": serv_raw, "requested_at": meta["requested_at"]}

    # ---------- search ----------
    def search(self, query: str, page: int, intent_id: str):
        if not self.store:
            raise ZeptoError("set_location() first")
        body = {"query": query, "pageNumber": page, "intentId": intent_id, "mode": "AUTOSUGGEST",
                "userSessionId": self.env["ZEPTO_SESSION_ID"]}
        obj, _, meta = self.call("POST", "/user-search-service/api/v3/search", body=body,
                                 extra_headers={"x-without-bearer": "true"}, tag=f"search p{page}")
        return obj, body, meta


def returned_term(resp: dict) -> str:
    return (((resp.get("meta") or {}).get("qcl_meta") or {}).get("final_search_term")
            or resp.get("algoliaQueryID") or "")


def term_matches(query: str, resp: dict) -> bool:
    """Paging gotcha (ENDPOINTS.md section 3): pages must belong to the requested query.
    The platform may auto-correct (panner -> paneer), so accept either algoliaQueryID
    (echo of the query) or final_search_term equal to the query, case-insensitively."""
    q = query.strip().lower()
    echoes = {(resp.get("algoliaQueryID") or "").strip().lower(), returned_term(resp).strip().lower()}
    return q in echoes


def _summary(resp: dict) -> str:
    import parse
    items = parse.extract_items(resp)
    return (f"currentPage={resp.get('currentPage')} hasReachedEnd={resp.get('hasReachedEnd')} "
            f"total={resp.get('totalProductCount')} items={len(items)} "
            f"sponsored={sum(i['sponsored'] for i in items)} term={returned_term(resp)!r}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--smoke", action="store_true",
                   help="exactly 2 requests: get_page + search page 0 for Koramangala (needs --lat/--lng)")
    g.add_argument("--keyword", help="A-02 proof: this keyword x 3 localities, page 0 only")
    ap.add_argument("--lat", type=float)
    ap.add_argument("--lng", type=float)
    a = ap.parse_args(argv)
    if a.smoke and (a.lat is None or a.lng is None):
        ap.error("--smoke needs --lat and --lng")
    client = ZeptoClient(load_env())
    locs = cfg.LOCALITIES[:1] if a.smoke else cfg.LOCALITIES
    kw = "protein bar" if a.smoke else a.keyword
    out_dir = cfg.RAW_DIR / "_proof"
    out_dir.mkdir(parents=True, exist_ok=True)
    seen_stores = {}
    try:
        for slug, text, pin in locs:
            if a.smoke:
                # D-43 smoke test = exactly 2 requests: coordinates are given on the CLI
                place = {"description": f"{text} (coordinates from --lat/--lng)", "lat": a.lat, "lng": a.lng}
            else:
                # coordinates come from the platform's own geocoder (autocomplete -> details)
                place = client.resolve_place(text, pin)
            st = client.set_location(place["lat"], place["lng"])
            seen_stores[slug] = st["store_id"]
            resp, body, meta = client.search(kw, 0, str(uuid.uuid4()))
            ok = term_matches(kw, resp)
            rec = {"locality": slug, "keyword": kw, "page": 0, "crawled_at": meta["requested_at"],
                   "place": place, "store": {k: v for k, v in st.items() if k != "store_serviceability_header"},
                   "request": {"method": "POST", "path": "/user-search-service/api/v3/search",
                               "body": {**body, "userSessionId": "<redacted>"}},
                   "term_matches": ok, "response": resp}
            (out_dir / f"{slug}_{kw.replace(' ', '_')}_p0.json").write_text(json.dumps(rec), encoding="utf-8")
            print(f"[{slug}] place={place['description']!r} store={st['store_id'][:8]}… "
                  f"stores={len(st['store_ids'])} | {_summary(resp)} | term_ok={ok}")
    except ZeptoBlocked as ex:
        print(f"BLOCKED: {ex}. Stopping (no retry, per policy).")
        return 3
    except ZeptoError as ex:
        print(f"ERROR: {ex}")
        return 4
    finally:
        print(f"requests sent: {client.request_count} (log: {cfg.REQUEST_LOG})")
    if len(locs) > 1:
        distinct = len(set(seen_stores.values()))
        print(f"distinct primary stores across {len(seen_stores)} localities: {distinct}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
