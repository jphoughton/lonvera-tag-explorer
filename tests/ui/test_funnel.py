"""The Meta funnel on the Story page, against the mock server (tests/ui/mock_funnel.py runs the real payload code over made-up days through Nov 9 2026).
The old /funnel address opens the monthly view."""
import pytest
from playwright.sync_api import expect

from conftest import SHOTS

pytestmark = pytest.mark.mock_only
LABELS = ["Spend", "CPM", "Impressions", "CTRs", "Clicks", "Clicks To Page View", "Page Views", "Cost Per Page View", "ATC Rate", "ATC Total", "CP ATC",
          "ATC / Purchase", "NC Sessions", "Purchases", "Clicks To Purchase", "NC Conv Rate", "Meta Conv Rate", "CPA", "AOV", "NC-ROAS"]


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
    assert cols == ["m202511", "m202512"] + [f"m{i:02d}" for i in range(1, 12)] + ["mtd", "last7", "last3"]          # the two months of 2025 come first, keyed with their year
    expect(page.locator("[data-testid=funnel-table] th[data-col=m202512] .funnel-period")).to_have_text("Dec 2025")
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


def test_impact_is_measured_against_the_best_month(page):
    goto(page)
    assert page.locator("[data-testid=funnel-table] tr[data-driver]").count() == 7
    # February has the best NC-ROAS in the made-up days, so it is the target: marked in its column, and every other column (January too) is measured against it
    expect(page.locator("[data-testid=funnel-target]")).to_have_value("2026-02")
    expect(page.locator("[data-testid=funnel-table] tr[data-driver=change] td[data-col=m02]")).to_have_text("Target")
    assert "Against Feb 2026" in page.locator("[data-testid=funnel-table] tr.funnel-group").inner_text()
    gap = lambda col: float(page.locator(f"[data-testid=funnel-table] tr[data-driver=change] td[data-col={col}]").inner_text().replace("\u2212", "-"))
    roas = lambda col: float(cell(page, "nc_roas", col).inner_text())
    for col in ("m01", "m10", "mtd", "last3"):
        assert abs(gap(col) - (roas(col) - roas("m02"))) < 0.011, col
    cell(page, "nc_roas", "m01").click()                                                             # clicking a period charts it
    expect(page.locator("[data-testid=funnel-impact-period]")).to_have_value("m01")
    steps = [x.get_attribute("data-step") for x in page.locator("[data-testid=funnel-waterfall] .wf-col").all()]
    assert steps == ["from", "cpm", "ctr", "click_to_page_view", "atc_rate", "atc_to_purchase", "aov", "to"]
    expect(page.locator("[data-testid=funnel-waterfall] [data-step=from] .wf-label")).to_have_text("Target: Feb 2026")
    vals = [float(x.replace("\u2212", "-")) for x in page.locator("[data-testid=funnel-waterfall] .wf-value").all_inner_texts()]
    assert abs(vals[0] + sum(vals[1:-1]) - vals[-1]) < 0.005 * 8                                        # target + the six impacts = the period (each rounded)
    page.screenshot(path=str(SHOTS / "funnel_waterfall.png"), full_page=True)
    cell(page, "nc_roas", "m02").click()
    expect(page.locator("[data-testid=funnel-waterfall-none]")).to_contain_text("is the target period")


def test_another_target_can_be_picked(page):
    goto(page)
    page.locator("[data-testid=funnel-target]").select_option("2026-04")
    page.wait_for_function("() => location.search.includes('target=2026-04')")
    expect(page.locator("[data-testid=funnel-table] tr[data-driver=change] td[data-col=m04]")).to_have_text("Target")


def test_main_account_only_is_in_the_url(page):
    goto(page)
    page.locator("[data-testid=funnel-account] [data-account=main]").click()
    expect(cell(page, "spend", "last3")).to_have_text("$300")
    assert "account=main" in page.evaluate("location.search")


def num(text):
    return float(text.replace("\u2212", "-"))


