"""Landing pages (/landing-pages) in the browser, against the mock server (tests/ui/mock_landing.py: the real payload builder over made-up rows).

Mock facts over Oct 12 - Nov 2 2026 (22 days), per product and day: $1,000 spend, 400 sessions, 5 purchases at $80."""
import pytest

pytestmark = pytest.mark.mock_only
FULL = "?from=2026-10-12&to=2026-11-02"


def goto(page, qs=FULL):
    page.goto("/landing-pages" + qs)
    page.wait_for_selector("[data-testid=landing-funnel-all]")
    page.wait_for_function("() => !document.querySelector('#view').hasAttribute('aria-busy')")


def total(page, product, k):
    return page.locator(f"[data-testid=landing-funnel-{product}] tr[data-k={k}] td[data-col=total]").inner_text()


def test_one_table_for_all_and_one_per_product(page):
    goto(page)
    for product in ("all", "beef-liver", "vita-bull", "boneflex"):
        assert page.locator(f"[data-testid=landing-funnel-{product}] thead th").count() == 24
    assert total(page, "all", "spend") == "$22,000" and total(page, "all", "cpa") == "$200.00" and total(page, "boneflex", "roas") == "0.40"
    assert total(page, "beef-liver-champ", "spend") == "$11,000" and page.locator("[data-testid=landing-store] tbody tr").count() == 12
    names = page.locator("[data-testid=landing-funnel-all] tbody th").all_inner_texts()
    assert names[0] == "Spend" and names[-2:] == ["CPA", "ROAS"] and len(names) == 15
    assert "Checkout Champ" in page.locator("[data-testid=landing-caption]").inner_text()
    assert page.locator("[data-testid=nav-landing-pages]").get_attribute("aria-current") == "page"
    assert "50% Checkout Champ, 50% Shopify" in page.locator("[data-testid=landing-split]").inner_text()
    routing = page.locator("[data-testid=landing-routing]")
    assert routing.get_attribute("open") is None
    routing.locator("summary").click()
    assert "50%" in routing.inner_text()


def test_today_can_be_added_alone_or_hidden_and_funnels_sit_side_by_side(page):
    page.set_viewport_size({"width": 1900, "height": 900})
    heads = lambda: page.locator("[data-testid=landing-funnel-all] thead th").all_inner_texts()
    goto(page, "?window=7d")
    assert heads()[-2:] == ["Today", "Total"] and len(heads()) == 10
    goto(page, "?window=7d&today=only")
    assert heads() == ["Metric", "Today"]
    tops = [page.locator(f"[data-testid=landing-funnel-all{s}]").bounding_box()["y"] for s in ("", "-shopify", "-champ")]
    assert tops[0] == tops[1] == tops[2]
    page.locator("[data-today=hide]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-funnel-all] thead')?.innerText.includes('Total')")
    assert "Today" not in heads() and len(heads()) == 9


def test_split_summary_and_pull_button(page):
    goto(page, "?window=7d")
    split = page.locator("[data-testid=landing-split]").inner_text()
    assert "Set now: 50% Checkout Champ, 50% Shopify" in split and "Today\u2019s sessions: 50% Checkout Champ, 50% Shopify" in split
    assert split.count("Today\u2019s sessions") == 2                  # Vita Bull too, though the redirect spells it differently
    state = {"running": False, "finished_at": None, "error": "The last pull failed."}
    page.route("**/api/landing-pages/refresh", lambda route: route.fulfill(json=state))
    page.locator("[data-testid=landing-pull]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-today]').innerText.includes('The last pull failed.')")


def test_columns_by_week_or_month(page):
    goto(page)
    page.locator("[data-group=week]").click()
    heads = page.locator("[data-testid=landing-funnel-all] thead th")
    page.wait_for_function("() => document.querySelector('[data-testid=landing-funnel-all] thead')?.innerText.includes('Wk Oct 19')")
    assert heads.all_inner_texts() == ["Metric", "Wk Oct 12", "Wk Oct 19", "Wk Oct 26", "Wk Nov 2 (1d)", "Total"]
    assert total(page, "all", "spend") == "$22,000"
    page.locator("[data-group=month]").click()
    page.wait_for_function("() => document.querySelector('[data-testid=landing-funnel-all] thead')?.innerText.includes('Oct 2026')")
    assert heads.all_inner_texts() == ["Metric", "Oct 2026 (20d)", "Nov 2026 (2d)", "Total"]


@pytest.mark.allow_errors
def test_unreachable_services_show_error_states(page):
    page.route("**/api/landing-pages/routing", lambda route: route.fulfill(json={"status": "unavailable", "error": "The routing map cannot be shown.", "entries": [], "facts": []}))
    goto(page)
    page.locator("[data-testid=landing-routing] summary").click()
    assert "cannot be shown" in page.locator("[data-testid=landing-routing-error]").inner_text()


def test_no_sideways_scroll_at_375(page):
    page.set_viewport_size({"width": 375, "height": 812})
    goto(page)
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
