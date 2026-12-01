"""The Meta funnel on the Story page, against the mock server (tests/ui/mock_funnel.py runs the real payload code over made-up days through Nov 9 2026).
The old /funnel address opens the monthly view."""
import pytest
from playwright.sync_api import expect

from conftest import SHOTS

pytestmark = pytest.mark.mock_only
LABELS = ["Spend", "CPM", "Impressions", "CTRs", "Clicks", "Clicks To Page View", "Page Views", "Cost Per Page View", "ATC Rate", "ATC Total", "CP ATC",
          "ATC / Purchase", "Purchases", "CPA", "AOV", "NC-ROAS"]


def goto(page, url="/funnel"):
    page.goto(url)
    page.wait_for_selector("[data-testid=funnel-table] tbody tr[data-key]")


def cell(page, key, col):
    return page.locator(f"[data-testid=funnel-table] tr[data-key={key}] td[data-col={col}]")


def test_old_address_opens_the_monthly_story_with_rows_and_columns_in_order(page):
    goto(page)
    assert page.evaluate("location.pathname + location.search") == "/daily?view=month"
    expect(page.locator("#subnav a.navtab[aria-current=page]")).to_have_text("Story")
    assert [x.inner_text() for x in page.locator("[data-testid=funnel-table] tbody:first-of-type th").all()] == LABELS
    cols = [x.get_attribute("data-col") for x in page.locator("[data-testid=funnel-table] thead th[data-col]").all()]
    assert cols == [f"m{i:02d}" for i in range(1, 12)] + ["mtd", "last7", "last3"]
    expect(cell(page, "spend", "last3")).to_have_text("$330")
    expect(page.locator("[data-testid=funnel-table] th[data-col=last7] .funnel-range")).to_have_text("Nov 3-9")
    page.screenshot(path=str(SHOTS / "funnel_1440.png"), full_page=True)


def test_colour_scale_judges_direction_and_leaves_spend_and_part_periods_alone(page):
    goto(page)
    style = lambda key, col: cell(page, key, col).get_attribute("style") or ""
    # cost per 1,000 impressions falls as impressions rise month by month: January is the worst (red), October the best (green)
    assert "--bad" in style("cpm", "m01") and "--good" in style("cpm", "m10")
    assert style("spend", "m01") == "" and style("spend", "m10") == ""
    assert style("impressions", "m11") == "" and style("impressions", "last7") == "" and "--good" in style("impressions", "m10")
    assert page.locator(".funnel-shaded").count() == 0


def test_drivers_say_what_moved_nc_roas(page):
    goto(page)
    assert page.locator("[data-testid=funnel-table] tr[data-driver]").count() == 7
    first = page.locator("[data-testid=funnel-table] tr[data-driver=change] td")
    expect(first.nth(0)).to_have_text("–")                                                             # January has nothing before it
    vs = page.locator("[data-testid=funnel-table] tr.funnel-vs td")
    expect(vs.nth(1)).to_have_text("Jan")
    assert page.locator("[data-testid=funnel-table] tr[data-driver] td.funnel-biggest[data-col=m02]").count() == 1


def test_main_account_only_is_in_the_url(page):
    goto(page)
    page.locator("[data-testid=funnel-account] [data-account=main]").click()
    expect(cell(page, "spend", "last3")).to_have_text("$300")
    assert "account=main" in page.evaluate("location.search")
