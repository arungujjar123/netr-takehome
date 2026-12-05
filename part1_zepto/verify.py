"""Checks the Part 1 CSV (A-04). Standard library only.

    python verify.py                                   # output/zepto_search_results.csv
    python verify.py --csv output/har_parser_demo.csv --expect-groups 0 --har-dir <dir>

Checks: exact D-29 header; expected keyword x locality groups present; positions 1..n
contiguous per group; no duplicate (locality, keyword, position); repeat slots reported
(a row whose product+store_id already appeared earlier in the same list); blanks per
column reported; yes/no values; crawled_at has a UTC offset; amul_only.csv is exactly the
Amul subset; N random rows re-derived from their raw file and item index. The
re-derivation walks the raw JSON here, independently of parse.py.
raw/ is gitignored: when it is absent (fresh clone) that check prints [skip] and instead
re-derives every row whose page is in the committed raw_samples/.
Exit code 0 = all hard checks pass.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import zepto_config as cfg


def read_csv(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        lines = [l for l in f if not l.startswith("#")]
    r = csv.reader(lines)
    header = next(r)
    return header, [dict(zip(header, row)) for row in r]


def nth_product(resp: dict, n: int) -> dict:
    k = -1
    for w in resp.get("layout") or []:
        for it in ((((w.get("data") or {}).get("resolver") or {}).get("data") or {}).get("items") or []):
            if isinstance(it, dict) and it.get("productResponse"):
                k += 1
                if k == n:
                    return it["productResponse"]
    raise IndexError(n)


_har_cache: dict = {}


def load_response(raw_ref: str, root: Path, har_dir: Path | None) -> dict:
    if raw_ref.startswith("har:"):
        name, idx = raw_ref[4:].split("#entry")
        if name not in _har_cache:
            _har_cache[name] = json.load(open(har_dir / name, encoding="utf-8"))["log"]["entries"]
        c = _har_cache[name][int(idx)]["response"]["content"]
        t = c["text"]
        if c.get("encoding") == "base64":
            t = base64.b64decode(t).decode("utf-8")
        return json.loads(t)
    return json.loads((root / raw_ref).read_text(encoding="utf-8"))["response"]


def sample_path(raw_ref: str) -> str:
    """raw/<slug>/<kw>/<page>.json -> raw_samples/<slug>__<kw>__p<page>.json (make_samples.py naming)."""
    parts = Path(raw_ref).parts
    if len(parts) == 4 and parts[0] == "raw":
        return f"raw_samples/{parts[1]}__{parts[2]}__p{Path(parts[3]).stem}.json"
    return raw_ref


def expected_from_raw(pr: dict) -> dict:
    prod, var = pr.get("product") or {}, pr.get("productVariant") or {}
    price = pr.get("discountedSellingPrice", pr.get("sellingPrice"))
    tags = {t.get("type") for t in ((pr.get("meta") or {}).get("tags") or [])}
    name = prod.get("name")
    if var.get("formattedPacksize"):
        name = f"{name} ({var['formattedPacksize']})"
    return {"product": name, "brand": prod.get("brand") or "",
            "sponsored": "yes" if "SPONSORED" in tags else "no",
            "price": "" if price is None else f"{price / 100:.2f}",
            "in stock": "no" if pr.get("outOfStock") else "yes",
            "units available": "" if pr.get("availableQuantity") is None else str(pr["availableQuantity"]),
            "store_id": pr.get("storeId") or ""}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=str(cfg.OUTPUT_DIR / "zepto_search_results.csv"))
    ap.add_argument("--expect-groups", type=int, default=len(cfg.LOCALITIES) * len(cfg.KEYWORDS),
                    help="0 = don't require the brief's 30 groups (e.g. HAR demo)")
    ap.add_argument("--samples", type=int, default=10)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--har-dir", default=None, help="needed when the trace points into HAR files")
    ap.add_argument("--root", default=str(cfg.ROOT), help="folder holding raw/ and raw_samples/ (default: part1_zepto)")
    a = ap.parse_args(argv)
    path = Path(a.csv)
    trace_path = path.with_suffix(".trace.csv")
    fails, warns = [], []

    header, rows = read_csv(path)
    print(f"file: {path}  rows: {len(rows)}")
    (fails if header != cfg.CSV_HEADER else []).append(f"header mismatch: {header}")
    print(f"[{'ok' if header == cfg.CSV_HEADER else 'FAIL'}] header == D-29")

    groups = defaultdict(list)
    for r in rows:
        groups[(r["locality"], r["keyword"])].append(r)
    if a.expect_groups:
        want = {(cfg.LOCALITY_NAMES[s], k) for s, _, _ in cfg.LOCALITIES for k in cfg.KEYWORDS}
        missing = sorted(want - set(groups))
        if missing or len(groups) != a.expect_groups:
            fails.append(f"groups: {len(groups)} present, missing {missing}")
        print(f"[{'ok' if not missing else 'FAIL'}] groups present: {len(groups)}/{a.expect_groups}"
              + (f" missing={missing}" if missing else ""))
    else:
        print(f"[info] groups present: {len(groups)} (not required)")

    bad_pos, dup_pos, repeats = [], 0, 0
    for g, rs in groups.items():
        pos = [int(r["position"]) for r in rs]
        if sorted(pos) != list(range(1, len(pos) + 1)):
            bad_pos.append(g)
        dup_pos += len(pos) - len(set(pos))
        c = Counter((r["product"], r["store_id"]) for r in rs)
        repeats += sum(v - 1 for v in c.values() if v > 1)
    if bad_pos:
        fails.append(f"non-contiguous positions in {bad_pos}")
    if dup_pos:
        fails.append(f"{dup_pos} duplicate (locality, keyword, position)")
    print(f"[{'ok' if not bad_pos else 'FAIL'}] positions contiguous 1..n in every group")
    print(f"[{'ok' if not dup_pos else 'FAIL'}] duplicate (locality, keyword, position): {dup_pos}")
    print(f"[info] repeat slots (row whose product+store_id already appeared earlier in the same list): {repeats}")

    blanks = {c: sum(1 for r in rows if r.get(c, "") == "") for c in cfg.CSV_HEADER}
    print("[info] blank cells per column: " + (", ".join(f"{c}={n}" for c, n in blanks.items() if n) or "none"))
    for c in ("locality", "keyword", "position", "product", "sponsored", "in stock", "store_id", "crawled_at"):
        if blanks.get(c):
            fails.append(f"{blanks[c]} blank '{c}'")

    bad_yn = [r for r in rows if r["sponsored"] not in ("yes", "no") or r["in stock"] not in ("yes", "no")]
    bad_ts = []
    for r in rows:
        try:
            if datetime.fromisoformat(r["crawled_at"]).utcoffset() is None:
                bad_ts.append(r)
        except ValueError:
            bad_ts.append(r)
    (fails.append(f"{len(bad_yn)} rows with non yes/no values") if bad_yn else None)
    (fails.append(f"{len(bad_ts)} crawled_at without offset/unparseable") if bad_ts else None)
    print(f"[{'ok' if not bad_yn else 'FAIL'}] sponsored / in stock are yes|no")
    print(f"[{'ok' if not bad_ts else 'FAIL'}] crawled_at ISO-8601 with offset")
    print(f"[info] sponsored rows: {sum(r['sponsored'] == 'yes' for r in rows)}, "
          f"out of stock: {sum(r['in stock'] == 'no' for r in rows)}, "
          f"{cfg.BRAND} rows: {sum(r['brand'].lower() == cfg.BRAND.lower() for r in rows)}")

    amul_path = path.parent / "amul_only.csv"
    if path.name == "zepto_search_results.csv" and amul_path.exists():
        ah, arows = read_csv(amul_path)
        want = [r for r in rows if r["brand"].strip().lower() == cfg.BRAND.lower()]
        ok = ah == cfg.CSV_HEADER and arows == want
        (fails.append("amul_only.csv is not exactly the Amul subset") if not ok else None)
        print(f"[{'ok' if ok else 'FAIL'}] amul_only.csv == Amul subset ({len(arows)} rows)")

    if not trace_path.exists():
        fails.append(f"missing trace file {trace_path.name}")
    elif rows:
        _, trace = read_csv(trace_path)
        tmap = {(t["locality_slug"], t["keyword"], t["position"]): t for t in trace}
        slug_of = {v: k for k, v in cfg.LOCALITY_NAMES.items()}
        root = Path(a.root)
        har_dir = Path(a.har_dir) if a.har_dir else None

        def check_row(r, t, label):
            pr = nth_product(load_response(t["raw_file"], root, har_dir), int(t["raw_index"]))
            exp = expected_from_raw(pr)
            diff = {k: (r[k], v) for k, v in exp.items() if r[k] != v}
            if diff:
                fails.append(f"row {r['keyword']}#{r['position']} differs from {label}: {diff}")
            return not diff, diff

        def trace_of(r):
            t = tmap.get((slug_of.get(r["locality"], r["locality"]), r["keyword"], r["position"]))
            if not t:
                fails.append(f"no trace for {r['locality']}|{r['keyword']}|{r['position']}")
            return t

        local_raw = [t["raw_file"] for t in trace if not t["raw_file"].startswith("har:")]
        raw_present = not local_raw or all((root / f).exists() for f in set(local_raw))
        if raw_present:
            rng = random.Random(a.seed)
            sample = rng.sample(rows, min(a.samples, len(rows)))
            matched = 0
            for r in sample:
                t = trace_of(r)
                if not t:
                    continue
                ok, diff = check_row(r, t, "raw")
                matched += ok
                print(f"   sample {r['locality'][:12]:12s} | {r['keyword']:13s} | pos {r['position']:>3s} -> "
                      f"{t['raw_file']} [page {t['page']} item {t['raw_index']}]: {'ok' if ok else f'MISMATCH {diff}'}")
            print(f"[{'ok' if matched == len(sample) else 'FAIL'}] {matched}/{len(sample)} random rows match raw")
        else:
            # fresh clone: raw/ is gitignored. Re-derive every row whose page is in raw_samples/.
            print("[skip] raw files not present (gitignored); checked against raw_samples/ instead")
            covered = matched = 0
            for r in rows:
                t = trace_of(r)
                if not t:
                    continue
                sp = sample_path(t["raw_file"])
                if not (root / sp).exists():
                    continue
                covered += 1
                ok, _ = check_row(r, {**t, "raw_file": sp}, "raw_samples")
                matched += ok
            pages = len({sample_path(t["raw_file"]) for t in trace if (root / sample_path(t["raw_file"])).exists()})
            if covered:
                print(f"[{'ok' if matched == covered else 'FAIL'}] {matched}/{covered} rows covered by "
                      f"raw_samples/ ({pages} pages) match their sample")
            else:
                print("[skip] no rows are covered by raw_samples/ either")

    print("\nRESULT:", "PASS" if not fails else "FAIL")
    for f in fails:
        print("  -", f)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
