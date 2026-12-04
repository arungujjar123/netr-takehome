"""Independent SQL for expected values (C-04 evals and the C-01 metric tests).

This module re-implements the INTERFACES section 5 definitions directly in SQL. It does NOT import or call
part2.analytics; agreement between the two is the evidence that the ops compute what the contract says.
It also finds the scenario subjects (aliased store, partial day, gaining brand/keyword, stock-out) at run
time, so nothing about the supplied scenario is hardcoded (INTERFACES section 9, D-25).
"""
from __future__ import annotations

import datetime as dt
import sqlite3

FS = 8   # first screen = positions 1-8 (BACKGROUND.md)

CANON = """canon AS (
  SELECT s.store_id, s.city FROM stores s LEFT JOIN store_aliases a ON a.store_id = s.store_id
  WHERE COALESCE(a.canonical_store_id, s.store_id) = s.store_id)"""

METRIC_EXPR = {
    "organic_share": "CASE WHEN org_all > 0 THEN 1.0 * org_b / org_all END",
    "sponsored_share": "CASE WHEN spo_all > 0 THEN 1.0 * spo_b / spo_all END",
    "presence": "CASE WHEN total > 0 THEN (CASE WHEN org_b > 0 THEN 1.0 ELSE 0.0 END) END",
    "in_stock_rate": "CASE WHEN org_b + spo_b > 0 THEN 1.0 * instock_b / (org_b + spo_b) END",
}


def connect(path) -> sqlite3.Connection:
    from pathlib import Path
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    return conn


def _in(col, values, params):
    if not values:
        return ""
    params.extend(values)
    return f" AND {col} IN ({','.join('?' * len(values))})"


def _scope_filters(params, start, end, keywords, stores, city):
    params.extend([start, end])
    f = " AND q.day BETWEEN ? AND ?"
    f += _in("q.keyword", keywords, params)
    f += _in("q.store_id", stores, params)
    if city:
        params.append(city)
        f += " AND c.city = ?"
    return f


def metric(conn, metric_name, start, end, brand="Peakfuel", keywords=None, stores=None, city=None):
    """Volume-weighted metric over a scope, per section 5. None if nothing is defined."""
    params = [brand, brand, brand, brand]
    filters = _scope_filters(params, start, end, keywords, stores, city)
    sql = f"""
    WITH {CANON},
    obs AS (SELECT q.store_id, q.keyword, q.day, q.total FROM query_coverage q JOIN canon c ON c.store_id = q.store_id
            WHERE q.first_screen_ok = 1 {{filters}}),
    per_obs AS (
      SELECT o.keyword, o.total,
        COALESCE(SUM(CASE WHEN r.sponsored = 0 AND r.position <= {FS} THEN 1 END), 0) AS org_all,
        COALESCE(SUM(CASE WHEN r.sponsored = 0 AND r.position <= {FS} AND r.brand = ? THEN 1 END), 0) AS org_b,
        COALESCE(SUM(CASE WHEN r.sponsored = 1 AND r.position <= {FS} THEN 1 END), 0) AS spo_all,
        COALESCE(SUM(CASE WHEN r.sponsored = 1 AND r.position <= {FS} AND r.brand = ? THEN 1 END), 0) AS spo_b,
        COALESCE(SUM(CASE WHEN r.position <= {FS} AND r.in_stock = 1 AND r.brand = ? THEN 1 END), 0) AS instock_b,
        COUNT(CASE WHEN r.brand = ? THEN 1 END) AS any_b
      FROM obs o LEFT JOIN serp_rows r ON r.store_id = o.store_id AND r.keyword = o.keyword AND r.day = o.day
      GROUP BY o.store_id, o.keyword, o.day),
    vals AS (SELECT keyword, {METRIC_EXPR[metric_name]} AS v FROM per_obs),
    per_kw AS (SELECT keyword, AVG(v) AS v FROM vals WHERE v IS NOT NULL GROUP BY keyword)
    SELECT SUM(k.monthly_searches * p.v) / SUM(k.monthly_searches) FROM per_kw p JOIN keywords k ON k.keyword = p.keyword
    """
    # brand params are used inside per_obs, which comes after obs's filters in SQL text order
    filter_params = params[4:]
    sql = sql.replace("{filters}", filters)
    return conn.execute(sql, filter_params + [brand] * 4).fetchone()[0]


