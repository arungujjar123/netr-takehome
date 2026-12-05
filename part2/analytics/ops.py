"""Allowlisted analytics operations (docs/INTERFACES.md sections 5 and 6).

Used by both the dashboard and the ask-box; the ask-box can call nothing else
and the LLM never writes SQL.

    ops = Ops("data/fixture.db")
    env = ops.visibility("2026-11-08", "2026-11-14", city="Bengaluru")

Every op returns the envelope
    {op, args, scope, value, coverage, caveats, sql}
Shares are fractions in [0, 1]; every delta is precomputed in percentage
points (`delta_pp`, D-22). No measured data -> `value: null` plus a `reason`,
never 0.

How the numbers are built (section 5, not redefined here):
- Only canonical stores count (aliases excluded) and only observations
  (store, keyword, day) with query_coverage.first_screen_ok = 1.
- Per observation: organic share = brand organic rows in positions 1-8 / all
  organic rows in 1-8; sponsored share likewise (undefined when the search had
  no sponsored slots); valid_empty (total = 0) searches are measured but their
  shares are undefined ("no results").
- A keyword's value is the mean over its measured (store, day) observations;
  keywords are combined weighted by monthly_searches, using only keywords that
  have a value. Stores and days are equally weighted (D-09).

The data is read once per DB file version into memory (a few thousand
observations) and aggregated in Python. The SQL that loads it is listed in
every envelope's `sql` field.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path

from part2.shared import db as shared_db
from part2.shared.contracts import (
    COVERAGE_LOW,
    COVERAGE_OK,
    FIRST_SCREEN_MAX_POSITION,
    NOT_COLLECTED,
    PARTIAL,
    STOCKOUT_ALERT_DAYS,
    STOCKOUT_WATCH_DAYS,
    VALID_EMPTY,
    ScopeError,
)

DEFAULT_BRAND = "Peakfuel"          # the brand named in assignment/QUICKSHELF_API.md
METRICS = ("organic_share", "sponsored_share", "presence", "in_stock_rate")
SHARE_KINDS = {"organic": "organic_share", "sponsored": "sponsored_share"}
MAX_LISTED_CELLS = 40               # not-measured cells listed per envelope (the count is always complete)
FS = FIRST_SCREEN_MAX_POSITION

METRIC_DEFINITIONS = {
    "organic_share": "Organic first-screen share: the brand's share of the organic (non-sponsored) slots in "
                     "positions 1-8, per search, averaged per keyword over measured store-days, then weighted "
                     "by keyword monthly searches.",
    "sponsored_share": "Sponsored first-screen share: the brand's share of the sponsored slots in positions 1-8 "
                       "(undefined for searches with no sponsored slots), aggregated the same way.",
    "presence": "First-screen presence: share of measured searches (with results) where the brand has at "
                "least one organic row in positions 1-8.",
    "in_stock_rate": "First-screen in-stock rate: share of the brand's rows in positions 1-8 that are in stock.",
}

# --- SQL that loads the data (shown in every envelope) -----------------------
SQL_STORES = (
    "SELECT s.store_id, s.name, s.city, COALESCE(a.canonical_store_id, s.store_id) AS canonical_store_id, "
    "a.evidence FROM stores s LEFT JOIN store_aliases a ON a.store_id = s.store_id ORDER BY s.store_id"
)
SQL_KEYWORDS = "SELECT keyword, monthly_searches FROM keywords ORDER BY monthly_searches DESC, keyword"
SQL_DAYS = "SELECT day FROM query_coverage UNION SELECT day FROM serp_pages ORDER BY day"
SQL_COVERAGE = (
    "SELECT store_id, keyword, day, status, first_screen_ok, deep_ok, total, reason FROM query_coverage"
)
SQL_DAY_TRUST = "SELECT day, verdict, first_screen_coverage, deep_coverage, notes FROM day_trust ORDER BY day"
SQL_BRAND_OBS = (
    "SELECT r.store_id, r.keyword, r.day, r.brand, "
    f"SUM(CASE WHEN r.position <= {FS} AND r.sponsored = 0 THEN 1 ELSE 0 END) AS organic_fs, "
    f"SUM(CASE WHEN r.position <= {FS} AND r.sponsored = 1 THEN 1 ELSE 0 END) AS sponsored_fs, "
    f"SUM(CASE WHEN r.position <= {FS} AND r.in_stock = 1 THEN 1 ELSE 0 END) AS in_stock_fs, "
    "MIN(CASE WHEN r.sponsored = 0 THEN r.position END) AS best_organic_position "
    "FROM serp_rows r JOIN query_coverage q "
    "ON q.store_id = r.store_id AND q.keyword = r.keyword AND q.day = r.day "
    "WHERE q.first_screen_ok = 1 GROUP BY r.store_id, r.keyword, r.day, r.brand"
)
SQL_LISTINGS = (
    "SELECT r.store_id, r.day, r.keyword, r.product_id, r.brand, r.title, r.in_stock "
    "FROM serp_rows r JOIN query_coverage q "
    "ON q.store_id = r.store_id AND q.keyword = r.keyword AND q.day = r.day "
    "WHERE q.first_screen_ok = 1"
)
SQL_CHECKS = (
    "SELECT run_at, check_name, severity, scope, detail FROM check_results "
    "WHERE severity IN ('warn', 'fail') ORDER BY run_at DESC, check_name"
)
SQL_ALL = [SQL_STORES, SQL_KEYWORDS, SQL_DAYS, SQL_COVERAGE, SQL_DAY_TRUST, SQL_BRAND_OBS]


# --- small helpers -----------------------------------------------------------
def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _iso(d: dt.date) -> str:
    return d.isoformat()


def _shift(day: str, n: int) -> str:
    return _iso(_d(day) + dt.timedelta(days=n))


def _r4(x):
    return None if x is None else round(x, 4)


# ---- display strings (R-05): the LLM copies these verbatim instead of rounding numbers itself
SHARE_FIELDS = ("value", "baseline", "a", "b", "comparison_max")


def fmt_pct(x, dp=1):
    return None if x is None else f"{x * 100:.{dp}f}%"


def fmt_pp(x, dp=1):
    if x is None:
        return None
    sign = "+" if x > 0 else "−" if x < 0 else "±"
    return f"{sign}{abs(x):.{dp}f} pp"


def coverage_display(cov):
    e, m, wc = cov.get("expected_obs"), cov.get("measured_obs"), cov.get("weighted_coverage")
    if not m or wc is None:
        return f"{m or 0} of {e} searches measured"
    return f"{m} of {e} searches measured ({wc * 100:.1f}% volume-weighted)"


def add_displays(obj):
    """Adds <field>_display next to every share fraction, delta_display next to every delta_pp, and display to every
    coverage block, recursively and in place. Integers (positions, counts) and dicts that already carry a display
    (best_organic_position) are left alone. Returns obj."""
    if isinstance(obj, list):
        for x in obj:
            add_displays(x)
    elif isinstance(obj, dict):
        if "expected_obs" in obj and "measured_obs" in obj:
            obj["display"] = coverage_display(obj)
        elif "display" not in obj:
            for k in SHARE_FIELDS:
                v = obj.get(k)
                if isinstance(v, float):
                    obj[f"{k}_display"] = fmt_pct(v)
        for k in [k for k in obj if k == "delta_pp" or k.endswith("_delta_pp")]:
            v = obj[k]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                obj["delta_display" if k == "delta_pp" else k[:-3] + "_display"] = fmt_pp(v)
        for v in list(obj.values()):
            if isinstance(v, (dict, list)):
                add_displays(v)
    return obj


def delta_pp(a, b):
    """(a - b) in percentage points, 2 decimals; None if either side is missing."""
    if a is None or b is None:
        return None
    return round((a - b) * 100.0, 2)


def coverage_label(wc) -> str:
    if wc is None:
        return "insufficient coverage"
    if wc >= COVERAGE_OK:
        return "ok"
    if wc >= COVERAGE_LOW:
        return "low coverage"
    return "insufficient coverage"


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


# --- the in-memory snapshot ---------------------------------------------------
class _Data:
    """Everything the ops need, read once from a read-only connection."""

    def __init__(self, conn):
        q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731
        self.stores = {}
        for r in q(SQL_STORES):
            self.stores[r["store_id"]] = {
                "store_id": r["store_id"], "name": r["name"], "city": r["city"],
                "canonical_store_id": r["canonical_store_id"], "evidence": r["evidence"],
            }
        self.keywords = {r["keyword"]: int(r["monthly_searches"]) for r in q(SQL_KEYWORDS)}
        self.days = [r["day"] for r in q(SQL_DAYS)]
        self.cov = {}
        for r in q(SQL_COVERAGE):
            self.cov[(r["store_id"], r["keyword"], r["day"])] = dict(r)
        self.day_trust = {r["day"]: dict(r) for r in q(SQL_DAY_TRUST)}
        # per measured observation: {brand: [organic_fs, sponsored_fs, in_stock_fs, best_organic_position]}
        self.obs = {}
        brands = set()
        for r in q(SQL_BRAND_OBS):
            key = (r["store_id"], r["keyword"], r["day"])
            b = r["brand"] if r["brand"] is not None else ""
            if b:
                brands.add(b)
            self.obs.setdefault(key, {})[b] = (
                int(r["organic_fs"]), int(r["sponsored_fs"]), int(r["in_stock_fs"]), r["best_organic_position"])
        self.brands = sorted(brands)
        self.obs_totals = {}
        for key, by_brand in self.obs.items():
            self.obs_totals[key] = (sum(v[0] for v in by_brand.values()), sum(v[1] for v in by_brand.values()))
        # listings for the stock rule: (product_id, store_id) -> day -> [in_stock flags]; plus metadata
        self.listings = {}
        self.listing_keywords = {}
        self.products = {}
        for r in q(SQL_LISTINGS):
            k = (r["product_id"], r["store_id"])
            self.listings.setdefault(k, {}).setdefault(r["day"], []).append(int(r["in_stock"]))
            self.listing_keywords.setdefault((k, r["day"]), set()).add(r["keyword"])
            self.products.setdefault(r["product_id"], {"brand": r["brand"], "title": r["title"]})
        try:
            self.checks = [dict(r) for r in q(SQL_CHECKS)]
        except Exception:  # pragma: no cover - table exists per schema
            self.checks = []
        measured_days = sorted({k[2] for k, c in self.cov.items() if c["first_screen_ok"]})
        self.latest_day = measured_days[-1] if measured_days else (self.days[-1] if self.days else None)
        self.canonical = sorted(s for s, v in self.stores.items() if v["canonical_store_id"] == s)
        self.aliased = sorted(s for s, v in self.stores.items() if v["canonical_store_id"] != s)
        self.cities = sorted({v["city"] for v in self.stores.values() if v["city"]})
        self._memo = {}


_CACHE: dict = {}
_LOCK = threading.Lock()


def _signature(path: Path):
    sig = []
    for f in (path, path.with_name(path.name + "-wal")):
        try:
            st = f.stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            sig.append(None)
    return tuple(sig)


def _load(path: Path) -> _Data:
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    key = str(path.resolve())
    sig = _signature(path)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
        conn = shared_db.connect(path, readonly=True)
        try:
            data = _Data(conn)
        finally:
            conn.close()
        _CACHE[key] = (sig, data)
        return data


# --- the operations -----------------------------------------------------------
class Ops:
    """The allowlisted operations over one database file (read-only)."""

    def __init__(self, db_path=None):
        if db_path is None:
            from part2.shared.config import get_settings
            db_path = get_settings().db_path
        self.db_path = Path(db_path)
        self._data = None
        self._checked = 0.0

    @property
    def data(self) -> _Data:
        # Re-check the file signature at most once a second; ops touch .data thousands of times per call.
        now = time.monotonic()
        if self._data is None or now - self._checked > 1.0:
            self._data = _load(self.db_path)
            self._checked = now
        return self._data

    # ---------------- validation ----------------
    def _days(self, start, end, label="period"):
        D = self.data
        if not D.days:
            raise ScopeError("the database has no days yet (crawl not run)")
        out = []
        for name, v in (("start", start), ("end", end)):
            if not isinstance(v, str):
                raise ScopeError(f"{label} {name} must be a date YYYY-MM-DD, got {v!r}")
            try:
                _d(v)
            except ValueError:
                raise ScopeError(f"{label} {name} {v!r} is not a date (YYYY-MM-DD)") from None
            if v < D.days[0] or v > D.days[-1]:
                raise ScopeError(f"we don't have data for {v}: the data covers {D.days[0]} to {D.days[-1]}")
            out.append(v)
        if out[0] > out[1]:
            raise ScopeError(f"{label} start {out[0]} is after its end {out[1]}")
        return [d for d in D.days if out[0] <= d <= out[1]]

    def _brand(self, brand):
        D = self.data
        if brand is None:
            brand = DEFAULT_BRAND
        for b in D.brands:
            if b.lower() == str(brand).strip().lower():
                return b
        raise ScopeError(f"we don't have data for brand {brand!r}. Brands in the data: {', '.join(D.brands)}")

    def _keywords(self, keywords):
        D = self.data
        if keywords is None or keywords == [] or keywords == "":
            return list(D.keywords)
        if isinstance(keywords, str):
            keywords = [keywords]
        out = []
        lookup = {k.lower(): k for k in D.keywords}
        for k in keywords:
            kk = lookup.get(str(k).strip().lower())
            if kk is None:
                raise ScopeError(f"we don't have data for keyword {k!r}. Tracked keywords: {', '.join(D.keywords)}")
            if kk not in out:
                out.append(kk)
        return sorted(out, key=lambda k: (-D.keywords[k], k))

    def _city(self, city):
        D = self.data
        if city is None or city == "":
            return None
        for c in D.cities:
            if c.lower() == str(city).strip().lower():
                return c
        raise ScopeError(f"we don't have data for city {city!r}. Cities in the data: {', '.join(D.cities)}")

    def _store_id(self, s):
        D = self.data
        t = str(s).strip()
        for sid, v in D.stores.items():
            if sid.lower() == t.lower() or (v["name"] or "").lower() == t.lower():
                return sid
        raise ScopeError(
            f"we don't have data for store {s!r}. Stores: "
            + ", ".join(f"{sid} ({v['name']}, {v['city']})" for sid, v in sorted(D.stores.items())))

    def _stores(self, stores, city):
        """-> (canonical store ids, alias notes, excluded aliases, city)"""
        D = self.data
        c = self._city(city)
        notes = []
        if stores is None or stores == [] or stores == "":
            chosen = list(D.canonical)
        else:
            if isinstance(stores, str):
                stores = [stores]
            chosen = []
            for s in stores:
                sid = self._store_id(s)
                can = D.stores[sid]["canonical_store_id"]
                if can != sid:
                    notes.append(
                        f"{sid} ({D.stores[sid]['name']}) returns the same results as {can} "
                        f"({D.stores[can]['name']}) (detected from data); reported once, as {can}.")
                if can not in chosen:
                    chosen.append(can)
        if c is not None:
            in_city = [s for s in chosen if D.stores[s]["city"] == c]
            if not in_city:
                raise ScopeError(f"none of the stores {', '.join(chosen)} is in {c}")
            chosen = in_city
        excluded = [a for a in D.aliased if D.stores[a]["canonical_store_id"] in chosen]
        return sorted(chosen), notes, excluded, c

    @staticmethod
    def _int(n, name, lo=1, hi=50):
        try:
            v = int(n)
        except (TypeError, ValueError):
            raise ScopeError(f"{name} must be an integer") from None
        if not lo <= v <= hi:
            raise ScopeError(f"{name} must be between {lo} and {hi}")
        return v

    # ---------------- core computation ----------------
    def _obs_value(self, key, brand, metric):
        """Value for one measured observation, or None if undefined there."""
        D = self.data
        c = D.cov[key]
        if (c["total"] or 0) == 0 and c["status"] == VALID_EMPTY:
            return None
        org_t, spo_t = D.obs_totals.get(key, (0, 0))
        b = D.obs.get(key, {}).get(brand, (0, 0, 0, None))
        if metric == "organic_share":
            return b[0] / org_t if org_t else None
        if metric == "sponsored_share":
            return b[1] / spo_t if spo_t else None
        if metric == "presence":
            if (c["total"] or 0) == 0 and not (org_t or spo_t):
                return None
            return 1.0 if b[0] > 0 else 0.0
        if metric == "in_stock_rate":
            n = b[0] + b[1]
            return b[2] / n if n else None
        raise ScopeError(f"unknown metric {metric!r}; choose one of {', '.join(METRICS)}")

    def _measured(self, key):
        c = self.data.cov.get(key)
        return bool(c and c["first_screen_ok"])

    def _agg(self, metric, days, stores, keywords, brand):
        """Section 5 aggregation. -> {value, reason, per_keyword{k: {...}}}"""
        memo_key = ("agg", metric, tuple(days), tuple(stores), tuple(keywords), brand)
        D = self.data
        if memo_key in D._memo:
            return D._memo[memo_key]
        per_kw = {}
        num = den = 0.0
        any_measured = False
        for k in keywords:
            vals, measured = [], 0
            for d in days:
                for s in stores:
                    key = (s, k, d)
                    if not self._measured(key):
                        continue
                    measured += 1
                    v = self._obs_value(key, brand, metric)
                    if v is not None:
                        vals.append(v)
            any_measured = any_measured or measured > 0
            kv = _mean(vals)
            per_kw[k] = {"value": kv, "n_values": len(vals), "measured": measured,
                         "expected": len(days) * len(stores)}
            if kv is not None:
                w = D.keywords[k]
                num += w * kv
                den += w
        if den:
            value, reason = num / den, None
        elif not any_measured:
            value, reason = None, "no measured observations in this scope"
        else:
            value, reason = None, {
                "sponsored_share": "no sponsored slots in the measured searches",
                "in_stock_rate": "the brand had no first-screen rows in the measured searches",
            }.get(metric, "no measured searches with results in this scope")
        out = {"value": value, "reason": reason, "per_keyword": per_kw}
        D._memo[memo_key] = out
        return out

    def _coverage(self, days, stores, keywords, list_cells=True):
        D = self.data
        expected = measured = 0
        wnum = wden = 0.0
        not_measured, deep_missing, no_results = [], [], []
        for k in keywords:
            e_k = m_k = 0
            for d in days:
                for s in stores:
                    e_k += 1
                    c = D.cov.get((s, k, d))
                    if c and c["first_screen_ok"]:
                        m_k += 1
                        if c["status"] == PARTIAL:
                            deep_missing.append({"store_id": s, "keyword": k, "day": d, "status": c["status"],
                                                 "reason": c["reason"]})
                        elif c["status"] == VALID_EMPTY:
                            no_results.append({"store_id": s, "keyword": k, "day": d})
                    else:
                        not_measured.append({
                            "store_id": s, "keyword": k, "day": d,
                            "status": c["status"] if c else NOT_COLLECTED,
                            "reason": (c["reason"] if c else "no query_coverage row (quality not run)") or ""})
            expected += e_k
            measured += m_k
            w = D.keywords[k]
            if e_k:
                wnum += w * (m_k / e_k)
                wden += w
        wc = round(wnum / wden, 4) if wden else None
        cov = {"expected_obs": expected, "measured_obs": measured, "weighted_coverage": wc,
               "label": coverage_label(wc), "not_measured_count": len(not_measured),
               "deep_not_measured_count": len(deep_missing), "no_results_count": len(no_results)}
        if list_cells:
            cov["not_measured"] = not_measured[:MAX_LISTED_CELLS]
            cov["deep_not_measured"] = deep_missing[:MAX_LISTED_CELLS]
        return cov, not_measured, deep_missing, no_results

    def _caveats(self, days, stores, keywords, alias_notes, cov_parts):
        D = self.data
        cov, not_measured, deep_missing, no_results = cov_parts
        out = list(alias_notes)
        if cov["label"] != "ok":
            out.append(f"{cov['label']}: {cov['measured_obs']} of {cov['expected_obs']} searches measured "
                       f"(volume-weighted coverage {cov['weighted_coverage']}).")
        groups = {}
        for c in not_measured:
            groups.setdefault((c["day"], c["status"], c["reason"]), []).append(f"{c['store_id']} '{c['keyword']}'")
        for (day, status, reason), cells in sorted(groups.items()):
            shown = ", ".join(cells[:8]) + (f" and {len(cells) - 8} more" if len(cells) > 8 else "")
            out.append(f"{day}: not measured ({status}{': ' + reason if reason else ''}): {shown}.")
        groups = {}
        for c in deep_missing:
            groups.setdefault((c["day"], c["reason"]), []).append(f"{c['store_id']} '{c['keyword']}'")
        for (day, reason), cells in sorted(groups.items()):
            shown = ", ".join(cells[:8]) + (f" and {len(cells) - 8} more" if len(cells) > 8 else "")
            out.append(f"{day}: positions 9+ not measured ({reason}) for {shown}; the first screen is measured.")
        if no_results:
            kws = sorted({c["keyword"] for c in no_results})
            out.append(f"{len(no_results)} measured searches returned no results ({', '.join(kws)}); "
                       f"shares are undefined there and left out of the averages.")
        for d in days:
            t = D.day_trust.get(d)
            if t and t["verdict"] != "trusted":
                out.append(f"{d}: day trust is {t['verdict']}"
                           f"{' (' + t['notes'] + ')' if t.get('notes') else ''}.")
        return out

    def _env(self, op, args, days, stores, keywords, excluded, value, cov, caveats, city=None, extra_sql=()):
        scope = {"days": [days[0], days[-1]] if days else [], "stores": list(stores),
                 "keywords": list(keywords), "excluded_aliases": list(excluded)}
        if city:
            scope["city"] = city
        return {"op": op, "args": args, "scope": scope, "value": add_displays(value), "coverage": add_displays(cov),
                "caveats": caveats, "sql": list(SQL_ALL) + list(extra_sql)}

    def _baseline_days(self, days):
        """Comparison period: a single day -> the previous 7 days (the section 5 'trend');
        a longer period -> the immediately preceding period of equal length. Clipped to the data."""
        D = self.data
        if len(days) == 1:
            start, end = _shift(days[0], -7), _shift(days[0], -1)
            rule = "previous 7 days (D-7..D-1)"
        else:
            n = (_d(days[-1]) - _d(days[0])).days + 1
            start, end = _shift(days[0], -n), _shift(days[0], -1)
            rule = f"previous {n} days"
        base = [d for d in D.days if start <= d <= end]
        return base, rule

    def _metric_block(self, metric, days, base_days, stores, keywords, brand):
        cur = self._agg(metric, days, stores, keywords, brand)
        base = self._agg(metric, base_days, stores, keywords, brand) if base_days else None
        bv = base["value"] if base else None
        block = {"value": _r4(cur["value"]), "reason": cur["reason"], "baseline": _r4(bv),
                 "delta_pp": delta_pp(cur["value"], bv)}
        if block["delta_pp"] is None:
            block["delta_reason"] = ("no comparison period inside the data range" if not base_days
                                     else (cur["reason"] or (base["reason"] if base else None)))
        return block, cur, base

    def _best_position(self, days, stores, keywords, brand):
        D = self.data
        best, unmeasured_deep, measured = None, 0, 0
        for k in keywords:
            for d in days:
                for s in stores:
                    key = (s, k, d)
                    if not self._measured(key):
                        continue
                    c = D.cov[key]
                    if (c["total"] or 0) == 0:
                        continue
                    measured += 1
                    p = D.obs.get(key, {}).get(brand, (0, 0, 0, None))[3]
                    if p is not None and (best is None or p < best):
                        best = p
                    if (p is None or p > FS) and not c["deep_ok"]:
                        unmeasured_deep += 1
        if measured == 0:
            return {"value": None, "display": "—, not measured", "reason": "no measured searches with results"}
        if best is not None and best <= FS:
            return {"value": best, "display": str(best), "reason": None}
        if unmeasured_deep:
            return {"value": None, "display": "> 8 (positions 9+ not measured)",
                    "reason": f"not on the first screen; positions 9+ not measured in {unmeasured_deep} searches"}
        if best is not None:
            return {"value": best, "display": str(best), "reason": "not on the first screen"}
        return {"value": None, "display": "not in results", "reason": "no organic listing at any measured position"}

    # ======================= public ops =======================
    def list_scope(self):
        D = self.data
        stores = [{"store_id": s, "name": v["name"], "city": v["city"],
                   "canonical_store_id": v["canonical_store_id"], "aliased": v["canonical_store_id"] != s}
                  for s, v in sorted(D.stores.items())]
        latest = D.latest_day
        periods = {}
        if latest:
            first = D.days[0]
            clip = lambda a: max(a, first)  # noqa: E731
            periods = {
                "latest": [latest, latest],
                "this_week": [clip(_shift(latest, -6)), latest],
                "last_week": [clip(_shift(latest, -13)), clip(_shift(latest, -7))],
                "trend_baseline": [clip(_shift(latest, -7)), clip(_shift(latest, -1))],
                "all": [first, D.days[-1]],
            }
        value = {
            "stores": stores, "cities": D.cities,
            "keywords": [{"keyword": k, "monthly_searches": w} for k, w in D.keywords.items()],
            "brands": D.brands, "default_brand": DEFAULT_BRAND if DEFAULT_BRAND in D.brands else None,
            "days": {"first": D.days[0] if D.days else None, "last": D.days[-1] if D.days else None,
                     "latest_data_day": latest, "count": len(D.days)},
            "periods": periods, "metrics": METRIC_DEFINITIONS,
        }
        days = D.days
        cov_parts = self._coverage(days, D.canonical, list(D.keywords), list_cells=False) if days else None
        cov = cov_parts[0] if cov_parts else {"expected_obs": 0, "measured_obs": 0, "weighted_coverage": None}
        return self._env("list_scope", {}, days, D.canonical, list(D.keywords), D.aliased, value, cov, [],
                         extra_sql=[])

    def visibility(self, start, end, keywords=None, stores=None, city=None, brand=DEFAULT_BRAND):
        days = self._days(start, end)
        st, notes, excl, c = self._stores(stores, city)
        kws = self._keywords(keywords)
        br = self._brand(brand)
        base_days, rule = self._baseline_days(days)
        D = self.data
        value = {"brand": br, "period": {"start": days[0], "end": days[-1], "days": len(days)},
                 "comparison": {"start": base_days[0] if base_days else None,
                                "end": base_days[-1] if base_days else None, "rule": rule}}
        cur_all, base_all = {}, {}
        for m in METRICS:
            value[m], cur_all[m], base_all[m] = self._metric_block(m, days, base_days, st, kws, br)
        value["best_organic_position"] = self._best_position(days, st, kws, br)
        tot_w = sum(D.keywords[k] for k in kws)
        rows = []
        for k in kws:
            cov_k = self._coverage(days, st, [k])
            row = {"keyword": k, "monthly_searches": D.keywords[k], "weight": round(D.keywords[k] / tot_w, 4)}
            for m in METRICS:
                v = cur_all[m]["per_keyword"][k]["value"]
                b = base_all[m]["per_keyword"][k]["value"] if base_all[m] else None
                row[m] = {"value": _r4(v), "baseline": _r4(b), "delta_pp": delta_pp(v, b)}
                if v is None:
                    row[m]["reason"] = ("not measured" if cur_all[m]["per_keyword"][k]["measured"] == 0
                                        else "undefined in the measured searches")
            row["best_organic_position"] = self._best_position(days, st, [k], br)
            row["coverage"] = {x: cov_k[0][x] for x in ("expected_obs", "measured_obs", "weighted_coverage",
                                                         "label", "not_measured_count")}
            row["coverage"]["not_measured"] = cov_k[0]["not_measured"]
            rows.append(row)
        value["by_keyword"] = rows
        cov_parts = self._coverage(days, st, kws)
        args = {"start": start, "end": end, "keywords": keywords, "stores": st if stores else None, "city": c,
                "brand": br}
        return self._env("visibility", args, days, st, kws, excl, value, cov_parts[0],
                         self._caveats(days, st, kws, notes, cov_parts), c)

    def _group_metrics(self, days_a, days_b, stores, kws, brand):
        out = {}
        for m in METRICS:
            a = self._agg(m, days_a, stores, kws, brand)
            b = self._agg(m, days_b, stores, kws, brand)
            out[m] = {"a": _r4(a["value"]), "b": _r4(b["value"]), "delta_pp": delta_pp(a["value"], b["value"])}
            if a["value"] is None or b["value"] is None:
                out[m]["reason"] = a["reason"] or b["reason"]
        ca = self._coverage(days_a, stores, kws)[0]
        cb = self._coverage(days_b, stores, kws)[0]
        keep = ("expected_obs", "measured_obs", "weighted_coverage", "label", "not_measured_count", "not_measured")
        out["coverage_a"] = {k: ca[k] for k in keep}
        out["coverage_b"] = {k: cb[k] for k in keep}
        return out

    def _groups(self, by, stores, kws):
        D = self.data
        if by is None or by == "":
            return [("all", {"label": "all"}, stores, kws)]
        if by == "keyword":
            return [(k, {"keyword": k, "monthly_searches": D.keywords[k]}, stores, [k]) for k in kws]
        if by == "store":
            return [(s, {"store_id": s, "name": D.stores[s]["name"], "city": D.stores[s]["city"]}, [s], kws)
                    for s in stores]
        if by == "city":
            out = []
            for c in D.cities:
                ss = [s for s in stores if D.stores[s]["city"] == c]
                if ss:
                    out.append((c, {"city": c}, ss, kws))
            return out
        if by == "keyword_store":
            return [(f"{k}|{s}", {"keyword": k, "monthly_searches": D.keywords[k], "store_id": s,
                                  "name": D.stores[s]["name"], "city": D.stores[s]["city"]}, [s], [k])
                    for k in kws for s in stores]
        if by == "keyword_city":
            out = []
            for k in kws:
                for c in D.cities:
                    ss = [s for s in stores if D.stores[s]["city"] == c]
                    if ss:
                        out.append((f"{k}|{c}", {"keyword": k, "monthly_searches": D.keywords[k], "city": c},
                                    ss, [k]))
            return out
        raise ScopeError(f"unknown grouping by={by!r}")

    def _two_periods(self, a_start, a_end, b_start, b_end):
        da = self._days(a_start, a_end, "period A")
        db = self._days(b_start, b_end, "period B")
        return da, db

    def compare_periods(self, a_start, a_end, b_start, b_end, by="keyword", brand=DEFAULT_BRAND):
        """a = the period of interest, b = the baseline; delta_pp = a - b."""
        if by not in (None, "", "keyword", "store", "city"):
            raise ScopeError("by must be one of keyword, store, city, or null")
        da, db = self._two_periods(a_start, a_end, b_start, b_end)
        br = self._brand(brand)
        st, notes, excl, _ = self._stores(None, None)
        kws = self._keywords(None)
        groups = []
        for _, label, ss, kk in self._groups(by, st, kws):
            g = dict(label)
            g.update(self._group_metrics(da, db, ss, kk, br))
            groups.append(g)
        value = {"brand": br, "a": {"start": da[0], "end": da[-1]}, "b": {"start": db[0], "end": db[-1]},
                 "delta_rule": "delta_pp = A - B, in percentage points", "by": by or None, "groups": groups}
        alld = sorted(set(da) | set(db))
        cov_parts = self._coverage(alld, st, kws)
        args = {"a_start": a_start, "a_end": a_end, "b_start": b_start, "b_end": b_end, "by": by, "brand": br}
        return self._env("compare_periods", args, alld, st, kws, excl, value, cov_parts[0],
                         self._caveats(alld, st, kws, notes, cov_parts))

    def top_changes(self, a_start, a_end, b_start, b_end, by="keyword", n=5, brand=DEFAULT_BRAND,
                    _city=None):
        """Largest volume-weighted organic-share changes, A vs B (delta = A - B)."""
        if by not in ("keyword", "store", "keyword_store", "keyword_city"):
            raise ScopeError("by must be one of keyword, store, keyword_store")
        n = self._int(n, "n")
        da, db = self._two_periods(a_start, a_end, b_start, b_end)
        br = self._brand(brand)
        st, notes, excl, c = self._stores(None, _city)
        kws = self._keywords(None)
        D = self.data
        tot_w = sum(D.keywords[k] for k in kws)
        groups = self._groups(by, st, kws)
        rows = []
        for _, label, ss, kk in groups:
            g = dict(label)
            g.update(self._group_metrics(da, db, ss, kk, br))
            d = g["organic_share"]["delta_pp"]
            if by == "store":
                wf = 1.0 / len(st)
            elif by in ("keyword_store",):
                wf = D.keywords[kk[0]] / tot_w / len(st)
            elif by == "keyword_city":
                wf = D.keywords[kk[0]] / tot_w * len(ss) / len(st)
            else:
                wf = D.keywords[kk[0]] / tot_w
            g["weight_fraction"] = round(wf, 4)
            g["weighted_impact_pp"] = None if d is None else round(d * wf, 3)
            rows.append(g)
        ranked = [r for r in rows if r["weighted_impact_pp"] is not None]
        drops = sorted([r for r in ranked if r["organic_share"]["delta_pp"] < 0],
                       key=lambda r: (r["weighted_impact_pp"], r["organic_share"]["delta_pp"]))[:n]
        gains = sorted([r for r in ranked if r["organic_share"]["delta_pp"] > 0],
                       key=lambda r: (-r["weighted_impact_pp"], -r["organic_share"]["delta_pp"]))[:n]
        unmeasured = [r for r in rows if r["weighted_impact_pp"] is None]
        value = {"brand": br, "a": {"start": da[0], "end": da[-1]}, "b": {"start": db[0], "end": db[-1]},
                 "by": by, "ranked_by": "organic_share delta_pp x the group's share of search volume "
                                         "(weighted_impact_pp); delta_pp = A - B",
                 "drops": drops, "gains": gains,
                 "not_comparable": [{k: v for k, v in r.items() if k in ("keyword", "store_id", "city", "name")}
                                    | {"reason": r["organic_share"].get("reason")} for r in unmeasured]}
        alld = sorted(set(da) | set(db))
        cov_parts = self._coverage(alld, st, kws)
        args = {"a_start": a_start, "a_end": a_end, "b_start": b_start, "b_end": b_end, "by": by, "n": n,
                "brand": br}
        return self._env("top_changes", args, alld, st, kws, excl, value, cov_parts[0],
                         self._caveats(alld, st, kws, notes, cov_parts), c)

    def _daily_values(self, metric, days, stores, kws, brand):
        return {d: self._agg(metric, [d], stores, kws, brand)["value"] for d in days}

    def _since(self, metric, brand, days, base_days, stores, kws):
        """Section 5 'competitor since': first day of the trailing run (ending at the period end) of days
        whose daily share exceeds the brand's maximum daily share in the comparison period.
        Days with no measured value are skipped (they neither break nor extend the run)."""
        if not base_days:
            return {"since": None, "reason": "no comparison period"}
        base = [v for v in self._daily_values(metric, base_days, stores, kws, brand).values() if v is not None]
        if not base:
            return {"since": None, "reason": "brand has no measured share in the comparison period"}
        mx = max(base)
        cur = self._daily_values(metric, days, stores, kws, brand)
        run = []
        for d in reversed(days):
            v = cur[d]
            if v is None:
                continue
            if v > mx:
                run.append(d)
            else:
                break
        if not run:
            return {"since": None, "comparison_max": _r4(mx),
                    "reason": "the latest day's share does not exceed the comparison-period maximum"}
        since = run[-1]
        return {"since": since, "run_days": len(run), "comparison_max": _r4(mx),
                "run_reaches_period_start": since == days[0],
                "rule": "first day of the trailing run of days whose daily share exceeds the maximum daily "
                        "share in the comparison period (heuristic)"}

    def competitors(self, start, end, keywords=None, stores=None, city=None, kind="organic", n=5):
        if kind not in SHARE_KINDS:
            raise ScopeError("kind must be 'organic' or 'sponsored'")
        n = self._int(n, "n")
        metric = SHARE_KINDS[kind]
        days = self._days(start, end)
        st, notes, excl, c = self._stores(stores, city)
        kws = self._keywords(keywords)
        base_days, rule = self._baseline_days(days)
        D = self.data
        brands = []
        for b in D.brands:
            block, _, _ = self._metric_block(metric, days, base_days, st, kws, b)
            row = {"brand": b, "is_default_brand": b == DEFAULT_BRAND, **block}
            if block["delta_pp"] is not None and block["delta_pp"] > 0:
                row["since"] = self._since(metric, b, days, base_days, st, kws)
            brands.append(row)
        ranked = sorted(brands, key=lambda r: (r["value"] is None, -(r["value"] or 0), r["brand"]))
        gainers = sorted([r for r in brands if (r["delta_pp"] or 0) > 0], key=lambda r: -r["delta_pp"])
        losers = sorted([r for r in brands if (r["delta_pp"] or 0) < 0], key=lambda r: r["delta_pp"])
        value = {"kind": kind, "metric": metric, "period": {"start": days[0], "end": days[-1]},
                 "comparison": {"start": base_days[0] if base_days else None,
                                "end": base_days[-1] if base_days else None, "rule": rule},
                 "brands": ranked[:n], "gainers": gainers[:n], "losers": losers[:n],
                 "top_gainer": gainers[0]["brand"] if gainers else None,
                 "shares_note": "shares of the first-screen slots of this kind; all brands sum to about 1 "
                                "per search"}
        cov_parts = self._coverage(days, st, kws)
        args = {"start": start, "end": end, "keywords": keywords, "stores": st if stores else None, "city": c,
                "kind": kind, "n": n}
        return self._env("competitors", args, days, st, kws, excl, value, cov_parts[0],
                         self._caveats(days, st, kws, notes, cov_parts), c)

    def slot_changes(self, keyword, a_start, a_end, b_start, b_end, store=None, city=None):
        """Which brands gained/lost first-screen slots for one keyword, A vs B (delta = A - B)."""
        kws = self._keywords([keyword])
        da, db = self._two_periods(a_start, a_end, b_start, b_end)
        st, notes, excl, c = self._stores([store] if store else None, city)
        D = self.data

        def slots(days, b):
            tot = n = 0
            for d in days:
                for s in st:
                    key = (s, kws[0], d)
                    if self._measured(key) and (D.cov[key]["total"] or 0) > 0:
                        n += 1
                        tot += D.obs.get(key, {}).get(b, (0, 0, 0, None))[0]
            return tot / n if n else None

        out = {"organic": [], "sponsored": []}
        for kind, metric in SHARE_KINDS.items():
            for b in D.brands:
                a = self._agg(metric, da, st, kws, b)["value"]
                bb = self._agg(metric, db, st, kws, b)["value"]
                row = {"brand": b, "is_default_brand": b == DEFAULT_BRAND, "a": _r4(a), "b": _r4(bb),
                       "delta_pp": delta_pp(a, bb)}
                if kind == "organic":
                    sa, sb = slots(da, b), slots(db, b)
                    row["organic_slots_per_search_a"] = None if sa is None else round(sa, 2)
                    row["organic_slots_per_search_b"] = None if sb is None else round(sb, 2)
                if row["delta_pp"] is not None and row["delta_pp"] > 0:
                    row["since"] = self._since(metric, b, da, db, st, kws)
                out[kind].append(row)
            out[kind].sort(key=lambda r: (r["delta_pp"] is None, -(r["delta_pp"] or 0), r["brand"]))
        top = lambda rows: next((r["brand"] for r in rows if (r["delta_pp"] or 0) > 0), None)  # noqa: E731
        value = {"keyword": kws[0], "a": {"start": da[0], "end": da[-1]}, "b": {"start": db[0], "end": db[-1]},
                 "delta_rule": "delta_pp = A - B, in percentage points", **out,
                 "top_gainer_organic": top(out["organic"]), "top_gainer_sponsored": top(out["sponsored"])}
        alld = sorted(set(da) | set(db))
        cov_parts = self._coverage(alld, st, kws)
        args = {"keyword": keyword, "a_start": a_start, "a_end": a_end, "b_start": b_start, "b_end": b_end,
                "store": st[0] if store else None, "city": c}
        return self._env("slot_changes", args, alld, st, kws, excl, value, cov_parts[0],
                         self._caveats(alld, st, kws, notes, cov_parts), c)

    def stock_issues(self, start, end, stores=None, brand=DEFAULT_BRAND):
        """Section 5 persistent stock-out rule. The streak is counted back from `end` (the anchor) over the
        days the product was observed at that store; it may begin before `start`."""
        days = self._days(start, end)
        st, notes, excl, c = self._stores(stores, None)
        br = self._brand(brand) if brand not in (None, "", "all", "any") else None
        D = self.data
        anchor = days[-1]
        issues = []
        for (pid, s), by_day in D.listings.items():
            if s not in st:
                continue
            meta = D.products.get(pid, {})
            if br and meta.get("brand") != br:
                continue
            observed = sorted(d for d in by_day if d <= anchor)
            if not observed or observed[-1] != anchor:
                continue
            streak = []
            for d in reversed(observed):
                if all(f == 0 for f in by_day[d]):
                    streak.append(d)
                else:
                    break
            # D-49: an alert is an action for the brand manager, so only the default brand's products get one. A
            # competitor's stock-out of >= 3 days is "watch", flagged as context (thresholds unchanged).
            competitor = meta.get("brand") != DEFAULT_BRAND
            if len(streak) >= STOCKOUT_ALERT_DAYS:
                level = "watch" if competitor else "alert"
            elif len(streak) == STOCKOUT_WATCH_DAYS:
                level = "watch"
            else:
                continue
            kw = sorted(set().union(*(D.listing_keywords.get(((pid, s), d), set()) for d in streak)))
            item = {"level": level, "product_id": pid, "title": meta.get("title"), "brand": meta.get("brand"),
                    "store_id": s, "store_name": D.stores[s]["name"], "city": D.stores[s]["city"],
                    "since": streak[-1], "last_observed": anchor, "streak_observed_days": len(streak),
                    "keywords": kw, "competitor": competitor}
            if competitor:
                item["note"] = "possibly noise; competitor stock is context, not an action"
            issues.append(item)
        issues.sort(key=lambda i: (i["level"] != "alert", -i["streak_observed_days"], i["store_id"], i["product_id"]))
        value = {"brand": br or "all brands", "anchor_day": anchor,
                 "rule": f"out of stock in all its listings on each of >= {STOCKOUT_ALERT_DAYS} consecutive observed "
                         f"days ending on {anchor} -> alert; exactly {STOCKOUT_WATCH_DAYS} -> watch. Days the "
                         f"product was not observed at the store are skipped.",
                 "alerts": [i for i in issues if i["level"] == "alert"],
                 "watch": [i for i in issues if i["level"] == "watch"],
                 "alert_count": sum(i["level"] == "alert" for i in issues),
                 "watch_count": sum(i["level"] == "watch" for i in issues)}
        kws = list(D.keywords)
        cov_parts = self._coverage(days, st, kws)
        args = {"start": start, "end": end, "stores": st if stores else None, "brand": br}
        return self._env("stock_issues", args, days, st, kws, excl, value, cov_parts[0],
                         self._caveats(days, st, kws, notes, cov_parts), extra_sql=[SQL_LISTINGS])

    def daily_series(self, start, end, metric="organic_share", keywords=None, stores=None, city=None,
                     brand=DEFAULT_BRAND):
        if metric not in METRICS:
            raise ScopeError(f"metric must be one of {', '.join(METRICS)}")
        days = self._days(start, end)
        st, notes, excl, c = self._stores(stores, city)
        kws = self._keywords(keywords)
        br = self._brand(brand)
        D = self.data
        points = []
        for d in days:
            a = self._agg(metric, [d], st, kws, br)
            cv = self._coverage([d], st, kws, list_cells=False)[0]
            p = {"day": d, "value": _r4(a["value"]),
                 "coverage": {x: cv[x] for x in ("expected_obs", "measured_obs", "weighted_coverage", "label")},
                 "day_trust": (D.day_trust.get(d) or {}).get("verdict")}
            if a["value"] is None:
                p["reason"] = a["reason"]
            points.append(p)
        last = days[-1]
        prev = [x for x in D.days if _shift(last, -7) <= x <= _shift(last, -1)]
        prev_v = self._agg(metric, prev, st, kws, br)["value"] if prev else None
        last_v = self._agg(metric, [last], st, kws, br)["value"]
        value = {"metric": metric, "brand": br, "points": points,
                 "latest": {"day": last, "value": _r4(last_v),
                            "previous_7_days": {"start": prev[0] if prev else None, "end": prev[-1] if prev else None,
                                                "value": _r4(prev_v)},
                            "delta_pp": delta_pp(last_v, prev_v),
                            "direction": (None if delta_pp(last_v, prev_v) is None else
                                          "up" if delta_pp(last_v, prev_v) >= 0.05 else
                                          "down" if delta_pp(last_v, prev_v) <= -0.05 else "flat")},
                 "first_to_last_delta_pp": delta_pp(last_v, self._agg(metric, [days[0]], st, kws, br)["value"])}
        cov_parts = self._coverage(days, st, kws)
        args = {"start": start, "end": end, "metric": metric, "keywords": keywords,
                "stores": st if stores else None, "city": c, "brand": br}
        return self._env("daily_series", args, days, st, kws, excl, value, cov_parts[0],
                         self._caveats(days, st, kws, notes, cov_parts), c)

    def coverage(self, start, end):
        days = self._days(start, end)
        D = self.data
        st = D.canonical
        kws = list(D.keywords)
        cov_parts = self._coverage(days, st, kws)
        cov, not_measured, deep_missing, no_results = cov_parts
        per_day = []
        for d in days:
            counts = {}
            for s in st:
                for k in kws:
                    cc = D.cov.get((s, k, d))
                    stt = cc["status"] if cc else NOT_COLLECTED
                    counts[stt] = counts.get(stt, 0) + 1
            t = D.day_trust.get(d) or {}
            per_day.append({"day": d, "verdict": t.get("verdict"),
                            "first_screen_coverage": t.get("first_screen_coverage"),
                            "deep_coverage": t.get("deep_coverage"), "notes": t.get("notes"),
                            "status_counts": counts})
        aliases = [{"store_id": a, "name": D.stores[a]["name"], "canonical_store_id": D.stores[a]["canonical_store_id"],
                    "evidence": D.stores[a]["evidence"]} for a in D.aliased]
        value = {"days": per_day, "not_measured": not_measured, "deep_not_measured": deep_missing,
                 "no_results_count": len(no_results), "aliases": aliases,
                 "checks": [ch for ch in D.checks][:50],
                 "verdict_counts": {v: sum(1 for p in per_day if p["verdict"] == v)
                                    for v in ("trusted", "degraded", "untrusted")}}
        return self._env("coverage", {"start": start, "end": end}, days, st, kws, D.aliased, value, cov,
                         self._caveats(days, st, kws, [], cov_parts), extra_sql=[SQL_CHECKS])
