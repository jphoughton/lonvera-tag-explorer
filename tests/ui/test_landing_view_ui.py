"""Landing pages (/landing-pages) in the browser, against the mock server (tests/ui/mock_landing.py: the real payload builders over made-up rows).

Mock facts over Oct 12 - Nov 2 2026 (22 days): Meta spend $35,200 + Google $1,100 = $36,300; 176 new customers; revenue $11,000.
The per-day table has one column per day."""
import pytest

pytestmark = pytest.mark.mock_only
FULL = "?from=2026-10-12&to=2026-11-02"


def goto(page, qs=FULL):
    page.goto("/landing-pages" + qs)
    page.wait_for_selector("[data-testid=landing-table]")
    page.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")


def cell(page, level, k):
    return page.locator(f"[data-testid=landing-table] tr[data-level={level}] td[data-k={k}]").first


def test_headline_total_reconciles_and_table_expands(page):
    goto(page)
    head = page.locator("[data-testid=landing-headline]")
    assert head.locator("[data-k=spend]").inner_text().endswith("$36,300") and head.locator("[data-k=cpa]").inner_text().endswith("$206.25")
    assert cell(page, "total", "spend").inner_text() == "$36,300" and cell(page, "total", "cpa").inner_text() == "$206.25" and cell(page, "total", "orders").inner_text() == "176"
    labels = page.locator("[data-testid=landing-table] tbody th.labelcol").all_inner_texts()
    assert "Google spend" in labels and "Orders with no page" not in labels
    assert page.locator("[data-testid=landing-daily] thead th").count() == 23
    names = page.locator("[data-testid=landing-daily] tbody th").all_inner_texts()
    assert {"Checkout started", "Checkout-start rate", "Cost per add to cart", "Cost per checkout start"} <= set(names) and names.index("ROAS") == names.index("CPA") + 1
    grain = page.locator("[data-testid=landing-grain]")
    grain.locator("[data-grain=month]").click()
    assert page.locator("[data-testid=landing-daily] thead th").count() == 3 and "Partial" in page.locator("[data-testid=landing-daily] thead").inner_text()
    grain.locator("[data-grain=day]").click()
    assert page.locator("[data-testid=landing-projection] tr[data-arm=champ]").count() >= 1
    assert head.locator("[data-k=cost_per_visitor]").count() == 1
    page.locator("[data-testid=landing-table] tr[data-level=product] button").first.click()
    assert page.locator("[data-testid=landing-table] tr[data-level=page]").count() == 0
    heads = page.locator("[data-testid=landing-table] thead th").all_inner_texts()
    assert "Checkout started" not in heads and "Orders" in heads            # nothing in the column for the range: left out
    blank = page.locator("[data-testid=landing-table] tr[data-level=unassigned] td[data-k=orders]").first
    assert blank.inner_text() == "–"
    assert page.locator("[data-testid=nav-landing-pages]").get_attribute("aria-current") == "page"


def test_pages_card_shows_upstack_people(page):
    goto(page)
    table = page.locator("[data-testid=landing-pages-table]")
    table.locator("tr[data-level=checkout] button").first.click()
    assert table.locator("tr[data-level=page]").count() >= 1
    assert table.locator("tr[data-level=total] td[data-k=purchases]").inner_text() == "20"
    text = page.locator("[data-testid=landing-pages-caption]").inner_text()
    assert "page rows add to 21" in text and "Share of actual new-customer orders" in text


def test_test_card_and_routing_toggle(page):
    goto(page)
    assert "Too early" in page.locator("[data-testid=landing-verdict-beef-liver]").inner_text()
    routing = page.locator("[data-testid=landing-routing]")
    assert routing.get_attribute("open") is None
    routing.locator("summary").click()
    assert "50%" in routing.inner_text()


@pytest.mark.allow_errors
def test_unreachable_services_show_error_states(page):
    page.route("**/api/landing-pages/routing", lambda route: route.fulfill(json={"status": "unavailable", "error": "The routing map cannot be shown.", "entries": [], "facts": []}))
    page.route("**/api/landing-pages/test*", lambda route: route.fulfill(status=500, json={"error": "boom"}))
    goto(page)
    assert "could not be loaded" in page.locator("[data-level=landing-pages]").inner_text()
    page.locator("[data-testid=landing-routing] summary").click()
    assert "cannot be shown" in page.locator("[data-testid=landing-routing-error]").inner_text()


def test_no_sideways_scroll_at_375(page):
    page.set_viewport_size({"width": 375, "height": 812})
    goto(page)
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
