"""etl/funnel_daily.py (pure shaping) and app/funnel.py (columns: ratios of sums, NULL is not zero)."""
import datetime as dt
from pathlib import Path

from app import funnel as F
from etl import funnel_daily as J

D = dt.date
ROOT = Path(__file__).resolve().parents[1]


def feed_row(day, cid, ncp, ncv, spend=100.0):
    return (day, cid, "name", spend, 9.0, 900.0, ncp, ncv, 5.0)


def test_month_chunks():
    assert J.month_chunks(D(2026, 1, 30), D(2026, 3, 2)) == [(D(2026, 1, 30), D(2026, 1, 31)), (D(2026, 2, 1), D(2026, 2, 28)), (D(2026, 3, 1), D(2026, 3, 2))]


def test_build_places_campaigns_by_account_and_never_zero_fills_an_uncovered_day():
    meta = {(D(2026, 11, 1), "Lonvera Main"): [1000.0, 10, 5, 4, 2, 7], (D(2026, 11, 2), "Lonvera Main"): [900.0, 10, 5, 4, 2, 6]}
    feed = [feed_row(D(2026, 11, 1), "a", 3, 200.5), feed_row(D(2026, 11, 1), "a", 1, 50), feed_row(D(2026, 11, 1), "zzz", 7, 70)]
    rows, stats = J.build(meta, {"a": ("Lonvera Main", "vita-bull")}, feed, D(2026, 11, 1), D(2026, 11, 2))
    got = {(r[0], r[1]): r for r in rows}
    assert len(rows) == 4
    assert got[(D(2026, 11, 1), "Lonvera Main")][7:] == (4.0, 250.5, 7)
    assert got[(D(2026, 11, 1), "Lonvera BackUp")][2:] == (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert got[(D(2026, 11, 2), "Lonvera Main")][7:] == (None, None, 6)       # an uncovered feed day keeps Meta's own purchases
    assert stats == {"unplaced_feed_spend": 100.0, "unplaced_nc_purchases": 7.0, "days_without_feed": ["2026-11-02"]}


def day(d, nc=2.0):
    return {"day": d, "spend": 100.0, "impressions": 2000, "link_clicks": 40, "landing_page_views": 30, "add_to_carts": 6,
            "nc_purchases": nc, "nc_revenue": None if nc is None else 150.0}


def test_column_ratios_come_from_sums():
    frame = {D(2026, 11, i): day(D(2026, 11, i)) for i in (1, 2)}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2))["m"]
    assert (m["cpm"], m["ctr"], m["click_to_page_view"], m["atc_rate"], m["atc_to_purchase"]) == (50.0, 0.02, 0.75, 0.2, 2 / 6)
    assert (m["cpa"], m["aov"], m["nc_roas"], m["cost_per_atc"], m["cost_per_page_view"]) == (50.0, 75.0, 1.5, 100 / 6, 100 / 30)


def test_column_with_a_missing_day_is_blank_and_a_missing_feed_blanks_only_new_customer_rows():
    frame = {D(2026, 11, 1): day(D(2026, 11, 1)), D(2026, 11, 2): day(D(2026, 11, 2), nc=None)}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2))["m"]
    assert m["spend"] == 200.0 and m["nc_purchases"] is None and m["cpa"] is None and m["nc_roas"] is None and m["atc_to_purchase"] is None
    gap = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 3))
    assert not gap["complete"] and all(v is None for v in gap["m"].values())


def test_range_labels():
    assert F._range_label(D(2026, 11, 1), D(2026, 11, 29)) == "Nov 1-29"
    assert F._range_label(D(2026, 10, 28), D(2026, 11, 3)) == "Oct 28 - Nov 3"
    assert F._range_label(D(2026, 12, 1), D(2026, 12, 1)) == "Dec 1"


def test_run_etl_sh_has_nonfatal_funnel_step():
    s = (ROOT / "scripts" / "deploy" / "run_etl.sh").read_text()
    assert 'python -m etl.funnel_daily || echo' in s and s.index("etl.upstack_daily ||") < s.index("etl.funnel_daily ||")


