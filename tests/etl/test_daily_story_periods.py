"""Weekly and monthly stories (etl/daily_story_periods.py) over the made-up panel of tests/daily_story_fixture.py (2026-09-03 .. 2026-11-11)."""
import datetime as dt
import json

from etl import daily_story_narrative as N, daily_story_periods as PS
from tests.daily_story_fixture import make_panel

D = dt.date
P = make_panel()


def test_bounds():
    assert PS.bounds("week", D(2026, 11, 11)) == (D(2026, 11, 9), D(2026, 11, 15))
    assert PS.bounds("month", D(2026, 2, 10)) == (D(2026, 2, 1), D(2026, 2, 28))


def test_baselines_are_like_for_like():
    wk = PS.baseline_candidates("week", D(2026, 11, 9), D(2026, 11, 11), False)
    assert len(wk) == 12 and {x.weekday() for x in wk} == {0, 1, 2} and max(wk) == D(2026, 11, 4)
    assert PS.baseline_candidates("month", D(2026, 11, 1), D(2026, 11, 11), False) == PS.day_range(D(2026, 10, 1), D(2026, 10, 11))
    assert PS.baseline_candidates("month", D(2026, 10, 1), D(2026, 10, 31), True) == PS.day_range(D(2026, 9, 1), D(2026, 9, 30))


def test_week_facts_ratios_come_from_sums_and_the_terms_add_up():
    f = PS.compute_facts(P, "week", D(2026, 11, 4), D(2026, 11, 11))
    days = PS.day_range(D(2026, 11, 2), D(2026, 11, 8))
    spend = sum(P.acct[d]["spend"] + P.acct[d]["g_spend"] for d in days)
    rev = sum(P.acct[d]["acct_nc_rev"] for d in days)
    assert f["closed"] and abs(f["metrics"]["nc_roas"]["value"] - rev / spend) < 1e-9
    assert abs(f["metrics"]["spend_total"]["value"] - spend / 7) < 1e-6 and abs(f["metrics"]["spend_total"]["total"] - spend) < 1e-6
    dec = f["decomposition"]
    assert abs(sum(t["pct_points"] for t in dec["terms"]) - dec["pct_change"]) < 1e-9
    json.dumps(PS.condense(f))
    s = PS.template(f)
    assert s["story"].startswith("TLDR:") and N.word_count(s["story"]) <= N.MAX_WORDS and "Cannot see:" in s["story"]


def test_open_period_says_so_and_a_period_without_a_baseline_has_no_story():
    f = PS.compute_facts(P, "month", D(2026, 11, 11), D(2026, 11, 11))
    assert not f["closed"] and f["baseline_label"].startswith("the same number of days") and f["metrics"]["nc_roas"]["z"] is None
    assert "the month is not over" in PS.template(f)["story"]
    none = PS.compute_facts(P, "month", D(2026, 9, 15), D(2026, 11, 11))
    assert none["readiness"]["ready"] is False and PS.template(none)["story"].startswith("TLDR: no story")


def test_stories_are_written_by_fable_and_numbers_are_checked():
    assert N.MODEL == "claude-fable-5-2"
    f = PS.compute_facts(P, "week", D(2026, 11, 4), D(2026, 11, 11))
    seen = {}

    def good(system, user):
        seen["system"] = system
        return json.dumps({"headline": "Flat week.", "story": "TLDR: the week was flat.\nCannot see: promotions."})
    out = PS.write_story(f, True, caller=good)
    assert out["source"] == "llm" and out["model"] == "claude-fable-5-2" and "a week's ad performance" in seen["system"] and "yesterday's" not in seen["system"]
    bad = PS.write_story(f, True, caller=lambda s, u: json.dumps({"headline": "x", "story": "TLDR: return was 987654.\nCannot see: promotions."}))
    assert bad["source"] == "template" and "not in the facts" in bad["note"]


def test_top_chart_against_a_target_month_adds_up_exactly():
    from app import daily_story as V
    f = PS.compute_facts(make_panel(with_ic=True), "week", D(2026, 11, 4), D(2026, 11, 11))
    month = {"sums": {"spend": 90000.0, "impressions": 3000000.0, "link_clicks": 66000.0, "landing_page_views": 50000.0, "add_to_carts": 5600.0}}
    got = V.against_target(f["decomposition"], month, 5000.0, 85500.0, 1200.0)
    assert abs(got["base"] - 85500 / 95000) < 1e-12 and abs(got["day"] - f["metrics"]["nc_roas"]["value"]) < 1e-9
    assert [t["name"] for t in got["terms"]] == [n for n, _ in V.TARGET_STEPS]                              # the two checkout steps are folded into one
    assert abs(sum(t["pct_points"] * got["base"] for t in got["terms"]) - (got["day"] - got["base"])) < 1e-9
    assert V.against_target(f["decomposition"], month, None, 85500.0, 1200.0) is None                      # a missing figure is never filled in
    assert V.against_target(None, month, 5000.0, 85500.0, 1200.0) is None
