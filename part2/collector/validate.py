"""Classify one /v1/search HTTP attempt into exactly one fetch_log.outcome (INTERFACES 4.1).

An HTTP 200 is never success on its own: the body must pass every check below
before it becomes `ok` / `valid_empty`. Pure functions, no I/O.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from part2.shared import contracts as c

ROW_FIELDS = {  # field -> accepted python types (bool is checked separately from int)
    "position": int, "product_id": str, "title": str, "brand": str,
    "price": int, "mrp": int, "in_stock": bool, "sponsored": bool,
}


@dataclass(frozen=True)
class SearchRequest:
    store_id: str
    keyword: str
    day: str
    page: int

    def params(self) -> dict:
        return {"store": self.store_id, "keyword": self.keyword, "day": self.day, "page": self.page}


@dataclass
class Verdict:
    outcome: str
    detail: str | None = None
    total: int | None = None
    has_next: bool | None = None
    rows: list = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.outcome in c.ACCEPTED_OUTCOMES


def expected_row_count(total: int, page: int) -> int:
    return max(0, min(c.PAGE_SIZE, total - c.PAGE_SIZE * (page - 1)))


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _type_ok(value, typ) -> bool:
    if typ is int:
        return _is_int(value)
    if typ is bool:
        return isinstance(value, bool)
    return isinstance(value, typ)


def classify_status(status: int | None, error: str | None) -> str | None:
    """Outcome decided by transport/status alone, or None if the body must be inspected (200)."""
    if status is None:
        return c.TIMEOUT if error == "timeout" else c.NETWORK_ERROR
    if status == 200:
        return None
    if status == 429:
        return c.RATE_LIMITED
    if status == 502:
        return c.UPSTREAM_ERROR
    if 500 <= status <= 599:
        return c.SERVER_ERROR
    if status in (400, 404):
        return c.BAD_REQUEST
    # any other status (3xx, 401, 403, 418 ...) is unexpected from this API: treat the body as untrustworthy
    return c.MALFORMED


def classify_search(req: SearchRequest, status: int | None, body: bytes | None, error: str | None = None,
                    page1_total: int | None = None, seen_product_ids: frozenset | set = frozenset()) -> Verdict:
    """page1_total: the accepted page-1 total of this query (for pages > 1).
    seen_product_ids: product_ids already accepted on the query's other pages."""
    pre = classify_status(status, error)
    if pre is not None:
        return Verdict(pre, f"HTTP {status}" if status is not None else error)

    try:
        doc = json.loads(body.decode("utf-8")) if body else None
    except (UnicodeDecodeError, ValueError) as e:
        return Verdict(c.MALFORMED, f"body is not JSON: {e}")
    if not isinstance(doc, dict):
        return Verdict(c.MALFORMED, "body is not a JSON object")

    # identity echo: the response must be about what we asked for
    for key in ("store_id", "keyword", "day", "page"):
        if key not in doc:
            return Verdict(c.MALFORMED, f"missing key {key!r}")
    want = {"store_id": req.store_id, "keyword": req.keyword, "day": req.day, "page": req.page}
    for key, value in want.items():
        got = doc[key]
        if key == "page":
            if not _is_int(got):
                return Verdict(c.MALFORMED, f"page has type {type(got).__name__}")
        if got != value:
            return Verdict(c.STORE_MISMATCH, f"response {key} {got!r} != requested {value!r}")

    # the silent failure: 200 without total. Never an empty search.
    if "total" not in doc:
        return Verdict(c.SOFT_EMPTY, "200 without total")
    total = doc["total"]
    if not _is_int(total):
        return Verdict(c.MALFORMED, f"total has type {type(total).__name__}")
    if total < 0 or total > c.MAX_TOTAL:
        return Verdict(c.MALFORMED, f"total {total} outside 0..{c.MAX_TOTAL}")

    for key, typ in (("has_next", bool), ("results", list)):
        if key not in doc:
            return Verdict(c.MALFORMED, f"missing key {key!r}", total=total)
        if not _type_ok(doc[key], typ):
            return Verdict(c.MALFORMED, f"{key} has type {type(doc[key]).__name__}", total=total)
    has_next, results = doc["has_next"], doc["results"]

    if page1_total is not None and req.page > 1 and total != page1_total:
        return Verdict(c.MALFORMED, f"total {total} != page-1 total {page1_total}", total=total)
    if has_next != (c.PAGE_SIZE * req.page < total):
        return Verdict(c.MALFORMED, f"has_next={has_next} inconsistent with total {total}, page {req.page}", total=total)
    want_n = expected_row_count(total, req.page)
    if len(results) != want_n:
        return Verdict(c.MALFORMED, f"{len(results)} rows, expected {want_n} (total {total}, page {req.page})", total=total)

    first = c.PAGE_SIZE * (req.page - 1) + 1
    seen = set(seen_product_ids)
    rows = []
    for i, r in enumerate(results):
        if not isinstance(r, dict):
            return Verdict(c.MALFORMED, f"row {i} is not an object", total=total)
        for key, typ in ROW_FIELDS.items():
            if key not in r:
                return Verdict(c.MALFORMED, f"row {i} missing {key!r}", total=total)
            if not _type_ok(r[key], typ):
                return Verdict(c.MALFORMED, f"row {i} {key} has type {type(r[key]).__name__}", total=total)
        if r["position"] != first + i:
            return Verdict(c.MALFORMED, f"row {i} position {r['position']}, expected {first + i}", total=total)
        if r["product_id"] in seen:
            return Verdict(c.MALFORMED, f"duplicate product_id {r['product_id']!r} in query", total=total)
        seen.add(r["product_id"])
        rows.append({k: r[k] for k in ROW_FIELDS})

    if total == 0:
        return Verdict(c.VALID_EMPTY, None, total=0, has_next=False, rows=[])
    return Verdict(c.OK, None, total=total, has_next=has_next, rows=rows)


def parse_retry_after(headers: dict | None, default: float = 1.0) -> float:
    if not headers:
        return default
    for k, v in headers.items():
        if k.lower() == "retry-after":
            try:
                return max(0.0, min(float(v), 120.0))
            except (TypeError, ValueError):
                return default   # HTTP-date form isn't used by this API; fall back
    return default
