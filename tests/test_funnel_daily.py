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
    meta = {(D(2026, 11, 1), "Lonvera Main"): [1000.0, 10, 5, 4, 2], (D(2026, 11, 2), "Lonvera Main"): [900.0, 10, 5, 4, 2]}
    feed = [feed_row(D(2026, 11, 1), "a", 3, 200.5), feed_row(D(2026, 11, 1), "a", 1, 50), feed_row(D(2026, 11, 1), "zzz", 7, 70)]
    rows, stats = J.build(meta, {"a": "Lonvera Main"}, feed, D(2026, 11, 1), D(2026, 11, 2))
    got = {(r[0], r[1]): r for r in rows}
    assert len(rows) == 4
    assert got[(D(2026, 11, 1), "Lonvera Main")][7:] == (4.0, 250.5)
    assert got[(D(2026, 11, 1), "Lonvera BackUp")][2:] == (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert got[(D(2026, 11, 2), "Lonvera Main")][7:] == (None, None)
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
