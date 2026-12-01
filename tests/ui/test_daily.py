"""Daily story (/daily) in the browser, against the mock server (tests/ui/mock_daily.py: the real facts builder over a made-up panel, newest day Wed 2026-11-11)."""
import re
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

from conftest import SHOTS

pytestmark = pytest.mark.mock_only


def idle(page):
    page.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")


def goto(page, qs=""):
    page.goto("/daily" + qs)
    page.wait_for_selector("[data-testid=dly-page]")
    idle(page)


def test_default_shows_the_newest_day_tldr_first_and_the_tables(page):
    goto(page)
    expect(page.locator("h1")).to_have_text("Story")
    expect(page.locator("#subnav a.navtab[aria-current=page]")).to_have_text("Story")
    assert "Wed Nov 11, 2026" in page.locator("[data-testid=dly-day]").inner_text()
    tldr = page.locator("[data-testid=dly-tldr]").inner_text()
    assert tldr.startswith("TLDR:") and "NC ROAS" in tldr
    assert "Template" in page.locator("[data-testid=dly-source]").inner_text()
    # the detail is closed until asked for; headline tiles, the bar chart and the funnel are not
    assert page.locator("details.dly-group[open]").count() == 0
    assert page.locator("[data-testid=dly-tiles] .dly-tile").count() >= 5
    assert page.locator("[data-testid=funnel-table] th[data-col]").count() == 17                       # 14 days, month to date, last 7, last 3
    heads = page.locator("[data-testid=dly-metrics] thead th").all_text_contents()
    assert heads == ["Metric", "This day", "Same weekday, previous 4 weeks", "Change", "Previous 7 days"]
    roas = float(page.locator("[data-testid=dly-m-nc_roas]").text_content())
    assert 0.5 < roas < 1.5
    # the top chart is measured against the funnel's target month, and says what the text above it compares with
    assert "against Apr 2026" in page.locator(".dly-section h2").first.inner_text()
    assert "Apr 2026 0.90" in page.locator("[data-testid=dly-decomp-note]").inner_text()
    assert "same weekday" in page.locator("[data-testid=dly-decomp-basis]").inner_text()
    # the bars add up to the gap named under them (each is rounded to 0.01)
    bars = [float(x.replace("\u2212", "-")) for x in page.locator("[data-testid=dly-decomp] .dly-bvalue").all_inner_texts()]
    moved = float(re.search(r"\(([+\u2212]?[\d.]+)\)", page.locator("[data-testid=dly-decomp-note]").inner_text()).group(1).replace("\u2212", "-"))
    assert abs(sum(bars) - moved) < 0.006 * len(bars)
    # cuts, ledger, sources, scoreboard
    for tid in ("dly-cuttable-product", "dly-cuttable-structure", "dly-cuttable-cluster", "dly-ledger", "dly-klaviyo", "dly-google", "dly-amazon", "dly-scoreboard", "dly-movers"):
        assert page.locator(f"[data-testid={tid}]").count() == 1, tid
    assert "Hair Thinning" in page.locator("[data-testid=dly-cuttable-cluster]").text_content()
    assert "Scaling / tROAS / 7-day click" in page.locator("[data-testid=dly-cuttable-structure]").text_content()
    assert "correlation, not cause" in page.locator("[data-testid=dly-score-note]").text_content().lower()
    assert page.locator("[data-testid=dly-cannot] li").count() >= 3
    page.screenshot(path=str(SHOTS / "daily_desktop.png"), full_page=True)


def test_date_picker_and_previous_day(page):
    goto(page)
    page.locator("[data-testid=dly-prev]").click()
    page.wait_for_function("() => location.search.includes('day=2026-11-10')")
    idle(page)
    assert "Tue Nov 10, 2026" in page.locator("[data-testid=dly-day]").inner_text()
    page.locator("[data-testid=dly-date]").fill("2026-11-04")
    page.wait_for_function("() => location.search.includes('day=2026-11-04')")
    idle(page)
    assert "Wed Nov 4, 2026" in page.locator("[data-testid=dly-day]").inner_text()
    page.locator("[data-testid=dly-next]").click()
    idle(page)
    assert "Thu Nov 5, 2026" in page.locator("[data-testid=dly-day]").inner_text()


@pytest.mark.allow_errors
def test_unknown_day_shows_the_error_box_with_retry(page):
    page.goto("/daily?day=2026-01-01")
    page.wait_for_selector("text=no daily story for 2026-01-01")


def test_phone_width_never_scrolls_sideways(browser, base_url):
    from conftest import PASSWORD, USERNAME
    c = browser.new_context(viewport={"width": 375, "height": 812}, base_url=base_url)
    r = c.request.post(base_url + "/api/login", data={"username": USERNAME, "password": PASSWORD})
    assert r.status == 204
    p = c.new_page()
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto("/daily")
    p.wait_for_selector("[data-testid=dly-page]")
    p.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")
    assert p.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    assert p.evaluate("() => document.body.scrollWidth <= window.innerWidth")
    p.screenshot(path=str(SHOTS / "daily_375.png"), full_page=True)
    c.close()
    assert not errs


def test_weekly_and_monthly_switch_the_story_and_the_funnel(page):
    goto(page)
    page.locator("[data-testid=dly-view] [data-view=week]").click()
    page.wait_for_function("() => location.search.includes('view=week')")
    idle(page)
    expect(page.locator("[data-testid=dly-day]")).to_have_text("Nov 9-11, 2026 (week so far)")
    assert "Claude Fable 5.2" in page.locator("[data-testid=dly-source]").inner_text()
    assert page.locator("[data-testid=dly-tiles]").inner_text().count("per day") == 2
    expect(page.locator("[data-testid=funnel-table] thead th.funnel-picked .funnel-period")).to_have_text("Week of Nov 9")
    page.screenshot(path=str(SHOTS / "story_week.png"), full_page=True)
    page.locator("[data-testid=dly-period]").select_option("2026-11-02")
    page.wait_for_function("() => location.search.includes('day=2026-11-02')")
    idle(page)
    expect(page.locator("[data-testid=dly-day]")).to_have_text("Nov 2-8, 2026")
    page.locator("[data-testid=dly-view] [data-view=month]").click()
    page.wait_for_function("() => location.search.includes('view=month')")
    idle(page)
    assert page.locator("[data-testid=dly-day]").inner_text().startswith("November 2026")
    assert page.locator("[data-testid=funnel-table] th[data-col^=m0], [data-testid=funnel-table] th[data-col^=m1]").count() >= 11
    page.screenshot(path=str(SHOTS / "story_month.png"), full_page=True)