def test_product_split_and_bridge(page):
    goto(page)
    cell(page, "nc_roas", "m05").click()
    bridge = page.locator("[data-testid=funnel-bridge]")
    steps = [x.get_attribute("data-step") for x in bridge.locator(".wf-col").all()]
    assert steps == ["from", "mix", "vita-bull", "beef-liver", "boneflex", "mixed", "to"]
    vals = [num(x) for x in bridge.locator(".wf-value").all_inner_texts()]
    assert abs(vals[0] + sum(vals[1:-1]) - vals[-1]) < 0.005 * 7                                        # the five pieces add up to the gap (each rounded)
    assert page.locator("[data-testid=funnel-products] tbody tr").count() == 12
    inside = lambda driver, col: num(page.locator(f"[data-testid=funnel-inside] tr[data-driver={driver}] td[data-col={col}]").inner_text())
    for product in ("vita-bull", "beef-liver", "boneflex"):                                             # each product's metrics add up to its bar in the bridge
        parts = sum(inside(k, product) for k in ("cpm", "ctr", "click_to_page_view", "atc_rate", "atc_to_purchase", "aov"))
        assert abs(parts - inside("total", product)) < 0.005 * 7
        assert abs(inside("total", product) - vals[steps.index(product)]) < 0.006
    page.screenshot(path=str(SHOTS / "funnel_products.png"), full_page=True)


def test_product_switch_filters_the_funnel_and_keeps_the_target_month(page):
    goto(page)
    expect(page.locator("[data-testid=funnel-target]")).to_have_value("2026-02")
    page.locator("[data-testid=funnel-product] [data-product=vita-bull]").click()
    page.wait_for_function("() => location.search.includes('product=vita-bull')")
    expect(page.locator("[data-testid=funnel-section] h2")).to_have_text("Meta funnel: Vita Bull")
    expect(page.locator("[data-testid=funnel-target]")).to_have_value("2026-02")
    assert "(best month, all products)" in page.locator("[data-testid=funnel-target] option:checked").inner_text()
    expect(page.locator("[data-testid=funnel-table] tr[data-driver=change] td[data-col=m02]")).to_have_text("Target")
    expect(cell(page, "spend", "last3")).to_have_text("$132")                                          # 40% of $330
    assert page.locator("[data-testid=funnel-table] tr[data-key=new_visitors]").count() == 0           # the pixel has no product: no NC Sessions / NC Conv Rate on a product view
    assert page.locator("[data-testid=funnel-table] tr[data-key=nc_conv_rate]").count() == 0
    expect(cell(page, "meta_conv_rate", "last3")).to_have_text("8.89%")                                # Meta purchases need no pixel: 40% of 12 / 40% of 135 clicks
    assert page.locator("[data-testid=funnel-byproduct]").count() == 0
    page.locator("[data-testid=funnel-product] [data-product=all]").click()
    expect(page.locator("[data-testid=funnel-byproduct]")).to_be_visible()


