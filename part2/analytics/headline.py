"""Rule-based headline message (docs/INTERFACES.md section 5 "Headline message"). No LLM.

The largest volume-weighted change in organic first-screen share between the
last 7 days and the 7 before, at keyword x city level. It names the keyword and
city, the stores that moved most, the brand that gained the most of those slots,
and any `alert` stock-out in the same scope. If coverage is < 0.8, the message
starts with the coverage warning.
"""
from __future__ import annotations

from part2.analytics.ops import COVERAGE_OK, DEFAULT_BRAND, Ops, _shift


def pct(x, dp=1):
    return "—" if x is None else f"{x * 100:.{dp}f}%"


def pp(x, dp=1):
    if x is None:
        return "—"
    return f"{'+' if x > 0 else '−' if x < 0 else '±'}{abs(x):.{dp}f} pp"


def periods_for(ops: Ops, day: str):
    """A = day-6..day, B = day-13..day-7, both clipped to the data. B may be empty."""
    days = ops.data.days
    a = [d for d in days if _shift(day, -6) <= d <= day]
    b = [d for d in days if _shift(day, -13) <= d <= _shift(day, -7)]
    return a, b


def headline(ops: Ops, day: str | None = None) -> dict:
    D = ops.data
    day = day or D.latest_day
    a, b = periods_for(ops, day)
    brand = DEFAULT_BRAND
    if not b:
        return {"message": f"Not enough history before {a[0]} to compare two 7-day periods.",
                "day": day, "a": a and [a[0], a[-1]], "b": None, "envelopes": []}
    tc = ops.top_changes(a[0], a[-1], b[0], b[-1], by="keyword_city", n=1)
    cands = tc["value"]["drops"][:1] + tc["value"]["gains"][:1]
    if not cands:
        return {"message": f"No measurable change in {brand}'s organic first-screen share between "
                           f"{b[0]}–{b[-1]} and {a[0]}–{a[-1]}.",
                "day": day, "a": [a[0], a[-1]], "b": [b[0], b[-1]], "envelopes": [tc]}
    top = max(cands, key=lambda r: abs(r["weighted_impact_pp"]))
    k, city = top["keyword"], top["city"]
    org = top["organic_share"]
    fell = org["delta_pp"] < 0
    vis = ops.visibility(a[0], a[-1], keywords=[k], city=city, brand=brand)
    cov = vis["coverage"]
    sc = ops.slot_changes(k, a[0], a[-1], b[0], b[-1], city=city)
    envs = [tc, vis, sc]

    parts = []
    if cov["weighted_coverage"] is None or cov["weighted_coverage"] < COVERAGE_OK:
        parts.append(f"Coverage warning: only {cov['measured_obs']} of {cov['expected_obs']} searches measured "
                     f"for this scope.")
    lead = (f"{brand}'s organic first-screen share on “{k}” in {city} {'fell' if fell else 'rose'} "
            f"{abs(org['delta_pp']):.1f} pp to {pct(org['a'])} in the 7 days to {a[-1]}.")
    if parts:                       # the coverage warning leads the lead
        lead = parts.pop() + " " + lead
    parts.append(f"{a[0]} to {a[-1]} vs {b[0]} to {b[-1]}; the largest volume-weighted change of any keyword "
                 f"and city.")

    # which stores moved most in that keyword x city
    store_moves = []
    for s in vis["scope"]["stores"]:
        v = ops.visibility(a[0], a[-1], keywords=[k], stores=[s], brand=brand)
        dlt = v["value"]["organic_share"]["delta_pp"]
        if dlt is not None:
            store_moves.append((dlt, s, D.stores[s]["name"]))
    store_moves.sort(reverse=not fell)
    movers = [m for m in store_moves if (m[0] < 0 if fell else m[0] > 0)][:2]
    if movers:
        parts.append("Most of it in " + ", ".join(f"{n} ({s}, {pp(d)})" for d, s, n in movers) + ".")

    # who took (or gave up) the slots
    def best(rows, sign):
        rows = [r for r in rows if not r["is_default_brand"] and r["delta_pp"] is not None
                and (r["delta_pp"] > 0 if sign > 0 else r["delta_pp"] < 0)]
        return max(rows, key=lambda r: sign * r["delta_pp"]) if rows else None

    sign = 1 if fell else -1
    og = best(sc["value"]["organic"], sign)
    sg = best(sc["value"]["sponsored"], sign)
    if fell:
        bits = []
        if og:
            bits.append(f"{og['brand']} gained the most organic share there ({pp(og['delta_pp'])})")
        if sg:
            since = (sg.get("since") or {}).get("since")
            bits.append(f"{sg['brand']} gained the most sponsored share ({pp(sg['delta_pp'])}"
                        + (f", above its earlier maximum every day since {since}" if since else "") + ")")
        if bits:
            parts.append("; ".join(bits) + ".")
    elif og:
        parts.append(f"{og['brand']} lost the most organic share there ({pp(og['delta_pp'])}).")

    # stock alerts in the same scope
    city_stores = vis["scope"]["stores"]
    st = ops.stock_issues(a[0], a[-1], stores=city_stores, brand=brand)
    envs.append(st)
    alerts = [i for i in st["value"]["alerts"] if k in i["keywords"]]
    if alerts:
        by_prod = {}
        for i in alerts:
            by_prod.setdefault((i["product_id"], i["title"]), []).append(i)
        for (pid, title), items in by_prod.items():
            parts.append(f"Stock alert: {title} ({pid}) out of stock at "
                         + ", ".join(f"{i['store_name']} ({i['store_id']})" for i in items)
                         + f" since {min(i['since'] for i in items)} — check stock before blaming competition.")
    if cov["not_measured_count"]:
        parts.append(f"Not measured in this scope: {cov['not_measured_count']} searches (see coverage).")
    detail = " ".join(parts)
    return {"message": lead + " " + detail, "lead": lead, "detail": detail, "day": day, "a": [a[0], a[-1]], "b": [b[0], b[-1]],
            "keyword": k, "city": city, "organic_delta_pp": org["delta_pp"], "coverage": cov,
            "envelopes": envs}
