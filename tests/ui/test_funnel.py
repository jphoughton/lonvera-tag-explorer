"""Performance > Funnel (/funnel) against the mock server (tests/ui/mock_funnel.py runs the real payload code over made-up days through Nov 9 2026)."""
import pytest
from playwright.sync_api import expect

from conftest import SHOTS

pytestmark = pytest.mark.mock_only
LABELS = ["Spend", "CPM", "Impressions", "CTRs", "Clicks", "Clicks To Page View", "Page Views", "Cost Per Page View", "ATC Rate", "ATC Total", "CP ATC",
          "ATC / Purchase", "Purchases", "CPA", "AOV", "NC-ROAS"]


def goto(page, qs=""):
    page.goto("/funnel" + qs)
    page.wait_for_selector("[data-testid=funnel-table] tbody tr[data-key]")


def val(page, key, col):
    return page.locator(f"[data-testid=funnel-table] tr[data-key={key}] td[data-col={col}]").inner_text()


def test_tab_sits_under_performance_with_rows_and_columns_in_order(page):
    goto(page)
    expect(page.locator("[data-testid=nav-funnel]")).to_have_attribute("aria-current", "page")
    expect(page.locator("[data-testid=nav-section-performance]")).to_have_attribute("aria-current", "true")
    assert [x.inner_text() for x in page.locator("[data-testid=funnel-table] tbody th").all()] == LABELS
    cols = [x.get_attribute("data-col") for x in page.locator("[data-testid=funnel-table] thead th[data-col]").all()]
    assert cols == [f"m{i:02d}" for i in range(1, 12)] + ["mtd", "last7", "last3"]
    assert val(page, "spend", "last3") == "$330" and val(page, "nc_roas", "last3") == "1.36" and val(page, "cpa", "last3") == "$55.00"
    expect(page.locator("[data-testid=funnel-table] th[data-col=last7] .funnel-range")).to_have_text("Nov 3-9")
    page.screenshot(path=str(SHOTS / "funnel_1440.png"))


def test_main_account_only_is_in_the_url(page):
    goto(page)
    page.locator("[data-testid=funnel-account] [data-account=main]").click()
    expect(page.locator("[data-testid=funnel-table] tr[data-key=spend] td[data-col=last3]")).to_have_text("$300")
    assert page.evaluate("location.search") == "?account=main"