def coverage(conn, start, end, keywords=None, stores=None, city=None):
    """-> (expected, measured, weighted_coverage) over canonical stores."""
    params = []
    f = _scope_filters(params, start, end, keywords, stores, city)
    rows = conn.execute(f"""
      WITH {CANON}
      SELECT q.keyword, COUNT(*) AS expected, SUM(q.first_screen_ok) AS measured, k.monthly_searches
      FROM query_coverage q JOIN canon c ON c.store_id = q.store_id JOIN keywords k ON k.keyword = q.keyword
      WHERE 1 = 1 {f} GROUP BY q.keyword""", params).fetchall()
    e = sum(r[1] for r in rows)
    m = sum(r[2] for r in rows)
    wden = sum(r[3] for r in rows)
    wc = sum(r[3] * r[2] / r[1] for r in rows) / wden if wden else None
    return e, m, wc


def not_measured_cells(conn, start, end):
    return conn.execute(f"""
      WITH {CANON}
      SELECT q.store_id, q.keyword, q.day, q.status FROM query_coverage q JOIN canon c ON c.store_id = q.store_id
      WHERE q.first_screen_ok = 0 AND q.day BETWEEN ? AND ? ORDER BY q.day, q.store_id""", (start, end)).fetchall()


def stock_streaks(conn, end, brand="Peakfuel"):
    """{(product_id, store_id): (streak_len, since)} for streaks >= 2 ending on `end` (section 5 rule)."""
    rows = conn.execute(f"""
      WITH {CANON},
      od AS (SELECT r.product_id, r.store_id, r.day, MAX(r.in_stock) AS any_in, MAX(r.brand) AS brand
             FROM serp_rows r JOIN query_coverage q ON q.store_id = r.store_id AND q.keyword = r.keyword AND q.day = r.day
             JOIN canon c ON c.store_id = r.store_id
             WHERE q.first_screen_ok = 1 AND r.day <= ? GROUP BY r.product_id, r.store_id, r.day),
      rk AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY product_id, store_id ORDER BY day DESC) AS rn FROM od),
      agg AS (SELECT product_id, store_id, MAX(day) AS last_day, MAX(rn) AS n,
                     MIN(CASE WHEN any_in = 1 THEN rn END) AS first_in, MAX(brand) AS brand FROM rk
              GROUP BY product_id, store_id)
      SELECT a.product_id, a.store_id, COALESCE(a.first_in - 1, a.n) AS streak,
             (SELECT day FROM rk WHERE rk.product_id = a.product_id AND rk.store_id = a.store_id
                AND rk.rn = COALESCE(a.first_in - 1, a.n)) AS since
      FROM agg a WHERE a.last_day = ? AND a.brand = ?""", (end, end, brand)).fetchall()
    return {(p, s): (n, since) for p, s, n, since in rows if n >= 2}


def daily_share(conn, metric_name, days, brand, keywords=None, stores=None, city=None):
    return {d: metric(conn, metric_name, d, d, brand, keywords, stores, city) for d in days}


def since(conn, metric_name, brand, a_days, b_days, keywords=None, stores=None, city=None):
    base = [v for v in daily_share(conn, metric_name, b_days, brand, keywords, stores, city).values() if v is not None]
    if not base:
        return None
    mx = max(base)
    cur = daily_share(conn, metric_name, a_days, brand, keywords, stores, city)
    run = []
    for d in reversed(a_days):
        if cur[d] is None:
            continue
        if cur[d] > mx:
            run.append(d)
        else:
            break
    return run[-1] if run else None


# ---------------------------------------------------------------- scenario discovery (run time)
def days(conn):
    return [r[0] for r in conn.execute("SELECT DISTINCT day FROM query_coverage ORDER BY day")]


