"""Offline tests for the Part 1 client/parser (no network). Run from part1_zepto/:
    python -m unittest discover -s tests -v
"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib import error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import client  # noqa: E402
import parse  # noqa: E402

SECRET = "COOKIE-SECRET-VALUE-123"
ENV = {"ZEPTO_COOKIE": SECRET, "ZEPTO_DEVICE_ID": "dev", "ZEPTO_SESSION_ID": "sess",
       "ZEPTO_USER_AGENT": "ua", "ZEPTO_XSRF_TOKEN": "xsrf", "ZEPTO_CSRF_SECRET": "csrf"}


class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status, self._b, self.headers = status, body, headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, headers=None):
    return error.HTTPError("u", code, "x", headers or {}, io.BytesIO(b""))


def item(name, brand, price=7600, oos=False, qty=3, sponsored=False, store="S1", vid=None):
    return {"productResponse": {
        "product": {"id": "p-" + name, "name": name, "brand": brand},
        "productVariant": {"id": vid or ("v-" + name), "formattedPacksize": "1 pc"},
        "discountedSellingPrice": price, "sellingPrice": price, "mrp": price + 100,
        "outOfStock": oos, "availableQuantity": qty, "storeId": store,
        "meta": {"tags": [{"type": "SPONSORED"}] if sponsored else []}}}


def page(items, term="chips", end=False, banner=True):
    layout = []
    if banner:
        layout.append({"widgetName": "BANNER", "data": {"resolver": {"data": {"items": [{"banner": 1}]}}}})
    layout.append({"widgetName": "SEARCHED_PRODUCTS", "data": {"resolver": {"data": {"items": items}}}})
    return {"layout": layout, "algoliaQueryID": term, "hasReachedEnd": end,
            "meta": {"qcl_meta": {"final_search_term": term}}}


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "req.jsonl"
        self.c = client.ZeptoClient(ENV, delay_range=(0, 0), log_path=self.log)

    def tearDown(self):
        self.tmp.cleanup()

    def test_waf_challenge_stops_without_retry(self):
        calls = []

        def fake(req, timeout):
            calls.append(1)
            return FakeResp(202, b"", {"x-amzn-waf-action": "challenge"})
        with mock.patch.object(client.request, "urlopen", fake):
            with self.assertRaises(client.ZeptoBlocked):
                self.c.call("GET", "/x")
        self.assertEqual(len(calls), 1)

    def test_403_stops_without_retry(self):
        calls = []

        def fake(req, timeout):
            calls.append(1)
            raise http_error(403)
        with mock.patch.object(client.request, "urlopen", fake):
            with self.assertRaises(client.ZeptoBlocked):
                self.c.call("GET", "/x")
        self.assertEqual(len(calls), 1)

    def test_transient_retried_at_most_twice(self):
        calls = []

        def fake(req, timeout):
            calls.append(1)
            raise http_error(503)
        with mock.patch.object(client.request, "urlopen", fake), mock.patch.object(client.time, "sleep"):
            with self.assertRaises(client.ZeptoError):
                self.c.call("GET", "/x")
        self.assertEqual(len(calls), 3)  # 1 try + 2 retries

    def test_store_headers_come_from_get_page_and_secrets_not_logged(self):
        gp = {"storeServiceableResponse": {"serviceable": True, "storeId": "P", "secondaryStoreIds": ["S"]}}
        serv = json.dumps({"version": "v1", "data": {"P": {"eta": 4}, "S": {"eta": 20}}})
        seen = []

        def fake(req, timeout):
            seen.append({k.lower(): v for k, v in req.header_items()})
            if "get_page" in req.full_url:
                return FakeResp(200, json.dumps(gp).encode(), {"store_serviceability": serv})
            return FakeResp(200, json.dumps(page([item("A", "Amul")])).encode())
        with mock.patch.object(client.request, "urlopen", fake):
            st = self.c.set_location(12.9, 77.6)
            self.c.search("chips", 0, "intent-1")
        self.assertEqual(st["store_ids"], ["P", "S"])
        self.assertNotIn("store_id", seen[0])  # no stale store sent to get_page
        h = seen[1]
        self.assertEqual((h["store_id"], h["store_ids"]), ("P", "P,S"))
        self.assertEqual(json.loads(h["store_etas"]), {"P": 4, "S": 20})
        self.assertEqual(h["store_serviceability"], serv)
        self.assertNotIn("request-signature", h)  # we never compute or replay it
        self.assertNotIn(SECRET, self.log.read_text(encoding="utf-8"))

    def test_term_matches(self):
        self.assertTrue(client.term_matches("chips", page([], "chips")))
        self.assertTrue(client.term_matches("Protein bar", page([], "protein bar")))
        r = page([], "panner"); r["meta"]["qcl_meta"]["final_search_term"] = "paneer"
        self.assertTrue(client.term_matches("panner", r))   # echo of the query, auto-corrected
        self.assertFalse(client.term_matches("paneer", page([], "protein bar")))


class ParseTests(unittest.TestCase):
    def test_rows_positions_fields_and_repeats(self):
        p0 = page([item("A", "Amul", sponsored=True), item("B", "Other", oos=True, qty=None)])
        # the same variant shown again organically on the next page (ad slot -> organic slot)
        p1 = page([item("A", "Amul", sponsored=False), item("C", "Amul", price=12345, store="S2")], end=True)
        pages = [{"page": 1, "crawled_at": "t1", "raw_file": "f1", "response": p1},
                 {"page": 0, "crawled_at": "t0", "raw_file": "f0", "response": p0}]
        rows, st = parse.rows_for_cell(pages, "Loc", "chips")
        # every listed slot is a row (decision 2026-12-05)
        self.assertEqual([r["position"] for r in rows], [1, 2, 3, 4])
        self.assertEqual(st["repeat_slots"], 1)
        a, b, a2, c = rows
        self.assertEqual((a["product"], a["sponsored"]), (a2["product"], "yes"))
        self.assertEqual((a2["sponsored"], a2["_raw_file"], a2["_raw_index"]), ("no", "f1", 0))
        self.assertEqual((a["sponsored"], a["price"], a["in stock"], a["units available"]), ("yes", "76.00", "yes", "3"))
        self.assertEqual((b["in stock"], b["units available"]), ("no", ""))
        self.assertEqual((c["price"], c["store_id"], c["_raw_file"], c["_raw_index"]), ("123.45", "S2", "f1", 1))
        self.assertEqual(c["product"], "C (1 pc)")


if __name__ == "__main__":
    unittest.main()