def test_drivers_add_up_to_the_change_in_nc_roas():
    def col(spend, imp, clicks, lpv, atc, ncp, ncv):
        frame = {D(2026, 11, 1): {"day": D(2026, 11, 1), "spend": spend, "impressions": imp, "link_clicks": clicks, "landing_page_views": lpv, "add_to_carts": atc,
                                  "nc_purchases": ncp, "nc_revenue": ncv}}
        return F.column(frame, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))
    a, b = col(1000, 20000, 500, 400, 50, 10, 700), col(1200, 21000, 640, 500, 55, 9, 640)
    d = F.drivers(b, a, "before")
    assert set(d["terms"]) == {k for k, _, _ in F.DRIVERS} and abs(sum(d["terms"].values()) - d["change"]) < 1e-12
    assert abs(d["change"] - (640 / 1200 - 700 / 1000)) < 1e-12 and d["biggest"] == max(d["terms"], key=lambda k: abs(d["terms"][k]))
    assert d["terms"]["cpm"] < 0                                          # cost per 1,000 impressions rose (50.0 to 57.1): that takes return away
    nothing = F.drivers(b, col(0, 0, 0, 0, 0, 0, 0), "before")
    assert nothing["change"] is None and nothing["terms"] is None


def test_target_is_the_best_finished_month():
    frame = {}
    for mon, rev in ((1, 90), (2, 150), (3, 400)):
        a = D(2026, mon, 1)
        for i in range(31):
            x = a + dt.timedelta(days=i)
            if x.month == mon and x <= D(2026, 3, 20):
                frame[x] = {**day(x), "nc_revenue": float(rev)}
    got = F.month_targets(frame, D(2026, 3, 20))
    assert [c["key"] for c in got] == ["2026-01", "2026-02"]               # the open month is never a target, however good it looks
    assert max(got, key=lambda c: c["m"]["nc_roas"])["key"] == "2026-02"


def test_campaign_names_place_one_product_or_mixed():
    for name, want in (("VitaBull_WW_Scaling_CostCaps_CBO - Relaunch", "vita-bull"), ("Vital Bull TOF", "vita-bull"), ("BeefLiver_WW_Scaling_tROAS_CBO_7DC", "beef-liver"),
                       ("Beef Liver Testing", "beef-liver"), ("BoneFlex_WW_Scaling_CostCaps_CBO_1DC", "boneflex"), ("Boneflex SCALE (WW) - 7DC", "boneflex"),
                       ("All_WW_Testing_CostCaps_ABO_1DC", "mixed"), ("BM | TOF | Creative Testing", "mixed"), ("Beef Liver + Boneflex bundle", "mixed"), ("", "mixed")):
        assert J.classify_product(name) == want, name


