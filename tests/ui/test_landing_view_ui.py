"""Landing pages (/landing-pages) in the browser, against the mock server (tests/ui/mock_landing.py: the real payload builders over made-up rows).

Mock facts over Oct 12 - Nov 2 2026 (22 days): try-beef-liver spends 22,000 and shop.lonvera.com/bl/sp 11,000; an ad with no known link 2,200; Total $35,200.
Checkout test (Dec 3 - Dec 4): spend on the bl/sp link $1,000 over 400 new visitors, so $2.50 a visitor."""
import pytest

pytestmark = pytest.mark.mock_only
FULL = "?from=2026-10-12&to=2026-11-02"


def goto(page, qs=FULL):
    page.goto("/landing-pages" + qs)
    page.wait_for_selector("[data-testid=landing-table]")
    page.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")


def rows(page, testid="landing-table"):
    return page.evaluate("(t) => [...document.querySelectorAll(`[data-testid=${t}] tbody tr[data-key]`)].map(tr => [...tr.children].map(td => td.innerText.trim()))", testid)


def test_pages_unmatched_rows_total_and_caption(page):
    goto(page)
    r = rows(page)
    names = [x[0].split("\n")[0] for x in r]
    assert names[:2] == ["lonvera.com/pages/try-beef-liver", "shop.lonvera.com/bl/sp"]
    assert names[2:] == ["Meta ads with no known link", "Orders that started on a page no ad links to"]
    assert r[0][1] == "Beef Liver" and r[0][4] == "88" and r[0][5] == "$50.00" and r[0][6] == "$22,000" and r[0][9] == "0.80" and r[0][11] == "$100.00"
    assert r[2][2] == "" and r[2][4] == "" and r[2][5] == ""                                   # a spend-only row reads blank, not 0
    total = page.evaluate("() => [...document.querySelector('[data-testid=landing-table] tfoot tr.total').children].map(td => td.innerText.trim())")
    assert total[0] == "Total" and total[6] == "$35,200"
    cap = page.locator("[data-testid=landing-caption]").inner_text()
    assert "new-customer" in cap and "—" not in page.locator("[data-level=landing-pages]").inner_text()
    assert "of new customers’ orders are placed on a page" in page.locator("[data-testid=landing-coverage]").inner_text()
    assert page.locator("[data-testid=nav-landing-pages]").get_attribute("aria-current") == "page"


def test_routing_map_test_readout_and_spend_input(page):
    goto(page)
    routing = page.locator("[data-testid=landing-routing]").inner_text()
    assert "shop.lonvera.com/bl/sp" in routing and "50%" in routing and "Checkout Champ checkout" in routing and "Shopify checkout" in routing and "30 days" in routing
    assert "New customers only" in page.locator("[data-level=landing-pages] .pagehead").inner_text()
    assert "Too early" in page.locator("[data-testid=landing-verdict-beef-liver]").inner_text()
    projection = rows(page, "landing-projection-beef-liver")
    assert projection[0][0].startswith("shop.lonvera.com/bl/sp") and projection[0][1] == "50.0%" and projection[0][2] == "$500"
    box = page.locator("[data-testid=landing-spend-beef-liver]")
    box.fill("4000")
    box.press("Enter")
    page.wait_for_function("() => document.querySelector('[data-testid=landing-projection-beef-liver] tbody tr td:nth-child(3)').innerText.trim() === '$2,000'")


def test_conversion_breakdown_periods_and_charts(page):
    goto(page)
    assert "Latest whole week" in page.locator("[data-testid=landing-periods]").inner_text()
    assert any(r[0].startswith("Beef Liver") for r in rows(page, "landing-conversion-table"))
    assert page.locator("[data-testid=landing-trend-visits] canvas").count() == 1
    page.select_option("[data-testid=landing-by]", "checkout")
    page.wait_for_function("() => /Checkout Champ/.test(document.querySelector('[data-testid=landing-conversion-table]')?.innerText || '')")
    champ = next(r for r in rows(page, "landing-conversion-table") if r[0].startswith("Checkout Champ"))
    assert champ[1] == "" and champ[4] == "" and champ[3].startswith("14")


@pytest.mark.allow_errors
def test_unreachable_redirect_service_shows_error_states(page):
    page.route("**/api/landing-pages/routing", lambda route: route.fulfill(json={"status": "unavailable", "error": "The routing map cannot be shown: the redirect service did not answer.",
                                                                                  "entries": [], "facts": []}))
    page.route("**/api/landing-pages/test*", lambda route: route.fulfill(status=500, json={"error": "boom"}))
    goto(page)
    assert "cannot be shown" in page.locator("[data-testid=landing-routing-error]").inner_text()
    assert "could not be loaded" in page.locator("[data-testid=landing-test]").inner_text()
    assert page.locator("[data-testid=landing-table]").count() == 1


def test_product_filter_and_no_sideways_scroll_at_375(page):
    goto(page, FULL + "&product=vita-bull")
    assert [x[0] for x in rows(page)] == ["Meta ads with no known link"]
    page.set_viewport_size({"width": 375, "height": 812})
    goto(page)
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
