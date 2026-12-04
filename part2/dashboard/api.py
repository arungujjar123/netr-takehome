"""JSON payloads for the dashboard (docs/INTERFACES.md section 7). Pure functions over Ops,
so they can be tested without a socket. Every payload carries the op envelopes it was built from."""
from __future__ import annotations

from part2.analytics.headline import headline, periods_for
from part2.analytics.ops import DEFAULT_BRAND, METRICS, Ops, ScopeError, _shift


def _day(ops: Ops, day: str | None) -> str:
    D = ops.data
    if not day:
        if not D.latest_day:
            raise ScopeError("no data yet: run the crawler and the quality step first")
        return D.latest_day
    ops._days(day, day)          # validates (ScopeError if outside the data)
    return day


def _cov(c):
    return {k: c.get(k) for k in ("expected_obs", "measured_obs", "weighted_coverage", "label",
                                  "not_measured_count", "not_measured", "deep_not_measured_count",
                                  "no_results_count") if k in c}


def summary(ops: Ops, day=None):
    day = _day(ops, day)
    vis = ops.visibility(day, day)
    first = ops.data.days[0]
    series = {m: ops.daily_series(max(first, _shift(day, -13)), day, metric=m) for m in
              ("organic_share", "sponsored_share")}
    kpis = {}
    for m in ("organic_share", "sponsored_share", "presence", "in_stock_rate"):
        kpis[m] = dict(vis["value"][m])
    trust = ops.data.day_trust.get(day) or {}
    h = headline(ops, day)
    return {"day": day, "brand": DEFAULT_BRAND, "comparison": vis["value"]["comparison"], "kpis": kpis,
            "best_organic_position": vis["value"]["best_organic_position"],
            "coverage": _cov(vis["coverage"]), "caveats": vis["caveats"],
            "day_trust": {"verdict": trust.get("verdict"), "notes": trust.get("notes"),
                          "first_screen_coverage": trust.get("first_screen_coverage"),
                          "deep_coverage": trust.get("deep_coverage")},
            "headline": {k: v for k, v in h.items() if k != "envelopes"},
            "series": {m: [{"day": p["day"], "value": p["value"], "coverage": p["coverage"]}
                           for p in s["value"]["points"]] for m, s in series.items()},
            "envelopes": [vis] + h["envelopes"]}


def keywords(ops: Ops, day=None):
    day = _day(ops, day)
    vis = ops.visibility(day, day)
    return {"day": day, "comparison": vis["value"]["comparison"], "rows": vis["value"]["by_keyword"],
            "coverage": _cov(vis["coverage"]), "caveats": vis["caveats"], "envelopes": [vis]}


def stores(ops: Ops, day=None):
    day = _day(ops, day)
    D = ops.data
    rows, envs = [], []
    for s in D.canonical:
        v = ops.visibility(day, day, stores=[s])
        envs.append(v)
        val = v["value"]
        rows.append({"store_id": s, "name": D.stores[s]["name"], "city": D.stores[s]["city"],
                     "aliases": [a for a in D.aliased if D.stores[a]["canonical_store_id"] == s],
                     **{m: val[m] for m in METRICS},
                     "best_organic_position": val["best_organic_position"], "coverage": _cov(v["coverage"])})
    comparison = envs[0]["value"]["comparison"] if envs else None
    return {"day": day, "comparison": comparison, "rows": rows,
            "aliases": [{"store_id": a, "name": D.stores[a]["name"],
                         "canonical_store_id": D.stores[a]["canonical_store_id"]} for a in D.aliased],
            "envelopes": envs}


def stock(ops: Ops, day=None):
    day = _day(ops, day)
    a, _ = periods_for(ops, day)
    env = ops.stock_issues(a[0], day)
    return {"day": day, "value": env["value"], "coverage": _cov(env["coverage"]), "envelopes": [env]}


def competitors(ops: Ops, day=None):
    day = _day(ops, day)
    a, b = periods_for(ops, day)
    D = ops.data
    out = {"day": day, "period": [a[0], a[-1]], "kinds": {}, "envelopes": []}
    for kind in ("organic", "sponsored"):
        env = ops.competitors(a[0], a[-1], kind=kind, n=len(D.brands))
        out["envelopes"].append(env)
        gainers = [g for g in env["value"]["gainers"] if not g["is_default_brand"]]
        where = []
        if gainers and b:
            g = gainers[0]["brand"]
            for k in D.keywords:
                for c in D.cities:
                    e = ops.competitors(a[0], a[-1], keywords=[k], city=c, kind=kind, n=len(D.brands))
                    row = next((r for r in e["value"]["brands"] if r["brand"] == g), None)
                    if row and row["delta_pp"] is not None and row["delta_pp"] > 0:
                        where.append({"keyword": k, "city": c, "value": row["value"], "baseline": row["baseline"],
                                      "delta_pp": row["delta_pp"], "since": (row.get("since") or {}).get("since"),
                                      "coverage": _cov(e["coverage"])})
            where.sort(key=lambda w: -w["delta_pp"])
        out["kinds"][kind] = {"brands": env["value"]["brands"], "comparison": env["value"]["comparison"],
                              "top_gainer": gainers[0]["brand"] if gainers else None,
                              "top_gainer_where": where[:5], "coverage": _cov(env["coverage"])}
    return out


def coverage(ops: Ops):
    D = ops.data
    env = ops.coverage(D.days[0], D.days[-1])
    return {"value": env["value"], "coverage": _cov(env["coverage"]), "caveats": env["caveats"], "envelopes": [env]}


def series(ops: Ops, metric="organic_share", keyword=None, city=None, store=None):
    D = ops.data
    return ops.daily_series(D.days[0], D.days[-1], metric=metric or "organic_share",
                            keywords=[keyword] if keyword else None, stores=[store] if store else None,
                            city=city or None)