def test_product_rows_cover_every_product_and_report_the_gap_from_the_account():
    meta = {(D(2026, 11, 1), "Lonvera Main"): [1000.0, 10, 5, 4, 2, 7]}
    by_product = {(D(2026, 11, 1), "Lonvera Main", "vita-bull"): [600.0, 6, 3, 2, 1, 4], (D(2026, 11, 1), "Lonvera Main", "mixed"): [399.0, 4, 2, 2, 1, 3]}
    campaigns = {"a": ("Lonvera Main", "vita-bull"), "b": ("Lonvera Main", "mixed")}
    feed = [feed_row(D(2026, 11, 1), "a", 3, 200.0), feed_row(D(2026, 11, 1), "b", 1, 50.0), feed_row(D(2026, 11, 1), "zzz", 7, 70.0)]
    rows, _ = J.build(meta, campaigns, feed, D(2026, 11, 1), D(2026, 11, 1))
    assert [r[7] for r in rows if r[1] == "Lonvera Main"] == [4.0]
    got, gap = J.build_products(by_product, campaigns, feed, rows)
    assert len(got) == 2 * len(J.PRODUCTS) and gap == {"product_spend_gap": -1.0, "account_spend": 1000.0}
    main = {r[2]: r for r in got if r[1] == "Lonvera Main"}
    assert main["vita-bull"][8:] == (3.0, 200.0, 4) and main["mixed"][8:] == (1.0, 50.0, 3) and main["boneflex"][3:] == (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


def pcol(spend, ncp, ncv, imp=None):
    imp = imp if imp is not None else spend * 20
    frame = {D(2026, 11, 1): {"day": D(2026, 11, 1), "spend": spend, "impressions": imp, "link_clicks": imp * 0.02, "landing_page_views": imp * 0.016, "add_to_carts": imp * 0.002,
                              "nc_purchases": ncp, "nc_revenue": ncv}}
    return F.column(frame, "x", "product", "X", D(2026, 11, 1), D(2026, 11, 1))


def test_bridge_adds_up_exactly_even_with_no_mixed_spend_in_the_target():
    goal = {"vita-bull": pcol(300, 3, 240), "beef-liver": pcol(300, 4, 270), "boneflex": pcol(400, 5, 380), "mixed": pcol(0, 0, 0, imp=0)}
    cur = {"vita-bull": pcol(400, 3, 260, imp=5000), "beef-liver": pcol(300, 3, 200), "boneflex": pcol(100, 1, 60), "mixed": pcol(350, 2, 170)}
    b = F.bridge(cur, goal)
    total = lambda cols: sum(c["m"]["nc_revenue"] for c in cols.values()) / sum(c["m"]["spend"] for c in cols.values())
    assert abs(b["from"] - total(goal)) < 1e-12 and abs(b["to"] - total(cur)) < 1e-12
    assert abs(b["mix"] + sum(w["points"] for w in b["within"]) + b["mixed"] - (b["to"] - b["from"])) < 1e-12
    for w in b["within"]:
        assert abs(sum(w["metrics"].values()) - w["points"]) < 1e-12
    assert b["mixed"] < 0                                                  # the mixed campaigns earn less than the three products now, and there were none before


def test_bridge_gives_a_product_with_no_target_spend_no_change_of_its_own():
    goal = {"vita-bull": pcol(500, 5, 400), "beef-liver": pcol(500, 6, 450), "boneflex": pcol(0, 0, 0, imp=0), "mixed": pcol(0, 0, 0, imp=0)}
    cur = {"vita-bull": pcol(500, 5, 400), "beef-liver": pcol(500, 6, 450), "boneflex": pcol(200, 1, 80), "mixed": pcol(0, 0, 0, imp=0)}
    b = F.bridge(cur, goal)
    bf = next(w for w in b["within"] if w["product"] == "boneflex")
    assert bf["points"] == 0 and bf["metrics"] is None and abs(b["mix"] - (b["to"] - b["from"])) < 1e-12
    assert F.bridge({**cur, "mixed": pcol(100, None, None)}, goal) is None   # a missing figure is never filled in


# ---------------------------------------------------------------------------------------------------------------- Google and Meta + Google (Upstack basis)
def pday(d, spend=100.0, imp=20000.0, sess=300.0, atc=45.0, nc=3.0, rev=240.0):
    return {"day": d, "spend": spend, "impressions": imp, "sessions": sess, "add_to_carts": atc, "nc_customers": nc, "nc_revenue": rev}


def pcolumn(**kw):
    return F.column({D(2026, 11, 1): pday(D(2026, 11, 1), **kw)}, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1), F.PAID)


def test_platform_view_ratios_come_from_sums_and_each_has_its_denominator():
    frame = {D(2026, 11, i): pday(D(2026, 11, i)) for i in (1, 2)}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2), F.PAID)["m"]
    assert (m["cpm"], m["visit_rate"], m["atc_rate"], m["atc_to_customer"], m["aov"], m["nc_roas"]) == (5.0, 0.015, 0.15, 6 / 90, 80.0, 2.4)
    assert (m["cpa"], m["cost_per_session"], m["cost_per_atc"]) == (200 / 6, 200 / 600, 200 / 90)
    assert "link_clicks" not in m and "landing_page_views" not in m          # steps Google does not report are not shown, never filled in


def test_platform_view_drivers_add_up_to_the_change_in_return():
    a, b = pcolumn(), pcolumn(spend=130.0, imp=22000.0, sess=290.0, atc=40.0, nc=2.0, rev=170.0)
    d = F.drivers(b, a, "before", F.PAID)
    assert set(d["terms"]) == {k for k, _, _ in F.PAID_DRIVERS} and abs(sum(d["terms"].values()) - d["change"]) < 1e-12
    assert abs(d["change"] - (170 / 130 - 240 / 100)) < 1e-12 and d["terms"]["cpm"] < 0
    assert {k for k, *_ in F.PAID_ROWS} >= {k for k, _, _ in F.PAID_DRIVERS} | {"nc_roas", "spend"}


