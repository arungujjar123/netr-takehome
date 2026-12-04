"""The ask-box's tools are exactly the analytics ops (INTERFACES section 6). Nothing else is callable.

Schemas use the JSON-schema subset every provider accepts (lowercase types, no
additionalProperties/$ref), because Gemini's `parameters` field is an OpenAPI
subset (https://aistudio.google.com/api-reference/generate-content.md).
"""
from __future__ import annotations

import inspect
import json

from part2.analytics.ops import Ops, ScopeError

_DATE = {"type": "string", "description": "Absolute date YYYY-MM-DD inside the data range"}
_KWS = {"type": "array", "items": {"type": "string"}, "description": "Keywords to include (default: all)"}
_STORES = {"type": "array", "items": {"type": "string"},
           "description": "Store ids or names (default: all canonical stores). An aliased store (a duplicate of another store) is valid input: it is mapped to its canonical store and a caveat says so"}
_CITY = {"type": "string", "description": "City name (default: all cities)"}
_BRAND = {"type": "string", "description": "Brand (default Peakfuel)"}
_METRIC = {"type": "string", "enum": ["organic_share", "sponsored_share", "presence", "in_stock_rate"]}


def _obj(props, required):
    return {"type": "object", "properties": props, "required": required}


TOOL_SPECS = [
    {"name": "list_scope",
     "description": "Valid stores (with aliases), cities, keywords with monthly searches, brands, the data day range, "
                    "the latest data day and named periods (latest, this_week, last_week) as absolute dates. "
                    "Aliased stores are listed so you can name them; pass them to the other tools as usual.",
     "parameters": _obj({}, [])},
    {"name": "visibility",
     "description": "Brand visibility over a period: organic_share, sponsored_share, presence, in_stock_rate, best "
                    "organic position, each with baseline and delta_pp vs the comparison period (a single day is "
                    "compared with the previous 7 days, a longer period with the preceding period of equal length), "
                    "plus a per-keyword breakdown and coverage.",
     "parameters": _obj({"start": _DATE, "end": _DATE, "keywords": _KWS, "stores": _STORES, "city": _CITY,
                         "brand": _BRAND}, ["start", "end"])},
    {"name": "compare_periods",
     "description": "Compare period A (of interest) with period B (baseline), grouped by keyword, store, city or "
                    "not grouped. delta_pp = A - B.",
     "parameters": _obj({"a_start": _DATE, "a_end": _DATE, "b_start": _DATE, "b_end": _DATE,
                         "by": {"type": "string", "enum": ["keyword", "store", "city"]}, "brand": _BRAND},
                        ["a_start", "a_end", "b_start", "b_end"])},
    {"name": "top_changes",
     "description": "Largest organic-share drops and gains between period A and baseline B, ranked by "
                    "volume-weighted impact. Use for 'which store/keyword lost the most'. delta_pp = A - B.",
     "parameters": _obj({"a_start": _DATE, "a_end": _DATE, "b_start": _DATE, "b_end": _DATE,
                         "by": {"type": "string", "enum": ["keyword", "store", "keyword_store"]},
                         "n": {"type": "integer", "description": "How many (1-50, default 5)"}, "brand": _BRAND},
                        ["a_start", "a_end", "b_start", "b_end"])},
    {"name": "competitors",
     "description": "All brands' organic or sponsored first-screen share over a period, delta_pp vs the comparison "
                    "period, gainers/losers, and for gaining brands `since` (first day of their current run above "
                    "their comparison-period maximum; a heuristic).",
     "parameters": _obj({"start": _DATE, "end": _DATE, "keywords": _KWS, "stores": _STORES, "city": _CITY,
                         "kind": {"type": "string", "enum": ["organic", "sponsored"]},
                         "n": {"type": "integer", "description": "How many brands (default 5)"}},
                        ["start", "end"])},
    {"name": "slot_changes",
     "description": "For one keyword: which brands gained or lost organic and sponsored first-screen share between "
                    "period A and baseline B (delta_pp = A - B), organic slots per search, and `since` for gainers. "
                    "Use for 'who took our slots' and 'since when'.",
     "parameters": _obj({"keyword": {"type": "string"}, "a_start": _DATE, "a_end": _DATE, "b_start": _DATE,
                         "b_end": _DATE, "store": {"type": "string"}, "city": _CITY},
                        ["keyword", "a_start", "a_end", "b_start", "b_end"])},
    {"name": "stock_issues",
     "description": "Persistent stock-outs: a product out of stock in all its listings at a store on >= 3 "
                    "consecutive observed days ending on `end` (alert), exactly 2 (watch). Returns since-date and "
                    "keywords affected.",
     "parameters": _obj({"start": _DATE, "end": _DATE, "stores": _STORES, "brand": _BRAND}, ["start", "end"])},
    {"name": "daily_series",
     "description": "One value per day for a metric (null + reason on unmeasured days), with the latest day vs the "
                    "previous 7 days (delta_pp, direction). Use for 'up or down' and trends.",
     "parameters": _obj({"start": _DATE, "end": _DATE, "metric": _METRIC, "keywords": _KWS, "stores": _STORES,
                         "city": _CITY, "brand": _BRAND}, ["start", "end"])},
    {"name": "coverage",
     "description": "Data quality for a period: day trust verdicts, searches not measured (with reasons), searches "
                    "whose positions 9+ were not measured, store aliases, warnings.",
     "parameters": _obj({"start": _DATE, "end": _DATE}, ["start", "end"])},
]
TOOL_NAMES = [t["name"] for t in TOOL_SPECS]


def run_tool(ops: Ops, name: str, args: dict | None):
    """Execute one allowlisted op. Returns (envelope, error_message_or_None).
    Unknown args are dropped; a ScopeError becomes an error result the model must report honestly."""
    args = dict(args or {})
    if name not in TOOL_NAMES:
        return {"op": name, "args": args, "error": f"unknown tool {name!r}"}, f"unknown tool {name!r}"
    fn = getattr(ops, name)
    allowed = set(inspect.signature(fn).parameters)
    clean = {k: v for k, v in args.items() if k in allowed and v is not None and not k.startswith("_")}
    try:
        return fn(**clean), None
    except ScopeError as e:
        return {"op": name, "args": clean, "error": str(e), "kind": "scope"}, str(e)
    except TypeError as e:
        return {"op": name, "args": clean, "error": f"bad arguments: {e}"}, f"bad arguments: {e}"


def for_model(envelope: dict) -> dict:
    """What the LLM sees: the envelope minus the SQL text (shown to the user in the drawer instead)."""
    return {k: v for k, v in envelope.items() if k != "sql"}


def compact_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