def test_platform_switch_shows_google_and_meta_plus_google_on_the_upstack_basis(page):
    goto(page, "/daily?view=month")
    expect(page.locator("[data-testid=funnel-platform] [data-platform=meta]")).to_have_attribute("aria-pressed", "true")
    page.locator("[data-testid=funnel-platform] [data-platform=google]").click()
    page.wait_for_function("() => location.search.includes('platform=google')")
    expect(page.locator("[data-testid=funnel-section] h2")).to_have_text("Google funnel")
    assert page.locator("[data-testid=funnel-product]").count() == 0 and page.locator("[data-testid=funnel-account]").count() == 0      # no product or account split off Meta
    assert page.locator("[data-testid=funnel-byproduct]").count() == 0
    assert "no link clicks, landing page views or adds to cart" in page.locator("[data-testid=funnel-basis]").inner_text()           # the missing steps are said on the card
    labels = [x.inner_text() for x in page.locator("[data-testid=funnel-table] tbody:first-of-type th").all()]
    assert "Clicks" not in labels and "Page Views" not in labels and labels[-1] == "NC-ROAS" and "Sessions" in labels
    assert labels.index("NC Sessions") == labels.index("New Customers") - 1 and "NC Conv Rate" not in labels and "Meta Conv Rate" not in labels   # no new-customer purchases feed for Google
    expect(cell(page, "new_visitors", "last3")).to_have_text("60")                                    # Google: 3 x 20 first-time visitors
    cell(page, "nc_roas", "m05").click()
    steps = [x.get_attribute("data-step") for x in page.locator("[data-testid=funnel-waterfall] .wf-col").all()]
    assert steps == ["from", "cpm", "visit_rate", "atc_rate", "atc_to_customer", "aov", "to"]
    vals = [num(x) for x in page.locator("[data-testid=funnel-waterfall] .wf-value").all_inner_texts()]
    assert abs(vals[0] + sum(vals[1:-1]) - vals[-1]) < 0.005 * 7
    expect(cell(page, "spend", "last3")).to_have_text("$60")                                          # Google: 3 x $20
    page.locator("[data-testid=funnel-platform] [data-platform=both]").click()
    page.wait_for_function("() => location.search.includes('platform=both')")
    expect(page.locator("[data-testid=funnel-section] h2")).to_have_text("Meta + Google funnel")
    expect(page.locator("[data-testid=funnel-table] tr.funnel-group th")).to_have_text("Impact on Total NC ROAS")
    expect(cell(page, "spend", "last3")).to_have_text("$390")                                         # (Google 20 + Meta 110) x 3
    expect(cell(page, "nc_customers", "last3")).to_have_text("30")                                    # actual new customers, once
    expect(cell(page, "new_visitors", "last3")).to_have_text("810")                                   # (Meta 250 + Google 20) x 3: the sum of both sources
    assert "NC Conv Rate" not in [x.inner_text() for x in page.locator("[data-testid=funnel-table] tbody:first-of-type th").all()]
    page.screenshot(path=str(SHOTS / "funnel_platform_both.png"), full_page=True)
    page.locator("[data-testid=funnel-platform] [data-platform=meta]").click()
    page.wait_for_function("() => !location.search.includes('platform=')")
    expect(page.locator("[data-testid=funnel-section] h2")).to_have_text("Meta funnel")


def test_nc_sessions_and_nc_conv_rate_rows_are_ratios_of_period_sums_with_a_tooltip(page):
    goto(page)
    expect(cell(page, "new_visitors", "last3")).to_have_text("1,200")                                  # 3 days x 400
    expect(cell(page, "nc_conv_rate", "last3")).to_have_text("0.50%")                                  # 6 purchases / 1,200
    expect(cell(page, "new_visitors", "m02")).to_have_text("8,400")                                    # 28 days x 300 (February)
    expect(page.locator("[data-testid=funnel-table] tr[data-key=new_visitors] th")).to_have_attribute("title", "First-time visitors (Upstack), the closest measure of new-customer sessions")
    labels = [x.inner_text() for x in page.locator("[data-testid=funnel-table] tbody:first-of-type th").all()]
    expect(cell(page, "meta_conv_rate", "last3")).to_have_text("8.89%")                                # (3 + 1) x 3 purchases / 135 clicks
    expect(page.locator("[data-testid=funnel-table] tr[data-key=meta_conv_rate] th")).to_have_attribute("title", "Meta-reported purchases per link click (Meta attribution, includes returning customers)")
    assert labels.index("Meta Conv Rate") == labels.index("NC Conv Rate") + 1 and labels[labels.index("Meta Conv Rate") + 1] == "CPA"
    page.locator("[data-testid=funnel-account] [data-account=main]").click()
    page.wait_for_function("() => location.search.includes('account=main')")
    assert page.locator("[data-testid=funnel-table] tr[data-key=new_visitors]").count() == 0           # the pixel has no ad account
    expect(cell(page, "meta_conv_rate", "last3")).to_have_text("7.50%")                                # Main account only: 9 purchases / 120 clicks