def test_platform_view_blank_new_customers_blank_the_return():
    frame = {D(2026, 11, 1): pday(D(2026, 11, 1)), D(2026, 11, 2): {**pday(D(2026, 11, 2)), "nc_customers": None, "nc_revenue": None}}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2), F.PAID)["m"]
    assert m["spend"] == 200.0 and m["nc_roas"] is None and m["cpa"] is None and m["atc_to_customer"] is None


def test_pixel_rows_fill_quiet_days_with_zero_but_a_broken_pull_writes_nothing():
    got = {(D(2026, 11, 1), "Meta Ads"): [10.0, 12.0, 3.0, 2.0, 7.0], (D(2026, 11, 2), "Meta Ads"): [11.0, 13.0, 4.0, 2.0, 8.0], (D(2026, 11, 1), "Google Ads"): [5.0, 6.0, 1.0, 1.0, 4.0]}
    rows = J.build_pixel(got, D(2026, 11, 1), D(2026, 11, 2))
    assert len(rows) == 4 and (D(2026, 11, 2), "Google Ads", 0.0, 0.0, 0.0, 0.0, 0.0) in rows and (D(2026, 11, 1), "Meta Ads", 10.0, 12.0, 3.0, 2.0, 7.0) in rows
    import pytest
    from etl import db
    with pytest.raises(db.JobFailed):
        J.build_pixel({k: v for k, v in got.items() if k[1] == "Meta Ads"}, D(2026, 11, 1), D(2026, 11, 2))
    with pytest.raises(db.JobFailed):
        J.build_pixel({(D(2026, 11, 1), "Meta Ads"): [1.0] * 5, (D(2026, 11, 1), "Google Ads"): [1.0] * 5}, D(2026, 11, 1), D(2026, 11, 3))   # Meta on 1 of 3 days


def _clicks_day(d, clicks, nc):
    return {"day": d, "spend": 100.0, "impressions": 2000, "link_clicks": clicks, "landing_page_views": 30, "add_to_carts": 6,
            "nc_purchases": nc, "nc_revenue": None if nc is None else 150.0}


def test_clicks_to_purchase_is_ratio_of_sums_not_average_of_daily_ratios():
    frame = {D(2026, 11, 1): _clicks_day(D(2026, 11, 1), 1000, 10), D(2026, 11, 2): _clicks_day(D(2026, 11, 2), 100, 5)}
    day1 = F.column(frame, "a", "history", "A", D(2026, 11, 1), D(2026, 11, 1))["m"]["conv_rate"]
    both = F.column(frame, "b", "recent", "B", D(2026, 11, 1), D(2026, 11, 2))["m"]["conv_rate"]
    assert day1 == 0.01 and both == 15 / 1100 and both != (0.01 + 0.05) / 2     # 1.36%, not 3%


def test_clicks_to_purchase_matches_the_story_sample_values():
    # the Story table's Nov 30 2026 column, MTD, last 7 and last 3 days (clicks, purchases) as one-day frames holding the period sums
    for clicks, nc, want in ((2426, 54, 2.23), (153259, 2551, 1.66), (33652, 418, 1.24), (9374, 179, 1.91)):
        one = {D(2026, 11, 30): _clicks_day(D(2026, 11, 30), clicks, nc)}
        assert round(F.column(one, "d", "history", "D", D(2026, 11, 30), D(2026, 11, 30))["m"]["conv_rate"] * 100, 2) == want


def test_clicks_to_purchase_is_blank_without_the_feed_or_a_covered_day():
    frame = {D(2026, 11, 1): _clicks_day(D(2026, 11, 1), 1000, 10), D(2026, 11, 2): _clicks_day(D(2026, 11, 2), 100, None)}
    assert F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2))["m"]["conv_rate"] is None
    gap = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 3))["m"]["conv_rate"]
    assert gap is None                                                              # a day the account does not cover is a dash, never 0
    zero_clicks = {D(2026, 11, 1): _clicks_day(D(2026, 11, 1), 0, 0)}
    assert F.column(zero_clicks, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))["m"]["conv_rate"] is None


