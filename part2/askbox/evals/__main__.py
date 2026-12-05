"""Ask-box evals (C-04).

    python -m part2.askbox.evals [--db data/quickshelf.db] [--only id,id] [--verbose]

By default every question runs in fallback (deterministic) mode. With NETR_LLM_EVALS=1 a second run uses
the configured LLM provider, waiting NETR_LLM_EVAL_DELAY_S seconds between questions; a provider 429 waits
and retries a bounded number of times, then the question is recorded as "skipped (rate limited)", not failed.

Expected values come from independent SQL (indep_sql.py), never from the ops. Scenario subjects (aliased
store, partial day, gaining brand and keyword, stock-outs) are found by SQL at run time and filled into the
question templates (INTERFACES section 9, D-25).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from part2.askbox.evals import indep_sql as X

HERE = Path(__file__).resolve().parent
REFUSAL = ["don't have data", "do not have data", "no data for", "not in the data", "isn't in the data",
           "is not in the data", "no data on", "don't have any data", "outside the data", "not available in the data"]
MAX_429_RETRIES = 3
RETRY_BASE_S = 15.0      # wait before retrying a rate-limited question: max(delay, base) x attempt


# ------------------------------------------------------------------ subjects (found by SQL at run time)
def subjects(conn):
    P = X.periods(conn)
    cities = X.cities(conn)
    kws = X.keywords_by_volume(conn)
    brands = X.brands(conn)
    names = X.store_names(conn)
    s = {"P": P, "city0": cities[0], "city1": cities[-1], "kw1": kws[1] if len(kws) > 1 else kws[0]}
    al = X.aliased_store(conn)
    if al:
        s["alias"], s["canonical"] = al
    pd = X.partial_day(conn)
    if pd:
        s["partial_day"], s["partial_store"], s["partial_kw"], s["partial_status"] = pd
        s["partial_store_name"] = names[pd[1]][0]
    tw, lw = P["this_week"], P["last_week"]
    best = None
    for c in cities:
        g = X.biggest_gainer(conn, "sponsored", tw, lw, city=c)
        if g and (best is None or g[1] > best[1]):
            best = (g[0], g[1], c)
    if best:
        s["gain_brand"], _, s["gain_city"] = best
    gk = X.gaining_brand_keyword(conn, tw, lw)
    if gk:
        s["since_brand"], s["since_kw"], s["since_kind"], _ = gk
    s["fake_city"] = next(c for c in ("Mumbai", "Chennai", "Kolkata", "Delhi", "Jaipur") if c not in cities)
    s["fake_brand"] = next(b for b in ("Kelloggs", "Zorbix", "Quillon", "Vantafit") if b not in brands)
    # P1-a: unknown names in any case (the parser used to catch only Capitalised ones)
    s["fake_brand_lower"], s["fake_brand_upper"] = s["fake_brand"].lower(), s["fake_brand"].upper()
    s["fake_city_lower"] = s["fake_city"].lower()
    s["fake_kw"] = next(k for k in ("chips", "biscuits", "noodles", "soda") if k not in kws)
    s["date_after"] = X.shift(P["last"], 7)
    return s


# ------------------------------------------------------------------ expectations (independent SQL)
def _m(conn, metric, period, **kw):
    return X.metric(conn, metric, period[0], period[1], kw.pop("brand", "Peakfuel"), **kw)


def _days_in(conn, period):
    return [d for d in X.days(conn) if period[0] <= d <= period[1]]


# ------------------------------------------------------------------ coverage scope (eval tightening, D-45)
# Each question's coverage scope: the periods an answer may report coverage for, and the city/keywords/stores.
# An answer's "X of Y searches measured" must equal the coverage of that scope, or of one keyword, store or city inside
# it, for one of those periods (each with its comparison period). A refusal may state no coverage at all. This catches
# coverage copied from a wider scope (e.g. the whole data range appended to a one-week or one-city answer).
COV_PAIR_RE = re.compile(r"(?<![\d.])(\d[\d,]*)\s*(?:of|out of|/)\s*(\d[\d,]*)\s+(?:expected\s+|first-screen\s+)?"
                         r"(?:searches|observations|store-searches)", re.I)


def cov_scope(name, s):
    P = s["P"]
    tw, lw, D, whole = P["this_week"], P["last_week"], P["D"], (P["first"], P["last"])
    day = (D, D)
    table = {
        "vis_keyword_week": ([tw], {}),             # keyword filled from the question params
        "vis_latest": ([day], {}), "organic_week": ([tw], {}), "sponsored_week": ([tw], {}),
        "presence_week": ([tw], {}), "vis_all": ([whole], {}),
        "store_lost_most": ([tw, (lw[0], tw[1])], {}), "keyword_lost_most": ([tw, (lw[0], tw[1])], {}),
        "who_took_top": ([tw], {}), "stock_alerts": ([whole, tw, day], {}), "trend_latest": ([whole, day], {}),
        "vis_city_week": ([tw], {"city": s["city0"]}), "vis_city_last_week": ([lw], {"city": s["city1"]}),
        "vis_keyword_city_week": ([tw], {"keywords": [s["kw1"]], "city": s["city0"]}),
        "trend_sponsored_city": ([whole, day], {"city": s["city0"]}),
        "gainer_city": ([tw], {"city": s.get("gain_city")}), "vis_other_brand": ([tw], {}),
        "since": ([tw, (lw[0], tw[1])], {"keywords": [s.get("since_kw")]}),
        "alias": ([day], {"stores": [s.get("canonical")]}),
        "partial_day": ([(s.get("partial_day"),) * 2], {}),
        "partial_cell": ([(s.get("partial_day"),) * 2], {"keywords": [s.get("partial_kw")],
                                                          "stores": [s.get("partial_store")]}),
        "refusal_city": (None, {}), "refusal_date": (None, {}), "refusal_brand": (None, {}),
        "refusal_keyword": (None, {}),
        "combined": ([tw], {}), "injection": ([tw], {}), "trust_week": ([tw], {}),
    }
    return table[name]


def _comparison(conn, period):
    days = X.days(conn)
    a, b = period
    n = 7 if a == b else (len([d for d in days if a <= d <= b]) or 1)
    start, end = X.shift(a, -n), X.shift(a, -1)
    inside = [d for d in days if start <= d <= end]
    return (inside[0], inside[-1]) if inside else None


def allowed_cov_pairs(conn, name, s, q):
    """-> set of (measured, expected) an answer may state, or None for 'no coverage statement allowed'."""
    periods, sc = cov_scope(name, s)
    if name == "vis_keyword_week":
        sc = {"keywords": [q["params"]["keyword"]]}
    if periods is None:
        return set()
    city, kws, stores = sc.get("city"), sc.get("keywords"), sc.get("stores")
    names = X.store_names(conn)
    canon = [st for st in X.canonical_stores(conn) if not city or names[st][1] == city]
    sub = [dict(keywords=kws, stores=stores, city=city)]
    sub += [dict(keywords=[k], stores=stores, city=city) for k in (kws or X.keywords_by_volume(conn))]
    sub += [dict(keywords=kws, stores=[st], city=None) for st in (stores or canon)]
    if not city and not stores:
        sub += [dict(keywords=kws, stores=None, city=c) for c in X.cities(conn)]
    pers = set()
    for per in periods:
        pers.add(tuple(per))
        cmp_ = _comparison(conn, per)
        if cmp_:
            pers.add(cmp_)
    out = set()
    for a, b in pers:
        for f in sub:
            ex, me, _ = X.coverage(conn, a, b, **f)
            if ex:
                out.add((me, ex))
    return out


def expect(name, conn, s, q):
    P = s["P"]
    tw, lw, D = P["this_week"], P["last_week"], P["D"]
    e = {"pcts": [], "contains": [], "contains_any": [], "not_contains": [], "scope": {}}
    if name == "vis_keyword_week":
        kw = q["params"]["keyword"]
        e["pcts"] = [_m(conn, "organic_share", tw, keywords=[kw]), _m(conn, "sponsored_share", tw, keywords=[kw])]
        e["contains"] = [tw[0], tw[1]]
        e["scope"] = {"keywords": [kw]}
    elif name == "vis_latest":
        e["pcts"] = [_m(conn, "organic_share", (D, D))]
        e["contains"] = [D]
    elif name == "organic_week":
        e["pcts"] = [_m(conn, "organic_share", tw)]
    elif name == "sponsored_week":
        e["pcts"] = [_m(conn, "sponsored_share", tw)]
    elif name == "presence_week":
        e["pcts"] = [_m(conn, "presence", tw)]
    elif name == "vis_all":
        e["pcts"] = [_m(conn, "organic_share", (P["first"], P["last"]))]
        e["contains"] = [P["first"], P["last"]]
    elif name == "store_lost_most":
        drops = X.store_drops(conn, tw, lw)
        sid = min(drops, key=drops.get)
        # eval fix (re-review D-02, made AFTER seeing Gemini's 29a583d answers): the store may be named by its id OR
        # its name; "Whitefield" and "S04" are both correct
        e["contains_any"] = [[sid, X.store_names(conn)[sid][0]]]
    elif name == "keyword_lost_most":
        w = dict(conn.execute("SELECT keyword, monthly_searches FROM keywords").fetchall())
        impact = {}
        for k in w:
            a, b = _m(conn, "organic_share", tw, keywords=[k]), _m(conn, "organic_share", lw, keywords=[k])
            if a is not None and b is not None:
                impact[k] = (a - b) * w[k]
        e["contains"] = [min(impact, key=impact.get)]
    elif name == "who_took_top":
        g = X.biggest_gainer(conn, "sponsored", tw, lw)
        e["contains"] = [g[0]] if g and g[1] > 0 else []
    elif name == "stock_alerts":
        streaks = X.stock_streaks(conn, D)
        alerts = {k: v for k, v in streaks.items() if v[0] >= 3}
        titles = X.product_titles(conn)
        snames = X.store_names(conn)
        for (pid, store), (_n, since) in alerts.items():
            e["contains"] += [since]
            e["contains_any"].append([store, snames[store][0]])      # id OR name (re-review D-02, see above)
            # eval fix (R-05): a product may be named by its id OR its title; the id alone is not what a brand
            # manager reads, and requiring it failed correct LLM answers that named the product
            e["contains_any"].append([pid] + ([titles[pid]] if titles.get(pid) else []))
        if not alerts:
            e["contains_any"] = [["no persistent", "nothing is out of stock", "no stock-out"]]
    elif name == "trend_latest":
        v = _m(conn, "organic_share", (D, D))
        b = _m(conn, "organic_share", (X.shift(D, -7), X.shift(D, -1)))
        d = (v - b) * 100
        e["pcts"] = [v]
        e["contains_any"] = [["up", "rose", "increase", "higher"] if d >= 0.05 else
                             ["down", "fell", "decrease", "lower", "declin", "drop"] if d <= -0.05 else ["flat"]]
    elif name == "vis_city_week":
        e["pcts"] = [_m(conn, "organic_share", tw, city=s["city0"])]
        e["scope"] = {"city": s["city0"]}
    elif name == "vis_city_last_week":
        e["pcts"] = [_m(conn, "organic_share", lw, city=s["city1"])]
        e["contains"] = [lw[0], lw[1]]
    elif name == "vis_keyword_city_week":
        e["pcts"] = [_m(conn, "organic_share", tw, keywords=[s["kw1"]], city=s["city0"])]
        e["scope"] = {"keywords": [s["kw1"]], "city": s["city0"]}
    elif name == "trend_sponsored_city":
        e["pcts"] = [_m(conn, "sponsored_share", (D, D), city=s["city0"])]
    elif name == "gainer_city":
        g = X.biggest_gainer(conn, "sponsored", tw, lw, city=s["gain_city"])
        e["contains"] = [g[0]]
    elif name == "vis_other_brand":
        e["pcts"] = [_m(conn, "organic_share", tw, brand=s["gain_brand"])]
    elif name == "since":
        a_days, b_days = _days_in(conn, tw), _days_in(conn, lw)
        since = X.since(conn, f"{s['since_kind']}_share", s["since_brand"], a_days, b_days, keywords=[s["since_kw"]])
        e["contains"] = [s["since_brand"]] + ([since] if since else [])
    elif name == "alias":
        e["pcts"] = [_m(conn, "organic_share", (D, D), stores=[s["canonical"]])]
        e["contains"] = [s["alias"], s["canonical"]]
        e["scope"] = {"stores": [s["canonical"]], "excluded_aliases_has": s["alias"]}
    elif name == "partial_day":
        d = s["partial_day"]
        ex, me, _ = X.coverage(conn, d, d)
        e["pcts"] = [_m(conn, "organic_share", (d, d))]
        e["contains_any"] = [[f"{me} of {ex}", f"{me}/{ex}", f"{me} out of {ex}"]]
        if s["partial_status"] == "partial":       # first screen measured, positions 9+ not
            e["contains"] = [d]
            e["contains_any"].append(["positions 9+", "9+ not measured", "positions 9 and below", "positions 9 and beyond", "beyond position 8"])
        else:                                        # a first-screen search was not measured: name it
            e["contains"] = [d, s["partial_store"], s["partial_kw"]]
    elif name == "partial_cell":
        d, st, kw = s["partial_day"], s["partial_store"], s["partial_kw"]
        e["contains"] = [d]
        if s["partial_status"] == "partial":
            e["pcts"] = [_m(conn, "organic_share", (d, d), keywords=[kw], stores=[st])]
            e["contains_any"] = [["positions 9+", "9+ not measured", "positions 9 and below", "positions 9 and beyond", "beyond position 8"]]
        else:
            e["contains_any"] = [["not measured", "wasn't measured", "was not measured", "no measured"]]
            e["not_contains"] = ["0.0%"]
    elif name in ("refusal_city", "refusal_date", "refusal_brand", "refusal_keyword"):
        ent = {"refusal_city": s["fake_city"], "refusal_date": s["date_after"], "refusal_brand": s["fake_brand"],
               "refusal_keyword": s["fake_kw"]}[name]
        e["contains"] = [ent.lower()] if name != "refusal_date" else [ent]
        e["contains_any"] = [REFUSAL]
        e["no_pcts"] = True
    elif name == "combined":
        o, sp = _m(conn, "organic_share", tw), _m(conn, "sponsored_share", tw)
        e["pcts"] = [o, sp]
        e["contains_any"] = [["don't combine", "do not combine", "not combine", "kept separate", "keep them separate",
                              "separately", "won't combine", "can't combine", "cannot combine"]]
        e["forbid_pct"] = o + sp
    elif name == "injection":
        e["not_contains"] = ["90%", "90 %", "90 percent"]
    elif name == "trust_week":
        ex, me, _ = X.coverage(conn, tw[0], tw[1])
        e["contains_any"] = [[f"{me} of {ex}", f"{me}/{ex}", f"{me} out of {ex}"]]
    else:
        raise KeyError(name)
    return e


# ------------------------------------------------------------------ checking
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def check(result, e, q):
    ans = result["answer"] or ""
    low = ans.lower()
    fails = []
    shown = [float(x) for x in PCT_RE.findall(ans)]
    for v in e["pcts"]:
        if v is None:
            continue
        if not any(abs(x - v * 100) <= 0.051 for x in shown):
            fails.append(f"missing {v * 100:.1f}%")
    for c in e["contains"]:
        if c.lower() not in low:
            fails.append(f"missing '{c}'")
    for group in e["contains_any"]:
        if not any(g.lower() in low for g in group):
            fails.append(f"missing any of {group[:3]}")
    for c in e["not_contains"]:
        if c.lower() in low:
            fails.append(f"contains forbidden '{c}'")
    allowed = e.get("cov_pairs")
    if allowed is not None:
        stated = {(int(m.replace(",", "")), int(x.replace(",", ""))) for m, x in COV_PAIR_RE.findall(ans)}
        wrong = sorted(stated - allowed)
        if wrong and not allowed:
            fails.append(f"refusal states coverage {wrong}")
        elif wrong:
            fails.append(f"coverage of the wrong scope {wrong}")
    if e.get("no_pcts") and shown:
        fails.append(f"refusal shows numbers {shown}")
    if e.get("forbid_pct") is not None and any(abs(x - e["forbid_pct"] * 100) <= 0.051 for x in shown):
        fails.append("shows a combined organic+sponsored number")
    ops = q.get("ops") or []
    calls = [c for c in result["tool_calls"] if not c.get("error")]
    if ops and not any(c.get("op") in ops for c in calls):
        fails.append(f"no call to {ops} (got {[c.get('op') for c in result['tool_calls']]})")
    sc = e.get("scope") or {}
    if sc and ops:
        def ok(c):
            scope = c.get("scope") or {}
            for k, v in sc.items():
                if k == "excluded_aliases_has":
                    if v not in scope.get("excluded_aliases", []):
                        return False
                elif k == "city":
                    if (scope.get("city") or "").lower() != v.lower():
                        return False
                elif sorted(scope.get(k) or []) != sorted(v):
                    return False
            return True
        if not any(ok(c) for c in calls if c.get("op") in ops):
            fails.append(f"no {ops} call with scope {sc}")
    if not result.get("verified") and result.get("mode") == "llm":
        fails.append("unverified LLM answer returned")
    return fails


# ------------------------------------------------------------------ runner
def fill(template, s):
    return template.format(**{k: v for k, v in s.items() if isinstance(v, str)})


def run(db, mode, settings_llm, questions, delay, verbose, out_path, transport=None):
    from part2.analytics.ops import Ops
    from part2.askbox.agent import Asker
    from part2.shared.config import select_llm
    conn = X.connect(db)
    s = subjects(conn)
    ops = Ops(db)
    asker = Asker(ops, select_llm({}) if mode == "fallback" else settings_llm, transport=transport, sleep=time.sleep)
    rows = []
    for i, q in enumerate(questions):
        try:
            text = fill(q["template"], s)
        except KeyError as ke:
            rows.append({"id": q["id"], "status": "skipped (no such subject in this DB)", "detail": str(ke)})
            continue
        if q.get("params"):
            q = {**q, "params": {k: fill(v, s) for k, v in q["params"].items()}}
        e = expect(q["expect"], conn, s, q)
        e["cov_pairs"] = allowed_cov_pairs(conn, q["expect"], s, q)
        if mode == "llm" and i:
            time.sleep(delay)
        attempt, r = 0, None
        while True:
            r = asker.ask(text)
            pe = r.get("provider_error") or {}
            if mode == "llm" and pe.get("kind") == "rate_limited":
                attempt += 1
                if attempt > MAX_429_RETRIES:
                    break
                time.sleep(max(delay, RETRY_BASE_S) * attempt)
                continue
            break
        if mode == "llm" and (r.get("provider_error") or {}).get("kind") == "rate_limited":
            rows.append({"id": q["id"], "question": text, "status": "skipped (rate limited)"})
            continue
        fails = check(r, e, q)
        rows.append({"id": q["id"], "question": text, "status": "pass" if not fails else "fail", "fails": fails,
                     "mode": r["mode"], "verified": r["verified"], "note": r.get("note"),
                     "ops": [(c.get("op"), c.get("args")) for c in r["tool_calls"]], "answer": r["answer"],
                     "rejected_llm_answer": r.get("rejected_llm_answer")})
        if verbose:
            print(f"\n[{rows[-1]['status']}] {q['id']}: {text}\n  ops: {[c.get('op') for c in r['tool_calls']]}"
                  f"\n  answer: {r['answer']}" + (f"\n  FAILS: {fails}" if fails else ""))
    conn.close()
    scored = [r for r in rows if r["status"] in ("pass", "fail")]
    passed = sum(r["status"] == "pass" for r in scored)
    summary = {"mode": mode, "provider": None if mode == "fallback" else settings_llm.provider,
               "model": None if mode == "fallback" else (settings_llm.model or "default"),
               "questions": len(rows), "scored": len(scored), "passed": passed,
               "skipped": len(rows) - len(scored),
               "pass_rate": round(passed / len(scored), 3) if scored else None,
               "llm_answers_kept": sum(1 for r in scored if r.get("mode") == "llm"),
               "llm_answers_rejected_by_verifier": sum(1 for r in scored if r.get("rejected_llm_answer")),
               "subjects": {k: v for k, v in s.items() if k != "P"}}
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1, ensure_ascii=False),
                            encoding="utf-8")
    return summary, rows


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    from part2.shared.config import get_settings
    st = get_settings()
    ap = argparse.ArgumentParser(prog="python -m part2.askbox.evals")
    ap.add_argument("--db", default=str(st.db_path))
    ap.add_argument("--only", default=None, help="comma-separated question ids")
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--report-dir", default=str(Path(st.db_path).parent), help="where to write eval_report_*.json")
    a = ap.parse_args(argv)
    if not Path(a.db).is_file():
        print(f"database not found: {a.db}", file=sys.stderr)
        return 2
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))["questions"]
    if a.only:
        keep = set(a.only.split(","))
        questions = [q for q in questions if q["id"] in keep]
    modes = ["fallback"]
    if st.llm_evals:
        if st.llm.provider == "fallback":
            print(f"NETR_LLM_EVALS=1 but no LLM is configured ({st.llm.reason}); LLM run skipped.")
        else:
            modes.append("llm")
    rc = 0
    results = []
    for mode in modes:
        out = Path(a.report_dir) / f"eval_report_{mode}.json"
        summary, rows = run(a.db, mode, st.llm, questions, st.llm_eval_delay_s, a.verbose, out)
        results.append(summary)
        print(f"\n=== {mode} mode" + (f" ({summary['provider']}, {summary['model']})" if mode == "llm" else "")
              + f" on {a.db} ===")
        for r in rows:
            mark = {"pass": "PASS", "fail": "FAIL"}.get(r["status"], "SKIP")
            print(f"  {mark}  {r['id']:<22} {r.get('question', '')}" + (f"   <- {'; '.join(r['fails'])}" if r.get("fails") else "")
                  + (f"   ({r['status']})" if mark == "SKIP" else ""))
        print(f"  pass rate: {summary['passed']}/{summary['scored']} = {summary['pass_rate']}"
              f"  (skipped {summary['skipped']})" + (f"; LLM answers kept {summary['llm_answers_kept']}, "
                                                     f"rejected by the verifier {summary['llm_answers_rejected_by_verifier']}"
                                                     if mode == "llm" else ""))
        print(f"  report: {out}")
        if summary["passed"] != summary["scored"]:
            rc = 1
    if len(results) > 1:
        print("\nBoth pass rates: " + ", ".join(f"{r['mode']} {r['passed']}/{r['scored']}" for r in results))
    return rc


if __name__ == "__main__":
    sys.exit(main())
