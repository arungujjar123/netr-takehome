"""C-01: every op checked against independent SQL on the fixture (INTERFACES sections 5-6).

The expected values come from part2/askbox/evals/indep_sql.py, which re-implements section 5 in SQL and
shares no code with part2/analytics. Scenario subjects come from the manifest or SQL at run time (D-25).
"""
import unittest

from part2.analytics.ops import METRICS, Ops, ScopeError
from part2.askbox.evals import indep_sql as X
from tests.part2.fixture_db import fixture

TOL = 1e-4      # ops round shares to 4 decimals


class OpsTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path, cls.manifest = fixture()
        cls.ops = Ops(cls.path)
        cls.conn = X.connect(cls.path)
        cls.P = X.periods(cls.conn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def close(self, got, want, msg=None):
        if want is None:
            self.assertIsNone(got, msg)
        else:
            self.assertIsNotNone(got, msg)
            self.assertAlmostEqual(got, want, delta=TOL, msg=msg)


class EnvelopeTest(OpsTestBase):
    def test_every_op_returns_the_envelope(self):
        a, b = self.P["this_week"], self.P["last_week"]
        kw = X.keywords_by_volume(self.conn)[0]
        envs = [
            self.ops.list_scope(),
            self.ops.visibility(*a),
            self.ops.compare_periods(a[0], a[1], b[0], b[1]),
            self.ops.top_changes(a[0], a[1], b[0], b[1], by="store"),
            self.ops.competitors(*a),
            self.ops.slot_changes(kw, a[0], a[1], b[0], b[1]),
            self.ops.stock_issues(*a),
            self.ops.daily_series(*a),
            self.ops.coverage(*a),
        ]
        for env in envs:
            self.assertEqual(set(env), {"op", "args", "scope", "value", "coverage", "caveats", "sql"}, env["op"])
            self.assertEqual(set(env["scope"]) - {"city"}, {"days", "stores", "keywords", "excluded_aliases"})
            for k in ("expected_obs", "measured_obs", "weighted_coverage"):
                self.assertIn(k, env["coverage"], env["op"])
            self.assertTrue(env["sql"] and all(s.lstrip().upper().startswith("SELECT") for s in env["sql"]))

    def test_aliases_excluded_from_scope(self):
        al = X.aliased_store(self.conn)
        self.assertIsNotNone(al, "fixture must contain an alias")
        env = self.ops.visibility(*self.P["this_week"])
        self.assertNotIn(al[0], env["scope"]["stores"])
        self.assertIn(al[1], env["scope"]["stores"])
        self.assertIn(al[0], env["scope"]["excluded_aliases"])

    def test_alias_argument_maps_to_canonical(self):
        alias, canon = X.aliased_store(self.conn)
        env = self.ops.visibility(self.P["D"], self.P["D"], stores=[alias])
        self.assertEqual(env["args"]["stores"], [canon])
        self.assertEqual(env["scope"]["stores"], [canon])
        self.assertIn(alias, env["scope"]["excluded_aliases"])
        self.assertTrue(any(alias in c and canon in c and "reported once" in c for c in env["caveats"]))
        same = self.ops.visibility(self.P["D"], self.P["D"], stores=[canon])
        self.assertEqual(env["value"]["organic_share"], same["value"]["organic_share"])


class MetricTest(OpsTestBase):
    def test_visibility_matches_independent_sql_all_scopes(self):
        a = self.P["this_week"]
        kws = X.keywords_by_volume(self.conn)
        scopes = [dict(), dict(city=X.cities(self.conn)[0]), dict(city=X.cities(self.conn)[-1]),
                  dict(keywords=[kws[0]]), dict(keywords=kws[:3]), dict(stores=X.canonical_stores(self.conn)[:2])]
        for sc in scopes:
            for days in (a, (self.P["D"], self.P["D"]), (self.P["first"], self.P["last"])):
                env = self.ops.visibility(days[0], days[1], **sc)
                for m in METRICS:
                    want = X.metric(self.conn, m, days[0], days[1], "Peakfuel", sc.get("keywords"),
                                    sc.get("stores"), sc.get("city"))
                    self.close(env["value"][m]["value"], want, f"{m} {days} {sc}")
                e, me, wc = X.coverage(self.conn, days[0], days[1], sc.get("keywords"), sc.get("stores"),
                                       sc.get("city"))
                self.assertEqual(env["coverage"]["expected_obs"], e, sc)
                self.assertEqual(env["coverage"]["measured_obs"], me, sc)
                self.close(env["coverage"]["weighted_coverage"], wc)

    def test_other_brand_and_deltas(self):
        a, D = self.P["this_week"], self.P["D"]
        for brand in X.brands(self.conn):
            env = self.ops.visibility(a[0], a[1], brand=brand)
            b = self.P["last_week"]
            for m in ("organic_share", "sponsored_share"):
                va = X.metric(self.conn, m, a[0], a[1], brand)
                vb = X.metric(self.conn, m, b[0], b[1], brand)
                self.close(env["value"][m]["value"], va)
                self.assertAlmostEqual(env["value"][m]["delta_pp"], round((va - vb) * 100, 2), delta=0.011)
        # single day: compared with the previous 7 days (section 5 'trend')
        env = self.ops.visibility(D, D)
        base = X.metric(self.conn, "organic_share", X.shift(D, -7), X.shift(D, -1))
        self.close(env["value"]["organic_share"]["baseline"], base)
        self.assertEqual(env["value"]["comparison"]["start"], X.shift(D, -7))

    def test_per_keyword_rows_sorted_by_volume_and_match_sql(self):
        a = self.P["this_week"]
        env = self.ops.visibility(*a)
        rows = env["value"]["by_keyword"]
        self.assertEqual([r["keyword"] for r in rows], X.keywords_by_volume(self.conn))
        for r in rows:
            self.close(r["organic_share"]["value"],
                       X.metric(self.conn, "organic_share", a[0], a[1], keywords=[r["keyword"]]), r["keyword"])
            e, me, _ = X.coverage(self.conn, a[0], a[1], [r["keyword"]])
            self.assertEqual((r["coverage"]["expected_obs"], r["coverage"]["measured_obs"]), (e, me))

    def test_compare_and_top_changes_by_store(self):
        a, b = self.P["this_week"], self.P["last_week"]
        env = self.ops.compare_periods(a[0], a[1], b[0], b[1], by="store")
        drops = X.store_drops(self.conn, a, b)
        for g in env["value"]["groups"]:
            self.assertAlmostEqual(g["organic_share"]["delta_pp"], drops[g["store_id"]], delta=0.011)
        tc = self.ops.top_changes(a[0], a[1], b[0], b[1], by="store", n=3)
        worst = min(drops, key=drops.get)
        self.assertEqual(tc["value"]["drops"][0]["store_id"], worst)

    def test_daily_series_matches_sql(self):
        f, l = self.P["first"], self.P["last"]
        city = X.cities(self.conn)[0]
        env = self.ops.daily_series(f, l, metric="sponsored_share", city=city)
        for p in env["value"]["points"]:
            self.close(p["value"], X.metric(self.conn, "sponsored_share", p["day"], p["day"], city=city), p["day"])

    def test_competitors_gainer_and_since_match_sql(self):
        a, b = self.P["this_week"], self.P["last_week"]
        for city in X.cities(self.conn):
            for kind in ("organic", "sponsored"):
                env = self.ops.competitors(a[0], a[1], city=city, kind=kind, n=10)
                g = X.biggest_gainer(self.conn, kind, a, b, city=city)
                gainers = [x for x in env["value"]["gainers"] if not x["is_default_brand"]]
                if g is None or g[1] <= 0:
                    continue
                self.assertEqual(gainers[0]["brand"], g[0], (city, kind))
                a_days = [d for d in X.days(self.conn) if a[0] <= d <= a[1]]
                b_days = [d for d in X.days(self.conn) if b[0] <= d <= b[1]]
                want = X.since(self.conn, f"{kind}_share", g[0], a_days, b_days, city=city)
                self.assertEqual(gainers[0]["since"]["since"], want, (city, kind))

    def test_slot_changes_since_matches_sql(self):
        a, b = self.P["this_week"], self.P["last_week"]
        brand, kw, kind, _ = X.gaining_brand_keyword(self.conn, a, b)
        env = self.ops.slot_changes(kw, a[0], a[1], b[0], b[1])
        row = next(r for r in env["value"][kind] if r["brand"] == brand)
        a_days = [d for d in X.days(self.conn) if a[0] <= d <= a[1]]
        b_days = [d for d in X.days(self.conn) if b[0] <= d <= b[1]]
        self.assertEqual((row.get("since") or {}).get("since"),
                         X.since(self.conn, f"{kind}_share", brand, a_days, b_days, keywords=[kw]))
        self.assertEqual(env["value"][f"top_gainer_{kind}"] if row["is_default_brand"] is False else brand, brand)

    def test_stock_issues_match_sql(self):
        D = self.P["D"]
        env = self.ops.stock_issues(self.P["this_week"][0], D)
        want = X.stock_streaks(self.conn, D)
        got = {(i["product_id"], i["store_id"]): (i["streak_observed_days"], i["since"], i["level"])
               for i in env["value"]["alerts"] + env["value"]["watch"]}
        self.assertEqual({k: v[:2] for k, v in got.items()}, want)
        for k, (n, _since, level) in got.items():
            self.assertEqual(level, "alert" if n >= 3 else "watch")

    def test_coverage_lists_every_unmeasured_cell(self):
        f, l = self.P["first"], self.P["last"]
        env = self.ops.coverage(f, l)
        got = {(c["store_id"], c["keyword"], c["day"], c["status"]) for c in env["value"]["not_measured"]}
        want = {tuple(r) for r in X.not_measured_cells(self.conn, f, l)}
        self.assertTrue(want, "fixture must contain unmeasured cells")
        self.assertEqual(got, want)
        verdicts = dict(self.conn.execute("SELECT day, verdict FROM day_trust").fetchall())
        self.assertEqual({d["day"]: d["verdict"] for d in env["value"]["days"]}, verdicts)


class NullNotZeroTest(OpsTestBase):
    """Failed, suspicious and not_collected cells: value null with a reason, never 0 (section 5)."""

    def test_unmeasured_cells_are_null_with_reason(self):
        statuses = {"failed", "suspicious", "not_collected"}
        cases = [c for c in self.manifest["cases"] if c["expected_status"] in statuses]
        self.assertEqual({c["expected_status"] for c in cases}, statuses)
        for c in cases:
            s = self.ops._store_id(c["store_id"])
            canon = self.ops.data.stores[s]["canonical_store_id"]
            env = self.ops.visibility(c["day"], c["day"], keywords=[c["keyword"]], stores=[canon])
            for m in METRICS:
                self.assertIsNone(env["value"][m]["value"], (c, m))
                self.assertTrue(env["value"][m]["reason"], (c, m))
            self.assertEqual(env["coverage"]["measured_obs"], 0)
            self.assertEqual(env["value"]["best_organic_position"]["value"], None)
            self.assertIn("not measured", env["value"]["best_organic_position"]["display"])
            cells = env["coverage"]["not_measured"]
            self.assertEqual([(x["store_id"], x["keyword"], x["day"], x["status"]) for x in cells],
                             [(canon, c["keyword"], c["day"], c["expected_status"])])
            self.assertTrue(any("not measured" in cv for cv in env["caveats"]), env["caveats"])
            ds = self.ops.daily_series(c["day"], c["day"], keywords=[c["keyword"]], stores=[canon])
            self.assertIsNone(ds["value"]["points"][0]["value"])
            self.assertTrue(ds["value"]["points"][0]["reason"])

    def test_valid_empty_is_measured_but_share_undefined(self):
        s, k, d = self.manifest["valid_empty"][0]
        env = self.ops.visibility(d, d, keywords=[k], stores=[s])
        self.assertEqual(env["coverage"]["measured_obs"], 1)
        self.assertIsNone(env["value"]["organic_share"]["value"])
        self.assertTrue(any("no results" in c for c in env["caveats"]))

    def test_partial_cell_first_screen_counts_deep_flagged(self):
        case = next(c for c in self.manifest["cases"] if c["case"] == "persistent_502")
        env = self.ops.visibility(case["day"], case["day"], keywords=[case["keyword"]], stores=[case["store_id"]])
        self.assertEqual(env["coverage"]["measured_obs"], 1)
        self.assertIsNotNone(env["value"]["organic_share"]["value"])
        self.assertEqual(env["coverage"]["deep_not_measured_count"], 1)
        self.assertTrue(any("positions 9+ not measured" in c for c in env["caveats"]))


class ValidationTest(OpsTestBase):
    def test_scope_errors(self):
        D, f, l = self.P["D"], self.P["first"], self.P["last"]
        scope = self.ops.list_scope()["value"]
        fake_city = "Atlantis"
        fake_brand = "Zzbrand"
        self.assertNotIn(fake_city, scope["cities"])
        self.assertNotIn(fake_brand, scope["brands"])
        bad = [
            lambda: self.ops.visibility(X.shift(l, 1), X.shift(l, 1)),
            lambda: self.ops.visibility(X.shift(f, -1), D),
            lambda: self.ops.visibility(D, f),
            lambda: self.ops.visibility("yesterday", D),
            lambda: self.ops.visibility(D, D, city=fake_city),
            lambda: self.ops.visibility(D, D, brand=fake_brand),
            lambda: self.ops.visibility(D, D, keywords=["no such keyword"]),
            lambda: self.ops.visibility(D, D, stores=["S999"]),
            lambda: self.ops.competitors(D, D, kind="both"),
            lambda: self.ops.daily_series(D, D, metric="combined"),
            lambda: self.ops.top_changes(D, D, f, f, n=0),
        ]
        for fn in bad:
            with self.assertRaises(ScopeError):
                fn()

    def test_list_scope_periods_anchor_on_latest_data_day(self):
        v = self.ops.list_scope()["value"]
        self.assertEqual(v["days"]["latest_data_day"], self.P["D"])
        self.assertEqual(v["periods"]["this_week"], list(self.P["this_week"]))
        self.assertEqual(v["periods"]["last_week"], list(self.P["last_week"]))
        self.assertEqual(sorted(v["brands"]), X.brands(self.conn))
        self.assertEqual(v["cities"], X.cities(self.conn))

    def test_case_insensitive_inputs(self):
        D = self.P["D"]
        city = X.cities(self.conn)[0]
        kw = X.keywords_by_volume(self.conn)[0]
        a = self.ops.visibility(D, D, city=city.upper(), keywords=[kw.upper()], brand="peakfuel")
        b = self.ops.visibility(D, D, city=city, keywords=[kw], brand="Peakfuel")
        self.assertEqual(a["value"]["organic_share"], b["value"]["organic_share"])



class CompetitorStockTest(OpsTestBase):
    """D-49: only the default brand's products can be an 'alert'. A competitor's >= 3-day stock-out is 'watch',
    flagged competitor=true with a context note. Expectations from independent SQL (indep_sql.stock_streaks)."""

    def test_competitor_streaks_are_watch_not_alert(self):
        P = self.P
        v = self.ops.stock_issues(P["first"], P["last"], brand="all")["value"]
        items = {(i["product_id"], i["store_id"]): i for i in v["alerts"] + v["watch"]}
        default = "Peakfuel"
        competitors = [b for b in X.brands(self.conn) if b != default]
        long_comp = {k: n for b in competitors for k, (n, _s) in X.stock_streaks(self.conn, P["D"], brand=b).items()
                     if n >= 3}
        self.assertTrue(long_comp, "fixture must contain a competitor stock-out of >= 3 days")
        for key, n in long_comp.items():
            it = items[key]
            self.assertEqual((it["level"], it["competitor"]), ("watch", True), key)
            self.assertIn("competitor stock is context", it["note"])
        for it in v["alerts"]:
            self.assertEqual((it["brand"], it["competitor"]), (default, False))
        own = {k for k, (n, _s) in X.stock_streaks(self.conn, P["D"], brand=default).items() if n >= 3}
        self.assertEqual({(i["product_id"], i["store_id"]) for i in v["alerts"]}, own)
        self.assertEqual(self.ops.stock_issues(P["first"], P["last"])["value"]["alert_count"], len(own))


class DisplayStringTest(unittest.TestCase):
    """R-05: display strings the LLM copies verbatim. Pure function, neutral input."""

    def test_add_displays(self):
        from part2.analytics.ops import add_displays
        v = add_displays({"organic_share": {"value": 0.3295, "baseline": 0.3726, "delta_pp": -4.31},
                          "best_organic_position": {"value": 2, "display": "2"},
                          "rows": [{"keyword": "kw-a", "a": 0.0659, "b": 0.0781, "delta_pp": 0.0}],
                          "latest": {"value": 1.0, "first_to_last_delta_pp": 2.5},
                          "coverage": {"expected_obs": 20, "measured_obs": 19, "weighted_coverage": 0.95}})
        self.assertEqual(v["organic_share"]["value_display"], "33.0%")
        self.assertEqual(v["organic_share"]["baseline_display"], "37.3%")
        self.assertEqual(v["organic_share"]["delta_display"], "\u22124.3 pp")
        self.assertEqual(v["best_organic_position"], {"value": 2, "display": "2"})   # integers untouched
        self.assertEqual((v["rows"][0]["a_display"], v["rows"][0]["delta_display"]), ("6.6%", "\u00b10.0 pp"))
        self.assertEqual((v["latest"]["value_display"], v["latest"]["first_to_last_delta_display"]), ("100.0%", "+2.5 pp"))
        self.assertEqual(v["coverage"]["display"], "19 of 20 searches measured (95.0% volume-weighted)")
        self.assertNotIn("value_display", v["coverage"])

if __name__ == "__main__":
    unittest.main()