def test_clicks_to_purchase_is_not_an_impact_driver_and_the_impact_is_unchanged():
    assert "conv_rate" not in {k for k, _, _ in F.DRIVERS}
    assert [k for k, _, _ in F.DRIVERS] == ["cpm", "ctr", "click_to_page_view", "atc_rate", "atc_to_purchase", "aov"]
    def col(spend, imp, clicks, lpv, atc, ncp, ncv):
        frame = {D(2026, 11, 1): {"day": D(2026, 11, 1), "spend": spend, "impressions": imp, "link_clicks": clicks, "landing_page_views": lpv, "add_to_carts": atc,
                                  "nc_purchases": ncp, "nc_revenue": ncv}}
        return F.column(frame, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))
    d = F.drivers(col(1200, 21000, 640, 500, 55, 9, 640), col(1000, 20000, 500, 400, 50, 10, 700), "before")
    assert set(d["terms"]) == {k for k, _, _ in F.DRIVERS}
    assert abs(sum(d["terms"].values()) - d["change"]) < 1e-12


def test_clicks_to_purchase_row_sits_between_purchases_and_cpa_in_the_meta_table_only():
    js = (ROOT / "app" / "static" / "js" / "pages" / "funnel.js").read_text()
    assert "['nc_purchases', 'Purchases', count, 1, true], ['conv_rate', 'Clicks To Purchase', pct, 1], " in js
    assert "conv_rate" not in [r[0] for r in F.PAID_ROWS]                           # Google / Meta + Google report no link clicks: no row there


# ---------------------------------------------------------------------------------------------------------------- NC Sessions / NC Conv Rate rows
def vday(d, visitors, nc=10.0, clicks=1000):
    return {**_clicks_day(d, clicks, nc), "nc_purchases": nc, "new_visitors": visitors}


def test_pixel_pull_asks_upstack_for_new_visitors_and_stores_it_beside_the_other_steps():
    assert J.PIXEL_MEASURES[-1] == "tracked.new_visitors" and len(J.PIXEL_MEASURES) == 5
    got = {(D(2026, 11, 1), "Meta Ads"): [1.0, 1.0, 1.0, 1.0, 9.0], (D(2026, 11, 1), "Google Ads"): [1.0, 1.0, 1.0, 1.0, 3.0]}
    assert [r[-1] for r in J.build_pixel(got, D(2026, 11, 1), D(2026, 11, 1))] == [9.0, 3.0]
    src = (ROOT / "etl" / "funnel_daily.py").read_text()
    assert '"initiate_checkouts", "new_visitors"], rows)' in src                    # the nightly replace rewrites the new column with the rest of the settle window


def test_nc_sessions_and_nc_conv_rate_are_ratios_of_period_sums_not_averages_of_daily_ratios():
    frame = {D(2026, 11, 1): vday(D(2026, 11, 1), 1000, nc=10), D(2026, 11, 2): vday(D(2026, 11, 2), 100, nc=5)}
    one = F.column(frame, "a", "history", "A", D(2026, 11, 1), D(2026, 11, 1))["m"]
    both = F.column(frame, "b", "recent", "B", D(2026, 11, 1), D(2026, 11, 2))["m"]
    assert one["new_visitors"] == 1000.0 and one["nc_conv_rate"] == 0.01
    assert both["new_visitors"] == 1100.0 and both["nc_conv_rate"] == 15 / 1100 and both["nc_conv_rate"] != (0.01 + 0.05) / 2


def test_nc_sessions_match_the_nov_24_30_sample_and_week_and_month_rollups_sum_days():
    days = (2549, 4701, 3620, 1894, 1634, 1295, 1224)
    frame = {D(2026, 11, 24 + i): vday(D(2026, 11, 24 + i), v, nc=0.0) for i, v in enumerate(days)}
    wk = F.column(frame, "w", "history", "W", D(2026, 11, 24), D(2026, 11, 30))["m"]
    assert wk["new_visitors"] == 16917.0
    frame[D(2026, 11, 30)] = vday(D(2026, 11, 30), 1224, nc=54)
    one = F.column(frame, "d", "history", "D", D(2026, 11, 30), D(2026, 11, 30))["m"]
    assert round(one["nc_conv_rate"] * 100, 1) == 4.4
    assert F.column({D(2026, 11, 24 + i): vday(D(2026, 11, 24 + i), v, nc=418 / 7) for i, v in enumerate(days)}, "w", "history", "W", D(2026, 11, 24), D(2026, 11, 30))["m"]["nc_conv_rate"] == 418 / 16917


