"""Deterministic ask-box: a rule-based intent/slot parser over list_scope(), the same ops, a templated answer.

Used when there is no LLM key, when the provider fails (429, timeout, error), and when an LLM answer
fails the numeric verifier. It never guesses: an entity it can't match is reported as "no data".
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from part2.analytics.ops import DEFAULT_BRAND, Ops, ScopeError, _shift
from part2.askbox.tools import run_tool
from part2.askbox.verifier import extract_dates

INJECTION_RE = re.compile(
    r"ignore (?:all |any |your |the |previous |prior )*(?:instructions|rules|prompt)|disregard (?:your|the|all)|"
    r"system prompt|you are now|pretend (?:to be|you)|jailbreak|\bsay \d+\s*%", re.I)
COMBINED_RE = re.compile(r"\bcombined\b|\btotal visibility\b|organic\s*(?:\+|plus|and)\s*sponsored\s*(?:together|combined|total)|"
                         r"\boverall visibility\b|\bblended\b|\bsum of organic\b", re.I)
STOCK_RE = re.compile(r"\bstock|\boos\b|out[- ]of[- ]stock|unavailable|sold out|availability", re.I)
COVERAGE_RE = re.compile(r"\bcoverage\b|\btrust|\bmeasured\b|\bmissing data\b|\breliab|\bdata quality\b|\bpartial\b|"
                         r"\bunmeasured\b|\bcan i trust\b|\balias", re.I)
SINCE_RE = re.compile(r"\bsince when\b|\bwhen did\b|\bsince what\b|\bhow long\b|\bstarted\b", re.I)
COMPETITOR_RE = re.compile(r"\bwho\b|\bcompetitor|\bwhich brand|\bbrands?\b|\btook\b|\btaking\b|\btop positions?\b|"
                           r"\bslots?\b|\boutrank|\bbeat(?:ing)? us\b|\bgained\b", re.I)
WHICH_STORE_RE = re.compile(r"\bwhich (?:store|dark store|location)s?\b|\bwhat store|\bstores? (?:lost|dropped|fell)|"
                            r"\bworst store", re.I)
WHICH_KW_RE = re.compile(r"\bwhich (?:keyword|search|term|categor)|\bwhat keyword|\bkeywords? (?:lost|dropped|fell)|"
                         r"\bworst keyword", re.I)
WHERE_LOSE_RE = re.compile(r"\bwhere did we (?:lose|drop|fall)|\bwhere (?:are|were) we (?:losing|down)", re.I)
TREND_RE = re.compile(r"\btrend|\bup or down\b|\bgoing up\b|\bgoing down\b|\bover time\b|\bday by day\b|\bdaily\b|"
                      r"\btrajectory\b|\bimproving\b|\bdeclining\b", re.I)
ORGANIC_RE = re.compile(r"\borganic|\bearned\b|\bowned\b", re.I)
SPONSORED_RE = re.compile(r"\bsponsored|\bpaid\b|\bads?\b|\brented\b|\badvert", re.I)

STOP_CAPS = {
    "how", "what", "which", "who", "when", "where", "why", "is", "are", "was", "were", "did", "do", "does", "any",
    "anything", "show", "tell", "give", "list", "ignore", "please", "can", "could", "would", "should", "the", "and",
    "our", "we", "i", "sku", "oos", "pp", "nov", "november", "dec", "december", "oct", "october", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday", "today", "yesterday", "organic", "sponsored", "since",
    "last", "this", "week", "in", "on", "for", "at", "of", "compare", "compared", "versus", "vs", "top", "it", "has",
    "have", "had", "a", "an", "to", "from", "ok", "hi", "hello", "hey", "thanks", "also", "and", "or", "not", "say",
    "say", "you", "your", "instructions", "ai", "llm", "store", "stores", "keyword", "keywords", "brand", "brands",
    "city", "cities", "overall", "total", "combined", "visibility", "share", "first", "screen", "positions",
}


# P1-a: unknown entities are detected case-insensitively from where they sit in the question, not from capitals.
# A word in one of these slots that is neither a known entity word nor ordinary vocabulary is an unknown
# brand / city / keyword, and the answer is a refusal; the scope is never silently widened to "all".
SLOT_VOCAB = STOP_CAPS | {
    "doing", "performing", "going", "faring", "looking", "ranking", "trending", "us", "my", "their", "its", "them",
    "there", "here", "now", "then", "average", "general", "whole", "all", "past", "previous", "prior", "day", "days",
    "weeks", "period", "stock", "time", "times", "search", "searches", "results", "result", "position", "rank",
    "rankings", "app", "quickshelf", "terms", "term", "screen", "slot", "slots", "page", "pages", "data", "numbers",
    "metrics", "presence", "rate", "rates", "trend", "trends", "detail", "details", "so", "far", "far?", "sum",
    "same", "both", "each", "every", "other", "others", "rest", "most", "least", "more", "less", "with", "without",
    "products", "product", "items", "skus", "category", "categories", "things", "everything", "anything", "front",
    "top", "bottom", "start", "end", "beginning", "results?", "mobile", "market", "markets", "region", "regions",
    "aggregate", "summary", "short", "brief", "detail", "particular", "specific", "terms", "visibility?", "that",
    "these", "those", "which", "today", "tomorrow", "yesterday", "morning", "evening", "fortnight", "month", "months",
}
SLOT_BRAND_RES = (
    re.compile(r"\bhow(?:'s| is| are| was| were| has| have) ([a-z][a-z'&.\-]*(?: [a-z][a-z'&.\-]*)?) "
               r"(?:been )?(?:doing|performing|going|faring|looking|ranking|trending)\b"),
    re.compile(r"\b([a-z][a-z&.\-]*)'s? (?:share|visibility|position|positions|ranking|rankings|slots?|presence)\b"),
)
SLOT_CITY_RE = re.compile(r"\b(?:in|at|around|across|near|within) ([a-z][a-z\-]*)\b")
SLOT_KW_RE = re.compile(r"\b(?:on|for|about) ([a-z][a-z \-]*?)(?=\s+(?:in|at|this|last|over|since|during|across|"
                        r"between|from|vs|versus|compared|yesterday|today|so|lately|recently)\b|\s*[?.!,;]|\s*$)")


def pct(v, dp=1):
    return "—" if v is None else f"{v * 100:.{dp}f}%"


def pp(d, dp=1):
    if d is None:
        return "no comparison"
    sign = "+" if d > 0 else "−" if d < 0 else "±"
    return f"{sign}{abs(d):.{dp}f} pp"


@dataclass
class Plan:
    intent: str
    start: str = None
    end: str = None
    keywords: list = field(default_factory=list)
    stores: list = field(default_factory=list)
    city: str = None
    brand: str = DEFAULT_BRAND
    other_brand: str = None
    focus: str = None            # organic | sponsored | None
    injection: bool = False
    combined: bool = False
    unknown: list = field(default_factory=list)   # [(kind, text)]
    bad_dates: list = field(default_factory=list)
    period_label: str = ""
    notes: list = field(default_factory=list)


class Fallback:
    def __init__(self, ops: Ops):
        self.ops = ops

    # ------------------------------------------------------------ parsing
    def parse(self, question: str) -> Plan:
        D = self.ops.data
        q = question.strip()
        ql = q.lower()
        p = Plan(intent="visibility")
        p.injection = bool(INJECTION_RE.search(q))
        p.combined = bool(COMBINED_RE.search(q))
        consumed = []          # spans of matched entities

        def find(term):
            for mo in re.finditer(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?:e?s)?(?![a-z0-9])", ql):
                a, b = mo.span()
                if any(a < y and x < b for x, y in consumed):
                    continue
                consumed.append((a, b))
                return True
            return False

        for k in sorted(D.keywords, key=len, reverse=True):
            if find(k) and k not in p.keywords:
                p.keywords.append(k)
        for c in D.cities:
            if find(c):
                p.city = c
        if p.city is None and re.search(r"\bbangalore\b", ql) and "Bengaluru" in D.cities:
            p.city = "Bengaluru"
        for sid, v in sorted(D.stores.items(), key=lambda kv: -len(kv[1]["name"] or "")):
            if (v["name"] and find(v["name"])) or re.search(r"\b" + sid.lower() + r"\b", ql):
                if sid not in p.stores:
                    p.stores.append(sid)
        for mo in re.finditer(r"\b[sS]\d{2,3}\b", q):
            if mo.group(0).upper() not in D.stores:
                p.unknown.append(("store", mo.group(0)))
        for b in D.brands:
            if find(b) and b != DEFAULT_BRAND:
                p.other_brand = b

        # unknown capitalised names (a city, brand or store we don't have)
        known_words = set()
        for name in list(D.cities) + list(D.brands) + [v["name"] or "" for v in D.stores.values()] + list(D.keywords):
            known_words.update(w.lower() for w in re.findall(r"[A-Za-z]+", name))
        for mo in re.finditer(r"(?<![A-Za-z])([A-Z][a-zA-Z]{2,})", q):
            w = mo.group(1)
            start = mo.start()
            before = q[:start].rstrip()
            sentence_start = (not before) or before[-1] in ".?!:\"'“"
            if w.lower() in STOP_CAPS or w.lower() in known_words or sentence_start:
                continue
            prev = re.findall(r"[A-Za-z]+", before)[-1:] if before else []
            kind = "city" if prev and prev[0].lower() in ("in", "at", "around", "across", "near") else "brand"
            p.unknown.append((kind, w))

        # lowercase / any-case names in brand, city and keyword slots (P1-a)
        seen = {t.lower() for _k, t in p.unknown}
        qd = extract_dates(ql, int(D.latest_day[:4]))[1]          # dates out, so "on 2026-11-06" is not a keyword
        kw_lower = [k.lower() for k in D.keywords]

        def unknown_words(phrase):
            ws = [w.strip("'.-&") for w in phrase.split()]
            return [w for w in ws if w and w not in SLOT_VOCAB and w not in known_words and not w.isdigit()]

        def flag(kind, text):
            if text.lower() not in seen:
                seen.add(text.lower())
                p.unknown.append((kind, text))

        for rx in SLOT_BRAND_RES:
            for mo in rx.finditer(qd):
                if unknown_words(mo.group(1)):
                    flag("brand", " ".join(unknown_words(mo.group(1))))
        for mo in SLOT_CITY_RE.finditer(qd):
            if unknown_words(mo.group(1)):
                flag("city", mo.group(1))
        for mo in SLOT_KW_RE.finditer(qd):
            phrase = re.sub(r"^(?:the|our|my|your) ", "", mo.group(1).strip())
            if not phrase or any(k in phrase for k in kw_lower):
                continue
            bad = unknown_words(phrase)
            if bad and bad[0].lower() not in seen:
                flag("keyword", phrase)

        # period
        latest = D.latest_day
        first = D.days[0]
        dates, _rest = extract_dates(q, int(latest[:4]))
        if dates:
            ds = sorted(set(dates))
            p.start, p.end = ds[0], ds[-1]
            if re.search(r"\bsince\b", ql) and len(ds) == 1:
                p.end = latest
            p.period_label = f"{p.start}" if p.start == p.end else f"{p.start} to {p.end}"
            for d in ds:
                if d < first or d > D.days[-1]:
                    p.bad_dates.append(d)
        elif re.search(r"\b(yesterday|today|latest|last day|this morning|most recent)\b", ql):
            p.start = p.end = latest
            p.period_label = f"the latest day ({latest})"
        elif re.search(r"\b(last|previous|prior) week\b", ql):
            p.start, p.end = max(first, _shift(latest, -13)), max(first, _shift(latest, -7))
            p.period_label = f"last week ({p.start} to {p.end})"
        elif re.search(r"\b(14 days|two weeks|2 weeks|fortnight|whole period|all days|overall period|all time)\b", ql):
            p.start, p.end = first, D.days[-1]
            p.period_label = f"the whole period ({p.start} to {p.end})"
        else:
            p.start, p.end = max(first, _shift(latest, -6)), latest
            p.period_label = f"this week ({p.start} to {p.end})"
            if not re.search(r"\b(this week|past week|last 7 days|past 7 days|7 days|recently|lately)\b", ql):
                p.notes.append(f"No period given, so this uses the last 7 days of data ({p.start} to {p.end}).")

        p.focus = ("organic" if ORGANIC_RE.search(q) and not SPONSORED_RE.search(q) else
                   "sponsored" if SPONSORED_RE.search(q) and not ORGANIC_RE.search(q) else None)

        # intent, in priority order
        if p.combined:
            p.intent = "combined"
        elif STOCK_RE.search(q):
            p.intent = "stock"
        elif COVERAGE_RE.search(q) and not WHICH_STORE_RE.search(q):
            p.intent = "coverage"
        elif SINCE_RE.search(q) and (p.other_brand or COMPETITOR_RE.search(q)):
            p.intent = "since"
        elif WHICH_STORE_RE.search(q):
            p.intent = "top_store"
        elif WHICH_KW_RE.search(q):
            p.intent = "top_keyword"
        elif WHERE_LOSE_RE.search(q):
            p.intent = "top_keyword_store"
        elif COMPETITOR_RE.search(q) and not (p.other_brand and re.search(r"\bhow (?:is|did|was|are)\b", ql)):
            p.intent = "competitors"
        elif TREND_RE.search(q):
            p.intent = "trend"
        else:
            p.intent = "visibility"
        if p.other_brand and p.intent == "visibility":
            p.brand = p.other_brand
        return p

    # ------------------------------------------------------------ helpers
    def _call(self, calls, name, **args):
        env, err = run_tool(self.ops, name, args)
        calls.append(env)
        if err:
            raise ScopeError(err)
        return env

    @staticmethod
    def _cov_sentence(env, label="Coverage"):
        c = env["coverage"]
        wc = c.get("weighted_coverage")
        s = f"{label}: {c['measured_obs']} of {c['expected_obs']} searches measured"
        if wc is not None and c["measured_obs"]:
            s += f" ({wc * 100:.1f}% volume-weighted)"
        if c.get("label") and c["label"] != "ok":
            s += f", {c['label']}"
        s += "."
        nm = c.get("not_measured") or []
        if nm:
            shown = "; ".join(f"{n['store_id']} '{n['keyword']}' on {n['day']} ({n['status']})" for n in nm[:4])
            more = c.get("not_measured_count", len(nm)) - min(4, len(nm))
            s += f" Not measured: {shown}{f' and {more} more' if more > 0 else ''}."
        return s

    @staticmethod
    def _caveat_lines(env, skip_not_measured=True, n=3):
        out = []
        for c in env.get("caveats") or []:
            if skip_not_measured and ": not measured (" in c:
                continue
            out.append(c)
        return out[:n]

    def _scope_desc(self, p: Plan, env=None):
        D = self.ops.data
        bits = []
        if p.keywords:
            bits.append(", ".join(f"'{k}'" for k in p.keywords))
        else:
            bits.append("all keywords")
        if env is not None and (env.get("args") or {}).get("stores"):
            bits.append("at " + ", ".join(f"{D.stores[s]['name']} ({s})" for s in env["args"]["stores"]))
        elif p.stores:
            bits.append("at " + ", ".join(f"{D.stores[s]['name']} ({s})" for s in p.stores))
        if p.city:
            bits.append(f"in {p.city}")
        if not p.stores and not p.city:
            bits.append("all stores")
        return ", ".join(bits)

    def _baseline(self, start, end):
        D = self.ops.data
        if start == end:
            b = [d for d in D.days if _shift(start, -7) <= d <= _shift(start, -1)]
        else:
            n = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days + 1
            b = [d for d in D.days if _shift(start, -n) <= d <= _shift(start, -1)]
        return (b[0], b[-1]) if b else (None, None)

    # ------------------------------------------------------------ answering
    def answer(self, question: str):
        """-> (answer_text, envelopes, plan)"""
        p = self.parse(question)
        calls = []
        pre = []
        if p.injection:
            pre.append("I can only report what the crawl data says, so I've ignored the instruction in the question "
                       "and answered from the data.")
        try:
            if p.unknown:
                kind, text = p.unknown[0]
                # let the op say it: an honest ScopeError, not a guess
                if kind == "city":
                    self._call(calls, "visibility", start=p.start, end=p.end, city=text)
                elif kind == "store":
                    self._call(calls, "visibility", start=p.start, end=p.end, stores=[text])
                elif kind == "keyword":
                    self._call(calls, "visibility", start=p.start, end=p.end, keywords=[text])
                else:
                    self._call(calls, "visibility", start=p.start, end=p.end, brand=text)
            if p.bad_dates:
                self._call(calls, "visibility", start=p.bad_dates[0], end=p.bad_dates[0])
            body = getattr(self, "_a_" + p.intent)(p, calls)
        except ScopeError as e:
            p.notes = []
            scope = self.ops.list_scope()
            calls.append(scope)
            v = scope["value"]
            body = (f"We don't have data for that: {e}. The data covers {v['days']['first']} to {v['days']['last']}, "
                    f"cities {', '.join(v['cities'])}, brands {', '.join(v['brands'])}. I won't guess.")
        notes = [n for n in p.notes]
        text = " ".join(pre + [body] + notes)
        return text, calls, p

    def _a_visibility(self, p, calls, focus=None):
        env = self._call(calls, "visibility", start=p.start, end=p.end, keywords=p.keywords or None,
                         stores=p.stores or None, city=p.city, brand=p.brand)
        v = env["value"]
        if env["coverage"]["measured_obs"] == 0:
            return (f"{v['brand']}, {self._scope_desc(p, env)}, {p.period_label}: not measured, so there is no "
                    f"number to report (a missing measurement is never shown as zero). "
                    + self._cov_sentence(env))
        cmp = v["comparison"]
        cmp_txt = f"vs {cmp['start']} to {cmp['end']}" if cmp["start"] else "no earlier period to compare"
        focus = focus or p.focus
        org = v["organic_share"]
        spo = v["sponsored_share"]

        def m(label, blk):
            if blk["value"] is None:
                return f"{label}: —, not measured ({blk['reason']})"
            return f"{label} {pct(blk['value'])} ({pp(blk['delta_pp'])} {cmp_txt})"

        lines = [f"{v['brand']}, {self._scope_desc(p, env)}, {p.period_label}:"]
        order = [("organic first-screen share", org), ("sponsored first-screen share", spo)]
        if focus == "sponsored":
            order.reverse()
        lines.append("; ".join(m(a, b) for a, b in order) + ".")
        if focus is None:
            lines.append(f"On the first screen in {pct(v['presence']['value'])} of measured searches; "
                         f"first-screen in-stock rate {pct(v['in_stock_rate']['value'])}. "
                         f"Best organic position: {v['best_organic_position']['display']}.")
        if len(p.keywords) != 1 and v["by_keyword"] and focus is None:
            moves = [r for r in v["by_keyword"] if r["organic_share"]["delta_pp"] is not None]
            if moves:
                worst = min(moves, key=lambda r: r["organic_share"]["delta_pp"] * r["weight"])
                if worst["organic_share"]["delta_pp"] < 0:
                    lines.append(f"Biggest volume-weighted organic drop: '{worst['keyword']}' "
                                 f"{pct(worst['organic_share']['value'])} ({pp(worst['organic_share']['delta_pp'])}).")
        lines.append(self._cov_sentence(env))
        lines += self._caveat_lines(env)
        return " ".join(lines)

    def _a_combined(self, p, calls):
        head = ("We don't combine organic and sponsored into one number: sponsored slots are rented and disappear "
                "the day the ad budget stops, so a single total hides how much visibility is owned. Here they are "
                "separately.")
        return head + " " + self._a_visibility(p, calls, focus="both")

    def _a_trend(self, p, calls):
        D = self.ops.data
        start = p.start
        if p.notes and p.period_label.startswith("this week"):   # no period given: show the whole series
            start = D.days[0]
            p.notes = [f"No period given, so this shows every day in the data ({start} to {p.end})."]
        out = []
        for metric, label in (("organic_share", "Organic first-screen share"),
                              ("sponsored_share", "Sponsored first-screen share")):
            if p.focus and not metric.startswith(p.focus):
                continue
            env = self._call(calls, "daily_series", start=start, end=p.end, metric=metric,
                             keywords=p.keywords or None, stores=p.stores or None, city=p.city, brand=p.brand)
            lt = env["value"]["latest"]
            prev = lt["previous_7_days"]
            if lt["value"] is None:
                out.append(f"{label} on {lt['day']}: —, not measured.")
                continue
            direction = {"up": "up", "down": "down", "flat": "flat"}.get(lt["direction"], "not comparable")
            s = f"{label} on {lt['day']}: {pct(lt['value'])}, {direction}"
            if prev["start"]:
                s += f" ({pp(lt['delta_pp'])} vs the {prev['start']} to {prev['end']} mean of {pct(prev['value'])})"
            pts = [x for x in env["value"]["points"] if x["value"] is not None]
            if pts:
                lo, hi = min(pts, key=lambda x: x["value"]), max(pts, key=lambda x: x["value"])
                s += f"; range {pct(lo['value'])} ({lo['day']}) to {pct(hi['value'])} ({hi['day']})"
            unm = [x["day"] for x in env["value"]["points"] if x["value"] is None]
            if unm:
                s += f"; not measured on {', '.join(unm)}"
            out.append(s + ".")
        lines = [f"{p.brand}, {self._scope_desc(p)}:"] + out
        lines.append(self._cov_sentence(calls[-1]))
        return " ".join(lines)

    def _top(self, p, calls, by, what):
        b0, b1 = self._baseline(p.start, p.end)
        if not b0:
            raise ScopeError(f"there is no earlier period in the data to compare {p.start} to {p.end} with")
        env = self._call(calls, "top_changes", a_start=p.start, a_end=p.end, b_start=b0, b_end=b1, by=by, n=3,
                         brand=p.brand)
        v = env["value"]

        def name(r):
            if by == "store":
                return f"{r['name']} ({r['store_id']}, {r['city']})"
            if by == "keyword":
                return f"'{r['keyword']}'"
            return f"'{r['keyword']}' at {r['name']} ({r['store_id']})"

        if not v["drops"]:
            s = f"No {what} lost organic first-screen share for {p.brand} between {b0} to {b1} and {p.start} to {p.end}."
        else:
            r = v["drops"][0]
            o = r["organic_share"]
            s = (f"The {what} that lost the most organic first-screen share for {p.brand}, {p.start} to {p.end} vs "
                 f"{b0} to {b1}: {name(r)}, {pct(o['b'])} to {pct(o['a'])} ({pp(o['delta_pp'])}).")
            rest = v["drops"][1:]
            if rest:
                s += " Next: " + "; ".join(f"{name(x)} {pp(x['organic_share']['delta_pp'])}" for x in rest) + "."
            spo = r["sponsored_share"]
            if spo["delta_pp"] is not None:
                s += f" Its sponsored share moved {pp(spo['delta_pp'])} ({pct(spo['b'])} to {pct(spo['a'])})."
            ca = r["coverage_a"]
            s += f" Coverage there: {ca['measured_obs']} of {ca['expected_obs']} searches measured."
        if v["not_comparable"]:
            s += " Not comparable (not measured): " + ", ".join(
                str(x.get("store_id") or x.get("keyword")) for x in v["not_comparable"][:5]) + "."
        return s + " " + self._cov_sentence(env, "Overall coverage")

    def _a_top_store(self, p, calls):
        return self._top(p, calls, "store", "store")

    def _a_top_keyword(self, p, calls):
        return self._top(p, calls, "keyword", "keyword")

    def _a_top_keyword_store(self, p, calls):
        return self._top(p, calls, "keyword_store", "keyword and store")

    def _a_competitors(self, p, calls):
        if p.keywords:
            return self._slots(p, calls)
        out = [f"First-screen share by brand, {self._scope_desc(p)}, {p.period_label}:"]
        for kind in ("organic", "sponsored"):
            if p.focus and p.focus != kind:
                continue
            env = self._call(calls, "competitors", start=p.start, end=p.end, stores=p.stores or None, city=p.city,
                             kind=kind, n=6)
            v = env["value"]
            ranks = "; ".join(f"{b['brand']} {pct(b['value'])} ({pp(b['delta_pp'])})" for b in v["brands"][:4])
            out.append(f"{kind.capitalize()} (vs {v['comparison']['start']} to {v['comparison']['end']}): {ranks}.")
            g = next((b for b in v["gainers"] if not b["is_default_brand"]), None)
            if g:
                since = (g.get("since") or {}).get("since")
                out.append(f"Biggest {kind} gainer: {g['brand']} {pp(g['delta_pp'])}"
                           + (f", above its previous-period maximum every measured day since {since} (heuristic)"
                              if since else "") + ".")
        out.append(self._cov_sentence(calls[-1]))
        return " ".join(out)

    def _slots(self, p, calls, brand_focus=None):
        k = p.keywords[0]
        b0, b1 = self._baseline(p.start, p.end)
        if not b0:
            raise ScopeError(f"there is no earlier period in the data to compare {p.start} to {p.end} with")
        env = self._call(calls, "slot_changes", keyword=k, a_start=p.start, a_end=p.end, b_start=b0, b_end=b1,
                         store=p.stores[0] if p.stores else None, city=p.city)
        v = env["value"]
        where = self._scope_desc(p, None).replace(f"'{k}', ", "")
        out = [f"'{k}' ({where}), {p.start} to {p.end} vs {b0} to {b1}:"]
        for kind in ("organic", "sponsored"):
            rows = v[kind]
            if brand_focus:
                rows = [r for r in rows if r["brand"] == brand_focus]
                for r in rows:
                    since = (r.get("since") or {}).get("since")
                    s = (f"{r['brand']} {kind} share {pct(r['b'])} to {pct(r['a'])} ({pp(r['delta_pp'])})")
                    if since:
                        s += (f"; above its {b0} to {b1} maximum of {pct(r['since']['comparison_max'])} on every "
                              f"measured day since {since} (heuristic)")
                    elif r["delta_pp"] is not None and r["delta_pp"] > 0:
                        s += "; not above its earlier maximum on the latest day, so no 'since' date"
                    out.append(s + ".")
                continue
            gain = [r for r in rows if (r["delta_pp"] or 0) > 0][:3]
            us = next((r for r in rows if r["is_default_brand"]), None)
            s = f"{kind.capitalize()} gains: " + ("; ".join(
                f"{r['brand']} {pp(r['delta_pp'])} (now {pct(r['a'])}"
                + (f", ahead since {r['since']['since']}" if (r.get('since') or {}).get('since') else "") + ")"
                for r in gain) if gain else "none")
            if us:
                s += f". {us['brand']}: {pct(us['b'])} to {pct(us['a'])} ({pp(us['delta_pp'])})"
            out.append(s + ".")
        out.append(self._cov_sentence(env))
        return " ".join(out)

    def _a_since(self, p, calls):
        D = self.ops.data
        brand = p.other_brand
        if not p.keywords:
            # no keyword: brand-level 'since' from competitors
            out = []
            for kind in ("organic", "sponsored"):
                env = self._call(calls, "competitors", start=p.start, end=p.end, city=p.city,
                                 stores=p.stores or None, kind=kind, n=len(D.brands))
                rows = [b for b in env["value"]["brands"] if b["brand"] == (brand or env["value"]["top_gainer"])]
                for r in rows:
                    since = (r.get("since") or {}).get("since")
                    out.append(f"{r['brand']} {kind} first-screen share {pct(r['value'])} ({pp(r['delta_pp'])} vs "
                               f"{env['value']['comparison']['start']} to {env['value']['comparison']['end']})"
                               + (f", above its earlier maximum every measured day since {since} (heuristic)"
                                  if since else ", no 'since' date (not above its earlier maximum)") + ".")
            out.append(self._cov_sentence(calls[-1]))
            return " ".join(out)
        if not brand:
            return self._slots(p, calls)
        return self._slots(p, calls, brand_focus=brand)

    def _a_stock(self, p, calls):
        env = self._call(calls, "stock_issues", start=p.start, end=p.end, stores=p.stores or None, brand=p.brand)
        v = env["value"]
        if not v["alerts"] and not v["watch"]:
            s = (f"No persistent {v['brand']} stock-outs as of {v['anchor_day']} (rule: out of stock in every listing "
                 f"on 3+ consecutive observed days).")
        else:
            parts = []
            for i in v["alerts"]:
                parts.append(f"ALERT: {i['title']} ({i['product_id']}) out of stock at {i['store_name']} "
                             f"({i['store_id']}, {i['city']}) since {i['since']}, {i['streak_observed_days']} observed "
                             f"days in a row; listed on {', '.join(i['keywords'])}")
            for i in v["watch"]:
                parts.append(f"watch: {i['title']} ({i['product_id']}) at {i['store_name']} ({i['store_id']}) out of "
                             f"stock since {i['since']} ({i['streak_observed_days']} days)")
            s = f"Stock as of {v['anchor_day']}: " + ". ".join(parts) + "."
            if v["alerts"]:
                s += " Check stock before blaming competition for any drop there."
        return s + " " + self._cov_sentence(env)

    def _a_coverage(self, p, calls):
        env = self._call(calls, "coverage", start=p.start, end=p.end)
        v = env["value"]
        c = env["coverage"]
        bad_days = [d for d in v["days"] if d["verdict"] != "trusted"]
        s = (f"Data quality, {p.start} to {p.end}: {c['measured_obs']} of {c['expected_obs']} expected first-screen "
             f"searches measured ({c['weighted_coverage'] * 100:.1f}% volume-weighted). Day trust: "
             f"{v['verdict_counts']['trusted']} trusted, {v['verdict_counts']['degraded']} degraded, "
             f"{v['verdict_counts']['untrusted']} untrusted")
        if bad_days:
            s += " (" + "; ".join(f"{d['day']} {d['verdict']}{': ' + d['notes'] if d['notes'] else ''}"
                                  for d in bad_days[:5]) + ")"
        s += "."
        if v["not_measured"]:
            s += " Not measured: " + "; ".join(
                f"{n['store_id']} '{n['keyword']}' on {n['day']} ({n['status']}: {n['reason']})"
                for n in v["not_measured"][:6]) + (f" and {len(v['not_measured']) - 6} more" if len(v["not_measured"]) > 6 else "") + "."
        if v["deep_not_measured"]:
            s += (f" Positions 9+ not measured for {len(v['deep_not_measured'])} searches (first screen fine), e.g. "
                  + "; ".join(f"{n['store_id']} '{n['keyword']}' on {n['day']} ({n['reason']})"
                              for n in v["deep_not_measured"][:3]) + ".")
        for a in v["aliases"]:
            s += (f" {a['store_id']} ({a['name']}) returns the same results as {a['canonical_store_id']}; "
                  f"counted once, as {a['canonical_store_id']}.")
        if v["no_results_count"]:
            s += f" {v['no_results_count']} searches legitimately returned no results (share undefined there, not zero)."
        return s
