"""Outside context for the story (etl/story_context.py): calendar rules, last year's like-for-like read, and the web reports' guard rails."""
import datetime as dt
import json

from etl import daily_story_narrative as N, story_context as SC
from tests.daily_story_fixture import make_panel
from etl import daily_story as DS

D = dt.date


def names(day):
    return [e["name"] for e in SC.events_on([day])]


def test_calendar_rules():
    assert names(D(2026, 11, 26)) == ["Thanksgiving"] and names(D(2026, 11, 27)) == ["Black Friday"] and names(D(2026, 11, 30)) == ["Cyber Monday"]
    assert names(D(2025, 11, 27)) == ["Thanksgiving"] and names(D(2025, 12, 1)) == ["Cyber Monday"]
    assert names(D(2026, 11, 3)) == ["US Election Day (midterms)"] and names(D(2025, 11, 4)) == [] and names(D(2026, 4, 5)) == ["Easter"] and names(D(2025, 4, 20)) == ["Easter"]
    assert names(D(2026, 5, 10)) == ["Mother's Day"] and names(D(2026, 9, 7)) == ["Labor Day"] and names(D(2026, 11, 17)) == []


def rows(days, rev, spend, imp):
    return {d: {"day": d, "rev": rev, "nc": 10, "spend": spend, "imp": imp, "clicks": 100, "google": 100} for d in days}


def test_last_year_is_that_day_against_the_four_same_weekdays_before_it():
    day = D(2025, 12, 1)
    base = [day - dt.timedelta(days=7 * k) for k in range(1, 5)]
    table = {**rows([day], 1000, 900, 10000), **rows(base, 500, 400, 20000)}
    c = SC.compare(table, [day], base)
    assert abs(c["nc_roas"]["then"] - 1.0) < 1e-12 and abs(c["nc_roas"]["compared_with"] - 1.0) < 1e-12 and abs(c["cpm"]["pct"] - 350.0) < 1e-9
    assert SC.compare({d: v for d, v in table.items() if d != base[0]}, [day], base) is None             # a missing day is never filled in


def report(**kw):
    return {"summary": "Online sales rose on Cyber Monday.", "source": "Example News", "url": "https://example.com/a", "published": "2026-12-01", **kw}


def test_a_report_is_kept_only_with_a_link_the_search_returned_and_a_recent_date():
    seen = "results: https://example.com/a and https://example.com/old"
    answer = "Here: " + json.dumps([report(), report(url="https://made-up.example/x"), report(url="https://example.com/old", published="2025-12-01"), report(url="http://example.com/a"),
                                    report(summary=""), report(published="2027-01-01")])
    got = SC.parse_reports(answer, seen, D(2026, 11, 30), D(2026, 12, 1))
    assert [r["url"] for r in got] == ["https://example.com/a"] and SC.parse_reports("no json", seen, D(2026, 11, 30), D(2026, 12, 1)) == []


def test_the_search_is_given_dates_and_events_only():
    p = SC.search_prompt(D(2026, 11, 30), D(2026, 11, 30), ["Cyber Monday"])
    assert "2026-11-30" in p and "Cyber Monday" in p and "lonvera" not in p.lower() and "boneflex" not in p.lower() and "$" not in p


def test_context_reaches_the_writer_and_the_fallback_story():
    f = DS.compute_facts(make_panel(), D(2026, 11, 11))
    f["context"] = {"calendar": [{"date": "2026-11-11", "name": "Veterans Day", "kind": "holiday"}], "calendar_in_comparison_days": [], "same_event_last_year": [], "same_month_last_year": None,
                    "outside_reports": [report()], "notes": []}
    shown = N.condense(f)["context"]
    assert shown["calendar"][0]["name"] == "Veterans Day" and "url" not in shown["outside_reports"][0]
    assert "Calendar: Veterans Day." in N.template(f)["story"] and N.word_count(N.template(f)["story"]) <= N.MAX_WORDS