def test_nc_sessions_blank_on_any_uncovered_or_null_day_never_zero():
    frame = {D(2026, 11, 1): vday(D(2026, 11, 1), 1000), D(2026, 11, 2): {**vday(D(2026, 11, 2), None)}, D(2026, 11, 4): vday(D(2026, 11, 4), 50)}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2))["m"]
    assert m["new_visitors"] is None and m["nc_conv_rate"] is None and m["conv_rate"] is not None      # the other rows are untouched
    assert F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 4))["m"]["new_visitors"] is None   # Nov 3 is not covered at all
    assert F.column({D(2026, 11, 1): vday(D(2026, 11, 1), 0)}, "z", "history", "Z", D(2026, 11, 1), D(2026, 11, 1))["m"]["nc_conv_rate"] is None   # zero visitors: no division
    no_key = {D(2026, 11, 1): _clicks_day(D(2026, 11, 1), 1000, 10)}
    assert F.column(no_key, "n", "history", "N", D(2026, 11, 1), D(2026, 11, 1))["m"]["new_visitors"] is None       # a product row has no such key


def test_nc_conv_rate_is_blank_when_purchases_are_missing():
    frame = {D(2026, 11, 1): {**vday(D(2026, 11, 1), 1000), "nc_purchases": None, "nc_revenue": None}}
    assert F.column(frame, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))["m"]["nc_conv_rate"] is None


def test_platform_views_carry_nc_sessions_but_no_nc_conv_rate_or_meta_conv_rate():
    keys = [r[0] for r in F.PAID_ROWS]
    assert keys.index("new_visitors") == keys.index("nc_customers") - 1
    assert "nc_conv_rate" not in keys and "meta_conv_rate" not in keys
    frame = {D(2026, 11, 1): {**pday(D(2026, 11, 1)), "new_visitors": 200.0}, D(2026, 11, 2): {**pday(D(2026, 11, 2)), "new_visitors": 300.0}}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2), F.PAID)["m"]
    assert m["new_visitors"] == 500.0 and "nc_conv_rate" not in m
    frame[D(2026, 11, 2)]["new_visitors"] = None
    assert F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2), F.PAID)["m"]["new_visitors"] is None
    assert F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2), F.PAID)["m"]["spend"] == 200.0      # the other rows still show


def test_new_rows_do_not_change_the_impact_factors_or_their_numbers():
    assert [k for k, _, _ in F.DRIVERS] == ["cpm", "ctr", "click_to_page_view", "atc_rate", "atc_to_purchase", "aov"]
    assert [k for k, _, _ in F.PAID_DRIVERS] == ["cpm", "visit_rate", "atc_rate", "atc_to_customer", "aov"]
    def cols(visitors):
        mk = lambda s, imp, cl, lpv, atc, n, v: F.column({D(2026, 11, 1): {"day": D(2026, 11, 1), "spend": s, "impressions": imp, "link_clicks": cl, "landing_page_views": lpv,
                                                                          "add_to_carts": atc, "nc_purchases": n, "nc_revenue": v, "new_visitors": visitors}}, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))
        return mk(1200, 21000, 640, 500, 55, 9, 640), mk(1000, 20000, 500, 400, 50, 10, 700)
    with_v, without_v = F.drivers(*cols(777.0), "t"), F.drivers(*cols(None), "t")
    assert with_v == without_v and abs(sum(with_v["terms"].values()) - with_v["change"]) < 1e-12


def test_rows_sit_between_atc_purchase_and_purchases_and_between_clicks_to_purchase_and_cpa():
    js = (ROOT / "app" / "static" / "js" / "pages" / "funnel.js").read_text()
    assert ("['atc_to_purchase', 'ATC / Purchase', pct0, 1],\n  ['new_visitors', 'NC Sessions', count, 1, true], ['nc_purchases', 'Purchases', count, 1, true], "
            "['conv_rate', 'Clicks To Purchase', pct, 1], ['nc_conv_rate', 'NC Conv Rate', pct, 1], ['meta_conv_rate', 'Meta Conv Rate', pct, 1], ['cpa',") in js
    assert "ROWS.filter((r) => !(d.hide_rows || []).includes(r[0]))" in js


