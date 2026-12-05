"""Full collection (A-03): 3 localities x 10 keywords, all pages, raw archive.

    python collect.py                      # everything, resumes cells already complete
    python collect.py --localities koramangala --keywords "protein bar" chips
    python collect.py --fresh              # ignore earlier raw pages and re-crawl

Policy (human decision 2026-12-05): sequential; 2-3 s between requests with jitter;
at most 2 retries on transient errors; on a WAF challenge / 401 / 403 stop the whole run
(no retry). Each page is saved as raw/<locality>/<keyword_slug>/<page>.json with request
metadata and crawled_at. Session secrets never reach the raw files: the body's
userSessionId is replaced with "<redacted>". A fresh intentId per (locality, keyword)
keeps the server's paging state isolated, and every page's returned search term is
checked against the query (ENDPOINTS.md section 3).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid

import zepto_config as cfg
from client import ZeptoBlocked, ZeptoClient, ZeptoError, load_env, now_iso, returned_term, term_matches
from parse import extract_items


def kw_slug(kw: str) -> str:
    return kw.strip().lower().replace(" ", "_")


def cell_done(d) -> bool:
    m = d / "_cell.json"
    return m.exists() and json.loads(m.read_text(encoding="utf-8")).get("status") == "complete"


def crawl_cell(client: ZeptoClient, slug: str, kw: str, store: dict) -> dict:
    d = cfg.RAW_DIR / slug / kw_slug(kw)
    if d.exists():
        # a cell is re-crawled as a whole so its pages share one intent; earlier attempts
        # are kept (moved), never deleted
        old = cfg.RAW_DIR / "_superseded" / slug / f"{kw_slug(kw)}_{now_iso().replace(':', '').replace('+', 'p')}"
        old.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(d), str(old))
    d.mkdir(parents=True)
    intent = str(uuid.uuid4())
    req_before = client.request_count
    pages, items, status, note = 0, 0, "complete", ""
    for page in range(cfg.MAX_PAGES):
        resp, body, meta = client.search(kw, page, intent)
        ok = term_matches(kw, resp)
        n_items = len(extract_items(resp))
        rec = {"locality": slug, "keyword": kw, "page": page, "crawled_at": meta["requested_at"],
               "saved_at": now_iso(),
               "request": {"method": "POST", "url": cfg.BASE_URL + "/user-search-service/api/v3/search",
                           "body": {**body, "userSessionId": "<redacted>"}, "attempts": meta["attempts"]},
               "store": {"primary_store_id": store["store_id"], "store_ids": store["store_ids"]},
               "returned_term": returned_term(resp), "term_matches": ok, "response": resp}
        (d / f"{page}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        pages += 1
        items += n_items if ok else 0
        if not ok:
            status, note = "term_mismatch", f"page {page} returned {returned_term(resp)!r}"
            break
        if resp.get("hasReachedEnd"):
            break
    else:
        status, note = "depth_cap", f"stopped at MAX_PAGES={cfg.MAX_PAGES} before hasReachedEnd"
    summary = {"locality": slug, "keyword": kw, "status": status, "note": note, "pages": pages,
               "items": items, "requests": client.request_count - req_before, "finished_at": now_iso()}
    (d / "_cell.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--localities", nargs="*", default=[l[0] for l in cfg.LOCALITIES])
    ap.add_argument("--keywords", nargs="*", default=cfg.KEYWORDS)
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args(argv)
    unknown = [k for k in a.keywords if k not in cfg.KEYWORDS] + \
              [l for l in a.localities if l not in {x[0] for x in cfg.LOCALITIES}]
    if unknown:
        print(f"unknown locality/keyword: {unknown}")
        return 2

    client = ZeptoClient(load_env())
    run = {"started_at": now_iso(), "cells": [], "stores": {}, "places": {}}
    exit_code = 0
    try:
        for slug, text, pin in cfg.LOCALITIES:
            if slug not in a.localities:
                continue
            todo = [k for k in a.keywords if a.fresh or not cell_done(cfg.RAW_DIR / slug / kw_slug(k))]
            if not todo:
                print(f"[{slug}] all requested cells already complete")
                continue
            place = client.resolve_place(text, pin)
            store = client.set_location(place["lat"], place["lng"])
            run["places"][slug] = place
            run["stores"][slug] = {"primary_store_id": store["store_id"], "store_ids": store["store_ids"],
                                   "storeServiceableResponse": store["storeServiceableResponse"],
                                   "resolved_at": store["requested_at"]}
            (cfg.RAW_DIR / slug).mkdir(parents=True, exist_ok=True)
            (cfg.RAW_DIR / slug / "_location.json").write_text(
                json.dumps({"place": place, **run["stores"][slug]}, indent=1), encoding="utf-8")
            print(f"[{slug}] {place['description']!r} -> store {store['store_id'][:8]}… "
                  f"({len(store['store_ids'])} store ids)")
            for kw in todo:
                try:
                    s = crawl_cell(client, slug, kw, store)
                except ZeptoError as ex:  # retries exhausted for this cell; keep going
                    s = {"locality": slug, "keyword": kw, "status": "error", "note": str(ex),
                         "pages": None, "items": None}
                    d = cfg.RAW_DIR / slug / kw_slug(kw)
                    d.mkdir(parents=True, exist_ok=True)
                    (d / "_cell.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
                run["cells"].append(s)
                print(f"  {kw:15s} {s['status']:13s} pages={s['pages']} requests={s.get('requests')} items={s['items']} {s['note']}", flush=True)
    except ZeptoBlocked as ex:
        print(f"BLOCKED: {ex}. Stopping the run (no retry, per policy).")
        run["blocked"] = str(ex)
        exit_code = 3
    except ZeptoError as ex:
        print(f"ERROR (location/store): {ex}")
        run["error"] = str(ex)
        exit_code = 4
    finally:
        run["finished_at"] = now_iso()
        run["requests_sent"] = client.request_count
        stores = {v["primary_store_id"] for v in run["stores"].values()}
        run["distinct_primary_stores"] = len(stores)
        cfg.RAW_DIR.mkdir(parents=True, exist_ok=True)
        stamp = run["started_at"].replace(":", "").replace("+", "p")
        (cfg.RAW_DIR / f"_run_{stamp}.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
        print(f"requests sent: {client.request_count}; distinct primary stores: {len(stores)} "
              f"over {len(run['stores'])} localities")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
