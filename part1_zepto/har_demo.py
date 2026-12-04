"""Parser demo on browser-captured HAR responses. NOT the deliverable.

    python har_demo.py <dir-with-koramangala.har,whitefield.har,yelahanka.har>

Builds output/har_parser_demo.csv (+ .trace.csv) by running parse.rows_for_cell over the
search responses that Chrome recorded while a human browsed Zepto. These rows were NOT
collected by our code; the file's first line says so, and its name says "har_parser_demo".
It exists only to show that parse.py and verify.py work on real Zepto responses.

A HAR search sequence is one intentId (the server's paging key). Only pages whose returned
term matches the query are used (the same rule as collect.py). Per (locality, query) we keep
the sequence that starts at page 0 and reaches hasReachedEnd; ties go to the longest, then the latest.
"""
from __future__ import annotations

import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import zepto_config as cfg
from client import term_matches
from parse import rows_for_cell, write_csv, write_trace

LABEL = ("PARSED FROM BROWSER-CAPTURED HAR, NOT COLLECTED BY OUR CODE - parser demo only, "
         "not the Part 1 deliverable")


def har_sequences(har_path: Path):
    entries = json.load(open(har_path, encoding="utf-8"))["log"]["entries"]
    seqs: dict = {}
    for i, e in enumerate(entries):
        r = e["request"]
        if not r["url"].endswith("/user-search-service/api/v3/search") or not r.get("postData"):
            continue
        body = json.loads(r["postData"]["text"])
        c = e["response"]["content"]
        t = c.get("text") or ""
        if c.get("encoding") == "base64":
            t = base64.b64decode(t).decode("utf-8")
        if not t:
            continue
        resp = json.loads(t)
        if not resp.get("totalProductCount"):
            continue  # type-ahead prefix calls
        key = (body["intentId"], body["query"].strip().lower())
        seqs.setdefault(key, []).append({
            "page": body["pageNumber"],
            "crawled_at": datetime.fromisoformat(e["startedDateTime"].replace("Z", "+00:00")).isoformat(timespec="seconds"),
            "raw_file": f"har:{har_path.name}#entry{i}", "response": resp, "query": body["query"],
            "order": i})
    return seqs


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    har_dir = Path(argv[0])
    all_rows, slug_of = [], {}
    for slug, _, _ in cfg.LOCALITIES:
        hp = har_dir / f"{slug}.har"
        if not hp.exists():
            print(f"[{slug}] no HAR at {hp}")
            continue
        best: dict = {}
        for (intent, q), pages in har_sequences(hp).items():
            pages.sort(key=lambda p: (p["page"], p["order"]))
            good = []
            for p in pages:  # contiguous from page 0, stop at first term mismatch
                if p["page"] != len(good) or not term_matches(q, p["response"]):
                    break
                good.append(p)
            rank = lambda s: (bool(s[-1]["response"].get("hasReachedEnd")), len(s), s[0]["order"])
            if good and (q not in best or rank(good) > rank(best[q])):
                best[q] = good
        name = cfg.LOCALITY_NAMES[slug]
        slug_of[name] = slug
        for q, pages in sorted(best.items()):
            rows, st = rows_for_cell(pages, name, q)
            end = pages[-1]["response"].get("hasReachedEnd")
            print(f"[{slug}] {q!r}: pages={st['pages']} reached_end={end} rows={st['rows']} "
                  f"repeats_dropped={st['repeats_dropped']}")
            all_rows += rows
    out = cfg.OUTPUT_DIR / "har_parser_demo.csv"
    write_csv(out, all_rows, label=LABEL)
    write_trace(out.with_suffix(".trace.csv"), all_rows, slug_of)
    print(f"wrote {len(all_rows)} rows to {out} (labelled: {LABEL[:48]}...)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
