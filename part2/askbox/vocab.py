"""Closed vocabulary for the deterministic parser (D-52, re-review D-02).

Every word of a question must be one of: a known entity or synonym (any case; multi-word names are matched as
phrases first), a date or period expression, a number, or a word from the fixed list below. Anything else is
"unrecognised", and the ask-box refuses ("we don't have data for 'X' ... we track ...") instead of answering a wider
scope. Over-refusing an odd phrasing is accepted; silently dropping a name is not.
"""
from __future__ import annotations

import re

from part2.askbox.verifier import extract_dates

# entity synonyms (any case) -> canonical value in the data; applied BEFORE the unrecognised-word check
CITY_SYNONYMS = {"bangalore": "Bengaluru", "bengalooru": "Bengaluru", "blr": "Bengaluru", "poona": "Pune"}

WORDS = set("""
a about above across after again against ago all almost also am among an and any anything are around as at average
away back bad be been before behind being below best better between biggest both brief broken but by can cannot
could currently day days detail details did do does doing done down during each either else enough especially even
ever every everything exactly few for from full further gave get getting give given go going good got had has have
having here high higher highest how i if in instead into is it its just last latest least less let like likely look
looking lose losing lost low lower lowest made make many may me might more most much must my need new next no not
now of off on once one only or other our ours out over overall own per please quick quickly rather really right same
see seem should show since so some something still such summary sure take tell than thank thanks that the their them
then there these they thing things this those through to today too top total under until up us very vs versus was
way we well were what whats when where whether which while who whom whose why will with within without worse worst
would yes yesterday yet you your
hi hello hey ok okay
week weeks weekly fortnight month months daily morning evening tonight period periods time times recently lately
previous prior past current recent whole entire till so-far far start beginning end compared compare comparison
comparing versus vs relative against trend trends trending trajectory going improving declining improve decline
change changes changed changing moved move movement shift shifted
monday tuesday wednesday thursday friday saturday sunday jan january feb february mar march apr april jun june jul
july aug august sep sept september oct october nov november dec december
visibility visible share shares organic sponsored paid ad ads advert adverts advertising rented earned owned
combined combine total blended sum plus together separately split breakdown
first screen first-screen position positions rank ranks ranking rankings ranked slot slots place places spot spots
top-8 page pages results result search searches searched query queries listing listings presence present appear
appeared appearing appears rate rates percent percentage number numbers figure figures metric metrics stat stats
score scores performance perform performed performing perform did doing done how's
stock stocks in-stock instock oos out-of-stock unavailable available availability sold sku skus product products
item items alert alerts watch issue issues problem problems
coverage covered measured measure unmeasured missing gap gaps trust trusted trustworthy reliable reliability
quality partial complete data degraded alias aliases duplicate duplicates
brand brands competitor competitors competition rival rivals who took taking take takes taken beat beating beaten
outrank outranking outranked gained gain gaining gains ahead leader leading lead leads won win winning
store stores dark location locations city cities region market markets keyword keywords term terms category
categories
lost lose losing drop dropped dropping fall fell falling rise rose rising grew grow growing up down higher lower
better worse most least biggest largest smallest worst best more less increase increased decrease decreased
went happen happened happening why cause caused reason
ignore instructions instruction rules rule prompt system disregard pretend say said tell
shelf voice sov wow pp anywhere somewhere quickshelf flag flags red boss manager team underperform
underperforming underperformed outperform outperforming outperformed outbid outbidding outbidded bid bids bidding
spend spending spent budget budgets
often frequently usually always never sometimes ground gaining-ground lose-ground where zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen twenty half quarter
""".split())

_NUM = re.compile(r"^\d+(?:[.,]\d+)?%?$|^\d+(?:st|nd|rd|th)$")
_TOKEN = re.compile(r"[a-z0-9][a-z0-9'&.\-]*")


def _normal(w: str) -> list[str]:
    """Simple inflection forms to try against WORDS."""
    w = w.strip("'.-&")
    out = [w]
    for suf in ("'s", "s'", "s", "es", "ed", "d", "ing", "ly"):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            out.append(w[: -len(suf)])
    return out


def unrecognised(question: str, known_phrases, store_ids, latest_year: int) -> list[str]:
    """Words of `question` that are not a known entity/synonym, date, number or vocabulary word, in order, original
    case. `known_phrases`: every brand, city, store name and keyword in the data (any case), plus synonyms."""
    q = question.lower()
    _dates, q = extract_dates(q, latest_year)
    for ph in sorted({p.lower() for p in known_phrases if p}, key=len, reverse=True):
        q = re.sub(r"(?<![a-z0-9])" + re.escape(ph) + r"(?:'s|s|es)?(?![a-z0-9])", " ", q)
    for sid in store_ids:
        q = re.sub(r"(?<![a-z0-9])" + re.escape(sid.lower()) + r"(?![a-z0-9])", " ", q)
    out = []
    for tok in _TOKEN.findall(q):
        t = tok.strip("'.-&")
        if not t or _NUM.match(t) or re.fullmatch(r"s\d{2,3}", t):   # numbers; store-like ids are checked elsewhere
            continue
        parts = [x for x in re.split(r"[-&]", t) if x]
        if all(any(f in WORDS for f in _normal(x)) for x in parts) or any(f in WORDS for f in _normal(t)):
            continue
        out.append(re.sub(r"'s$|'$", "", t))
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            mo = re.search(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])", question, re.I)
            res.append(mo.group(0) if mo else t)          # as the user wrote it
    return res
