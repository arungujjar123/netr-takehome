"""B-01: every response classified into exactly one outcome (INTERFACES 4.1). Pure, no network."""
import copy
import json
import unittest

from part2.collector.limiter import RateLimiter
from part2.collector.validate import SearchRequest, classify_search, parse_retry_after
from part2.shared import contracts as c
from tests.part2.collector.fakeserver import DAY, page_body

REQ1 = SearchRequest("T1", "kw a", DAY, 1)
REQ2 = SearchRequest("T1", "kw a", DAY, 2)


def enc(d):
    return json.dumps(d).encode()


class ClassifyTest(unittest.TestCase):
    def body(self, page=1, total=12):
        return page_body("T1", "kw a", DAY, page, total)

    def check(self, body, outcome, req=REQ1, **kw):
        v = classify_search(req, 200, enc(body) if not isinstance(body, bytes) else body, **kw)
        self.assertEqual(v.outcome, outcome, v.detail)
        if outcome not in c.ACCEPTED_OUTCOMES:
            self.assertEqual(v.rows, [], "rejected responses carry no rows")
        return v

    def test_ok_page1_and_page2(self):
        v = self.check(self.body(), c.OK)
        self.assertEqual((v.total, v.has_next, len(v.rows)), (12, True, 8))
        v2 = self.check(self.body(2), c.OK, REQ2, page1_total=12)
        self.assertEqual([r["position"] for r in v2.rows], [9, 10, 11, 12])

    def test_valid_empty(self):
        v = self.check(self.body(total=0), c.VALID_EMPTY)
        self.assertEqual((v.total, v.rows), (0, []))

    def test_status_codes(self):
        for status, outcome in ((429, c.RATE_LIMITED), (500, c.SERVER_ERROR), (503, c.SERVER_ERROR),
                                (502, c.UPSTREAM_ERROR), (400, c.BAD_REQUEST), (404, c.BAD_REQUEST),
                                (302, c.MALFORMED)):
            self.assertEqual(classify_search(REQ1, status, b"{}").outcome, outcome, status)
        self.assertEqual(classify_search(REQ1, None, None, "timeout").outcome, c.TIMEOUT)
        self.assertEqual(classify_search(REQ1, None, None, "network_error").outcome, c.NETWORK_ERROR)

    def test_soft_empty_is_not_an_empty_search(self):
        b = self.body(total=0)
        del b["total"]
        self.check(b, c.SOFT_EMPTY)
        b = self.body()
        del b["total"]
        b["results"], b["has_next"] = [], False
        self.check(b, c.SOFT_EMPTY)

    def test_identity_mismatch(self):
        for key, val in (("store_id", "T2"), ("keyword", "kw b"), ("day", "2030-01-16"), ("page", 2)):
            b = self.body()
            b[key] = val
            self.check(b, c.STORE_MISMATCH)

    def test_malformed_variants(self):
        base = self.body()
        cases = {
            "not json": b"<html>oops",
            "not an object": enc([1, 2]),
        }
        for name, raw in cases.items():
            self.check(raw, c.MALFORMED)

        def mut(f):
            b = copy.deepcopy(base)
            f(b)
            return b
        variants = {
            "missing store_id": lambda b: b.pop("store_id"),
            "total is a string": lambda b: b.__setitem__("total", "12"),
            "total is bool": lambda b: b.__setitem__("total", True),
            "total too large": lambda b: b.__setitem__("total", c.MAX_TOTAL + 1),
            "negative total": lambda b: b.__setitem__("total", -1),
            "has_next inconsistent": lambda b: b.__setitem__("has_next", False),
            "has_next not bool": lambda b: b.__setitem__("has_next", 1),
            "too few rows": lambda b: b["results"].pop(),
            "results not list": lambda b: b.__setitem__("results", {}),
            "positions not contiguous": lambda b: b["results"][3].__setitem__("position", 99),
            "positions start wrong": lambda b: [r.__setitem__("position", r["position"] + 1) for r in b["results"]],
            "duplicate product_id": lambda b: b["results"][2].__setitem__("product_id", b["results"][1]["product_id"]),
            "price is float": lambda b: b["results"][0].__setitem__("price", 9.5),
            "in_stock is int": lambda b: b["results"][0].__setitem__("in_stock", 1),
            "missing brand": lambda b: b["results"][0].pop("brand"),
            "row not object": lambda b: b["results"].__setitem__(0, "x"),
        }
        for name, f in variants.items():
            with self.subTest(name):
                self.check(mut(f), c.MALFORMED)

    def test_page2_checks_against_page1(self):
        b = self.body(2)
        self.check(b, c.MALFORMED, REQ2, page1_total=20)           # total differs from page 1
        b20 = page_body("T1", "kw a", DAY, 2, 20)
        self.check(b20, c.OK, REQ2, page1_total=20)
        dup = {b20["results"][0]["product_id"]}
        self.check(b20, c.MALFORMED, REQ2, page1_total=20, seen_product_ids=dup)  # product repeated across pages

    def test_retry_after(self):
        self.assertEqual(parse_retry_after({"Retry-After": "3"}), 3.0)
        self.assertEqual(parse_retry_after({"retry-after": "2"}), 2.0)
        self.assertEqual(parse_retry_after({}, 1.0), 1.0)
        self.assertEqual(parse_retry_after({"Retry-After": "Wed, 21 Oct"}, 1.5), 1.5)


class LimiterTest(unittest.TestCase):
    def test_rate_and_pause(self):
        t = [0.0]
        lim = RateLimiter(10, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        for _ in range(21):
            lim.acquire()
        self.assertAlmostEqual(t[0], 2.0, delta=0.05)   # 1 initial token + 20 at 10/s
        lim.pause(3)
        start = t[0]
        lim.acquire()
        self.assertGreaterEqual(t[0] - start, 3.0)       # a 429 pauses every caller


if __name__ == "__main__":
    unittest.main()
