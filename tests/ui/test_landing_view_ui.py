"""Landing pages (/landing-pages) in the browser, against the mock server (tests/ui/mock_landing.py: the real payload builder over made-up rows).

Mock facts over Oct 12 - Nov 2 2026 (22 days), per product and day: $1,000 spend, 400 sessions, 5 purchases at $80."""
import pytest

pytestmark = pytest.mark.mock_only
FULL = "?from=2026-10-12&to=2026-11-02"


def goto(page, qs=FULL):
    page.goto("/landing-pages" + qs)
    page.wait_for_selector("[data-testid=landing-checkout-shopify-all]")
    page.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")


def total(page, product, k):
    return page.locator(f"[data-testid=landing-checkout-{product}] tr[data-k={k}] td[data-col=total]").inner_text()


def test_one_funnel_per_checkout_with_products_inside(page):
    goto(page)
    for side in ("shopify", "champ"):
        for product in ("all", "beef-liver", "vita-bull", "boneflex", "other"):
            assert page.locator(f"[data-testid=landing-checkout-{side}-{product}] thead th").count() == 24
        assert total(page, f"{side}-all", "purchases") == "66" and total(page, f"{side}-all", "nc_revenue") == "$5,280" and total(page, f"{side}-all", "aov") == "$80.00"
        assert total(page, f"{side}-beef-liver", "session_to_start") == "10.00%" and total(page, f"{side}-other", "purchases") == "22"
    assert total(page, "shopify-boneflex", "spend") == "$11,000" and total(page, "shopify-boneflex", "cpa") == "$166.67" and total(page, "shopify-boneflex", "cost_per_start") == "$25.00" and total(page, "shopify-boneflex", "session_to_purchase") == "1.50%" and total(page, "shopify-all", "roas") == "0.16"
    assert total(page, "champ-boneflex", "roas") == "0.12" and total(page, "champ-boneflex", "nc_revenue") == "$1,320" and total(page, "champ-boneflex", "rpv") == "$0.30" and total(page, "shopify-other", "spend") == "–"
    assert page.locator("[data-testid=landing-store] tbody tr").count() == 12
    names = page.locator("[data-testid=landing-checkout-shopify-all] tbody th").all_inner_texts()
    assert names[0] == "Spend" and names[-4:] == ["New-customer revenue", "Average order value", "Revenue per session", "ROAS"] and len(names) == 13
    assert "equals the store" in page.locator("[data-testid=landing-funnels-caption]").inner_text()
    assert page.locator("[data-testid=nav-landing-pages]").get_attribute("aria-current") == "page"
    traffic = page.locator("[data-testid=landing-split]")
    assert traffic.locator("[data-testid=landing-product]").count() >= 2 and traffic.locator(".ldg-entry").first.inner_text() == "All products" and traffic.locator("a").count() == 0
    assert "50%" in traffic.inner_text() and "Checkout Champ" in traffic.inner_text() and "Unidentified" not in traffic.inner_text()


def test_today_can_be_added_alone_or_hidden(page):
    page.set_viewport_size({"width": 1900, "height": 900})
    heads = lambda: page.locator("[data-testid=landing-checkout-shopify-all] thead th").all_inner_texts()
    goto(page, "?window=7d")
    assert heads()[-2:] == ["Today", "Total"] and len(heads()) == 10
    goto(page, "?window=7d&today=only")
    assert heads() == ["Metric", "Today"]
    page.locator("[data-today=hide]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-checkout-shopify-all] thead')?.innerText.includes('Total')")
    assert "Today" not in heads() and len(heads()) == 9


def test_split_summary_and_pull_button(page):
    goto(page, "?window=7d")
    split = page.locator("[data-testid=landing-split]").inner_text()
    assert split.count("Today so far") >= 2 and split.count("Selected range, without today") >= 2
    state = {"running": False, "finished_at": None, "error": "The last pull failed."}
    page.route("**/api/landing-pages/refresh", lambda route: route.fulfill(json=state))
    page.locator("[data-testid=landing-pull]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-today]').innerText.includes('The last pull failed.')")


def test_columns_by_week_or_month(page):
    goto(page)
    page.locator("[data-group=week]").click()
    heads = page.locator("[data-testid=landing-checkout-shopify-all] thead th")
    page.wait_for_function("() => document.querySelector('[data-testid=landing-checkout-shopify-all] thead')?.innerText.includes('Wk Oct 19')")
    assert heads.all_inner_texts() == ["Metric", "Wk Oct 12", "Wk Oct 19", "Wk Oct 26", "Wk Nov 2 (1d)", "Total"]
    assert total(page, "shopify-all", "purchases") == "66"
    page.locator("[data-group=month]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-checkout-shopify-all] thead')?.innerText.includes('Oct 2026')")
    assert heads.all_inner_texts() == ["Metric", "Oct 2026 (20d)", "Nov 2026 (2d)", "Total"]


def test_no_sideways_scroll_at_375(page):
    page.set_viewport_size({"width": 375, "height": 812})
    goto(page)
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_stat_sig_compares_the_two_checkouts_for_the_range(page):
    goto(page)
    card = page.locator("[data-testid=landing-statsig-card]")
    assert card.locator(".ab-card").count() == 3 and "Conversion Rate" in card.inner_text() and "Two-proportion z test" in card.inner_text()
    shop, champ = [r.locator("td").all_inner_texts() for r in (card.locator("tr[data-k=shopify]"), card.locator("tr[data-k=champ]"))]
    assert shop[1] == "4,400" and shop[2] == "66" and shop[4] == "1.50%" and champ[4].startswith("1.50%")
    assert "Not significant" in card.locator("[data-testid=landing-statsig-detail]").inner_text() and "p-value 1.000" in card.inner_text()
    card.locator("[data-tab=boneflex]").click()
    assert card.locator("[data-tab=boneflex]").get_attribute("aria-pressed") == "true" and card.locator("tr[data-k=shopify] td").nth(1).inner_text() == "4,400"


def test_the_date_picker_allows_today(page):
    import datetime as dt
    from zoneinfo import ZoneInfo
    goto(page)
    page.wait_for_function("() => document.getElementById('range-to').max >= new Date().toISOString().slice(0, 10).replace(/.$/, '0')")
    today = dt.datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    assert page.locator("#range-to").get_attribute("max") == today