# ---------------------------------------------------------------------------------------------------------------- Meta Conv Rate row
def mday(d, clicks, mp, nc=5.0):
    return {**_clicks_day(d, clicks, nc), "meta_purchases": mp}


def test_pull_reads_meta_purchases_with_the_ad_level_priority():
    from etl.resolver import pick
    r = {"spend": "1", "impressions": "2", "inline_link_clicks": "3", "actions": [{"action_type": "purchase", "value": "5"}, {"action_type": "omni_purchase", "value": "9"}]}
    assert J._five(r)[5] == pick(r["actions"]) == 9.0                                 # omni_purchase first, as meta_ad_daily.meta_purchases
    assert J._five({"actions": [{"action_type": "purchase", "value": "5"}]})[5] == 5.0 and J._five({})[5] == 0.0
    assert '"nc_revenue", "meta_purchases"], rows)' in (ROOT / "etl" / "funnel_daily.py").read_text()


def test_meta_conv_rate_is_a_ratio_of_sums_not_an_average_of_daily_ratios():
    frame = {D(2026, 11, 1): mday(D(2026, 11, 1), 1000, 30), D(2026, 11, 2): mday(D(2026, 11, 2), 100, 20)}
    one = F.column(frame, "a", "history", "A", D(2026, 11, 1), D(2026, 11, 1))["m"]["meta_conv_rate"]
    both = F.column(frame, "b", "recent", "B", D(2026, 11, 1), D(2026, 11, 2))["m"]["meta_conv_rate"]
    assert one == 0.03 and both == 50 / 1100 and both != (0.03 + 0.2) / 2


def test_meta_conv_rate_is_blank_on_any_unloaded_day_and_needs_no_new_customer_feed():
    frame = {D(2026, 11, 1): mday(D(2026, 11, 1), 1000, 30), D(2026, 11, 2): mday(D(2026, 11, 2), 100, None)}
    m = F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 2))["m"]
    assert m["meta_purchases"] is None and m["meta_conv_rate"] is None and m["conv_rate"] is not None
    assert F.column(frame, "x", "recent", "X", D(2026, 11, 1), D(2026, 11, 3))["m"]["meta_conv_rate"] is None          # Nov 3 not covered
    no_feed = {D(2026, 11, 1): {**mday(D(2026, 11, 1), 1000, 30), "nc_purchases": None, "nc_revenue": None}}
    m = F.column(no_feed, "n", "history", "N", D(2026, 11, 1), D(2026, 11, 1))["m"]
    assert m["meta_conv_rate"] == 0.03 and m["conv_rate"] is None                                                       # independent of the Upstack feed
    assert F.column({D(2026, 11, 1): mday(D(2026, 11, 1), 0, 0)}, "z", "history", "Z", D(2026, 11, 1), D(2026, 11, 1))["m"]["meta_conv_rate"] is None


def test_meta_conv_rate_row_order_caption_and_no_platform_view_row():
    js = (ROOT / "app" / "static" / "js" / "pages" / "funnel.js").read_text()
    assert "['nc_conv_rate', 'NC Conv Rate', pct, 1], ['meta_conv_rate', 'Meta Conv Rate', pct, 1], ['cpa'," in js
    assert "Meta-reported purchases per link click (Meta attribution, includes returning customers)" in js
    assert "meta_conv_rate" not in [r[0] for r in F.PAID_ROWS]
    assert "meta_conv_rate" not in F.NC_SESSIONS_ROWS                                                                   # shown on every Meta variant, hidden on none


def test_impact_still_unchanged_with_meta_purchases_present():
    def cols(mp):
        mk = lambda s, imp, cl, lpv, atc, n, v: F.column({D(2026, 11, 1): {"day": D(2026, 11, 1), "spend": s, "impressions": imp, "link_clicks": cl, "landing_page_views": lpv,
                                                                          "add_to_carts": atc, "nc_purchases": n, "nc_revenue": v, "meta_purchases": mp}}, "x", "history", "X", D(2026, 11, 1), D(2026, 11, 1))
        return mk(1200, 21000, 640, 500, 55, 9, 640), mk(1000, 20000, 500, 400, 50, 10, 700)
    assert F.drivers(*cols(321.0), "t") == F.drivers(*cols(None), "t")
