"""Live (/live) in the browser against the mock server (tests/ui/mock_live.py)."""
import pytest

pytestmark = pytest.mark.mock_only


def open_live(page):
    page.goto("/live")
    page.wait_for_selector("[data-testid=lvw-page]")


def text(page, testid):
    return page.locator(f"[data-testid={testid}]").first.inner_text()


def test_tiles_show_values_change_and_as_of(page):
    open_live(page)
    assert text(page, "lvw-visitors-now-value") == "42"
    assert text(page, "lvw-sales-value") == "$5,000"
    assert "▲25% vs yesterday at this time" in text(page, "lvw-orders")
    assert text(page, "lvw-roas-value") == "0.80x"
    assert "As of" in text(page, "lvw-sales") and "Not live" in text(page, "lvw-products")
    assert "Sydney" in text(page, "lvw-cities") and "/bl/sp" in text(page, "lvw-split")
    assert "Upstack 8 (40)" in text(page, "lvw-calls")
    assert page.locator("[data-testid=nav-live]").get_attribute("aria-current") == "page"


def test_no_sideways_scroll_on_a_phone(page):
    page.set_viewport_size({"width": 375, "height": 812})
    open_live(page)
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