def latest_day(conn):
    return conn.execute("SELECT MAX(day) FROM query_coverage WHERE first_screen_ok = 1").fetchone()[0]


def shift(day, n):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def periods(conn):
    D = latest_day(conn)
    first = days(conn)[0]
    return {"D": D, "this_week": (max(first, shift(D, -6)), D), "last_week": (max(first, shift(D, -13)), max(first, shift(D, -7))),
            "first": first, "last": days(conn)[-1]}


def aliased_store(conn):
    r = conn.execute("SELECT store_id, canonical_store_id FROM store_aliases WHERE store_id <> canonical_store_id "
                     "ORDER BY store_id LIMIT 1").fetchone()
    return tuple(r) if r else None


def partial_day(conn):
    """A day with incomplete coverage: -> (day, store_id, keyword, status) or None.
    Prefers a cell whose first screen was not measured; otherwise a 'partial' cell (positions 9+ not measured),
    which is the only kind of gap a crawl that finished can have."""
    for cond in ("q.first_screen_ok = 0", "q.first_screen_ok = 1 AND q.deep_ok = 0"):
        r = conn.execute(f"""WITH {CANON} SELECT q.day, q.store_id, q.keyword, q.status FROM query_coverage q
            JOIN canon c ON c.store_id = q.store_id WHERE {cond} ORDER BY q.day, q.store_id, q.keyword LIMIT 1""").fetchone()
        if r:
            return tuple(r)
    return None


def brands(conn):
    return [r[0] for r in conn.execute("SELECT DISTINCT brand FROM serp_rows WHERE brand IS NOT NULL ORDER BY brand")]


def cities(conn):
    return [r[0] for r in conn.execute("SELECT DISTINCT city FROM stores ORDER BY city")]


def keywords_by_volume(conn):
    return [r[0] for r in conn.execute("SELECT keyword FROM keywords ORDER BY monthly_searches DESC, keyword")]


def canonical_stores(conn):
    return [r[0] for r in conn.execute(f"WITH {CANON} SELECT store_id FROM canon ORDER BY store_id")]


def store_names(conn):
    return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT store_id, name, city FROM stores")}


def biggest_gainer(conn, kind, a, b, default_brand="Peakfuel", keyword=None, city=None):
    """The non-default brand whose share of `kind` grew most from b to a. -> (brand, delta_pp, value_a)"""
    m = f"{kind}_share"
    best = None
    for br in brands(conn):
        if br == default_brand:
            continue
        va = metric(conn, m, a[0], a[1], br, [keyword] if keyword else None, None, city)
        vb = metric(conn, m, b[0], b[1], br, [keyword] if keyword else None, None, city)
        if va is None or vb is None:
            continue
        d = (va - vb) * 100
        if best is None or d > best[1]:
            best = (br, d, va)
    return best


def gaining_brand_keyword(conn, a, b, default_brand="Peakfuel"):
    """The (brand, keyword, kind) with the largest share gain at keyword level, any kind. For the 'since' eval."""
    best = None
    for k in keywords_by_volume(conn):
        for kind in ("organic", "sponsored"):
            g = biggest_gainer(conn, kind, a, b, default_brand, keyword=k)
            if g and (best is None or g[1] > best[3]):
                best = (g[0], k, kind, g[1])
    return best


def store_drops(conn, a, b, brand="Peakfuel"):
    """{store_id: organic delta_pp (a - b)} over canonical stores."""
    out = {}
    for s in canonical_stores(conn):
        va = metric(conn, "organic_share", a[0], a[1], brand, stores=[s])
        vb = metric(conn, "organic_share", b[0], b[1], brand, stores=[s])
        if va is not None and vb is not None:
            out[s] = (va - vb) * 100
    return out


def product_titles(conn):
    """{product_id: most common title}. For checking that an answer names a product by id OR by its title."""
    out = {}
    for pid, title, _n in conn.execute("SELECT product_id, title, COUNT(*) AS n FROM serp_rows WHERE title IS NOT NULL "
                                       "GROUP BY product_id, title ORDER BY product_id, n DESC, title"):
        out.setdefault(pid, title)
    return out
