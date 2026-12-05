"""Raw Zepto search pages -> CSV (A-04). Standard library only.

    python parse.py            # raw/<locality>/<keyword>/<page>.json -> output/*.csv

Writes:
  output/zepto_search_results.csv        all products (D-29 header, D-23)
  output/amul_only.csv                   same header, brand == Amul (D-07, D-23)
  output/zepto_search_results.trace.csv  (locality slug, keyword, position) -> raw file + item index,
                                         used by verify.py to match rows back to raw responses

Field choices (see ENDPOINTS.md section 4):
  position         1-based display order across all pages of one (locality, keyword):
                   pages in order, then layout widgets in order, counting only items that
                   carry a productResponse. Every listed slot is one row: a variant shown
                   twice (typically an ad slot and its organic slot) gets two rows and two
                   positions; `sponsored` tells them apart (decision 2026-12-05).
  price            discountedSellingPrice in rupees (API gives paise)
  sponsored        "yes" if productResponse.meta.tags[].type == "SPONSORED"
  in stock         "no" if productResponse.outOfStock is true
  units available  productResponse.availableQuantity (blank if absent)
  store_id         productResponse.storeId: the store that serves that item (may be a
                   secondary store of the locality; the primary store is in the raw meta)
  crawled_at       the request time of the page the item came from (ISO-8601 with offset)
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import zepto_config as cfg


def extract_items(resp: dict) -> list[dict]:
    """Product items of one search response, in display order."""
    out = []
    for w_idx, w in enumerate(resp.get("layout") or []):
        items = (((w.get("data") or {}).get("resolver") or {}).get("data") or {}).get("items") or []
        for it in items:
            pr = it.get("productResponse") if isinstance(it, dict) else None
            if not pr:
                continue
            prod = pr.get("product") or {}
            var = pr.get("productVariant") or {}
            tags = [t.get("type") for t in ((pr.get("meta") or {}).get("tags") or []) if isinstance(t, dict)]
            price = pr.get("discountedSellingPrice")
            if price is None:
                price = pr.get("sellingPrice")
            out.append({
                "raw_index": len(out),  # ordinal among product items in this page
                "widget_index": w_idx,
                "widget_name": w.get("widgetName"),
                "product_id": prod.get("id"),
                "variant_id": var.get("id") or pr.get("id"),
                "name": prod.get("name"),
                "packsize": var.get("formattedPacksize"),
                "brand": prod.get("brand"),
                "sponsored": "SPONSORED" in tags,
                "price_paise": price,
                "mrp_paise": pr.get("mrp") if pr.get("mrp") is not None else var.get("mrp"),
                "out_of_stock": bool(pr.get("outOfStock")),
                "available_quantity": pr.get("availableQuantity"),
                "store_id": pr.get("storeId"),
            })
    return out


def rupees(paise) -> str:
    return "" if paise is None else f"{paise / 100:.2f}"


def rows_for_cell(pages: list[dict], locality_name: str, keyword: str) -> tuple[list[dict], dict]:
    """pages: [{"page": n, "crawled_at": str, "raw_file": str, "response": {...}}], any order.
    Returns (rows, stats). Each row has the CSV columns plus trace fields prefixed with '_'.
    stats["repeat_slots"] = rows whose (product, store_id) already appeared earlier in this
    list: the same CSV-visible definition verify.py uses, so anyone can recount it from the CSV."""
    rows, seen, repeats = [], set(), 0
    for pg in sorted(pages, key=lambda p: p["page"]):
        for it in extract_items(pg["response"]):
            product = it["name"] if not it["packsize"] else f"{it['name']} ({it['packsize']})"
            key = (product, it["store_id"] or "")
            repeats += key in seen  # counted for reporting only; the slot is still emitted
            seen.add(key)
            rows.append({
                "locality": locality_name,
                "keyword": keyword,
                "position": len(rows) + 1,
                "product": it["name"] if not it["packsize"] else f"{it['name']} ({it['packsize']})",
                "brand": it["brand"] or "",
                "sponsored": "yes" if it["sponsored"] else "no",
                "price": rupees(it["price_paise"]),
                "in stock": "no" if it["out_of_stock"] else "yes",
                "units available": "" if it["available_quantity"] is None else str(it["available_quantity"]),
                "store_id": it["store_id"] or "",
                "crawled_at": pg["crawled_at"],
                "_raw_file": pg["raw_file"],
                "_raw_index": it["raw_index"],
                "_page": pg["page"],
            })
    return rows, {"pages": len(pages), "rows": len(rows), "repeat_slots": repeats}


def load_raw_cells(raw_dir: Path = cfg.RAW_DIR) -> dict:
    """{(slug, keyword): [page records]} from raw/<slug>/<kw_slug>/<n>.json.
    Pages whose term_matches is False are skipped (and counted)."""
    cells: dict = {}
    for f in sorted(raw_dir.glob("*/*/*.json")):
        if f.parts[-3].startswith("_") or f.name.startswith("_"):
            continue
        rec = json.loads(f.read_text(encoding="utf-8"))
        key = (rec["locality"], rec["keyword"])
        cells.setdefault(key, [])
        if not rec.get("term_matches", True):
            continue
        cells[key].append({"page": rec["page"], "crawled_at": rec["crawled_at"],
                           "raw_file": f.relative_to(raw_dir.parent).as_posix(),
                           "response": rec["response"]})
    return cells


def write_csv(path: Path, rows: list[dict], label: str | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        if label:
            f.write(f"# {label}\n")
        w = csv.DictWriter(f, fieldnames=cfg.CSV_HEADER, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def write_trace(path: Path, rows: list[dict], slug_of: dict):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["locality_slug", "keyword", "position", "raw_file", "page", "raw_index"])
        for r in rows:
            w.writerow([slug_of[r["locality"]], r["keyword"], r["position"], r["_raw_file"], r["_page"], r["_raw_index"]])


def main(argv=None) -> int:
    cells = load_raw_cells()
    if not cells:
        print(f"No raw pages under {cfg.RAW_DIR}. Run collect.py first.")
        return 1
    all_rows, slug_of = [], {v: k for k, v in cfg.LOCALITY_NAMES.items()}
    for slug, _, _ in cfg.LOCALITIES:
        for kw in cfg.KEYWORDS:
            pages = cells.get((slug, kw), [])
            rows, st = rows_for_cell(pages, cfg.LOCALITY_NAMES[slug], kw)
            print(f"{slug:12s} {kw:15s} pages={st['pages']:2d} rows={st['rows']:4d} repeat_slots={st['repeat_slots']}")
            all_rows += rows
    out = cfg.OUTPUT_DIR
    write_csv(out / "zepto_search_results.csv", all_rows)
    amul = [r for r in all_rows if r["brand"].strip().lower() == cfg.BRAND.lower()]
    write_csv(out / "amul_only.csv", amul)
    write_trace(out / "zepto_search_results.trace.csv", all_rows, slug_of)
    print(f"wrote {len(all_rows)} rows ({len(amul)} {cfg.BRAND}) to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
