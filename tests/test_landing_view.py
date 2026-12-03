"""Landing pages: page keys, the two nightly pulls (visits, new customers' orders), and the pure payload builders: the page table (app/landing_view.py) and the checkout test readout (app/landing_test.py). All rows are made up."""
import datetime as dt
from pathlib import Path

import pytest

from app import landing_test as T, landing_view as M, queries as q
from etl import landing_orders as LO, page_paths as P, page_visits as V

D = dt.date
ROOT = Path(__file__).resolve().parents[1]
TRY, SP, AGE = "https://lonvera.com/pages/try-beef-liver", "https://shop.lonvera.com/bl/sp", "https://shop.lonvera.com/getting-older"
A1, A2, A3, A4, A5 = ("120000000000000001", "120000000000000002", "120000000000000003", "120000000000000004", "120000000000000005")
NAMES = {"vita-bull": "Vita Bull", "beef-liver": "Beef Liver", "boneflex": "Boneflex"}


def order(day, checkout="Shopify", total=50.0, path=None, tag=None, content=None, product="BeefLiver", term=None):
    return {"order_date": day, "processed_at": dt.datetime.combine(day, dt.time(18)), "checkout": checkout, "product": product, "total_price": total, "landing_path": path,
            "redirect_tag": tag, "utm_content": content, "utm_term": term}


class Src:
    """Per day over [first, last]: the visits and ad rows given; orders as listed. 10 new customers, $600 revenue and $20 of Google spend a day."""

    def __init__(self, first=D(2026, 11, 1), last=D(2026, 11, 7), visits=None, orders=(), ads=(), links=None, orders_first=None, orders_last=None, ad_visits=()):
        self.first, self.last, self.orders_first, self.orders_last = first, last, orders_first or first, orders_last or last
        self.v, self.o, self.a, self.av = visits or {}, list(orders), list(ads), list(ad_visits)
        self.links = links if links is not None else [{"ad_id": A1, "url": TRY, "product": "beef-liver"}, {"ad_id": A2, "url": SP, "product": "beef-liver"}]

    def _days(self, lo, hi):
        return [self.first + dt.timedelta(days=i) for i in range((self.last - self.first).days + 1) if lo <= self.first + dt.timedelta(days=i) <= hi]

    def product_names(self):
        return NAMES

    def ad_links(self):
        return self.links

    def ad_spend(self, lo, hi):
        n = len(self._days(lo, hi))
        return [{"ad_id": a, "product": p, "spend": s * n} for a, p, s, _r, _c in self.a]

    def ad_visits(self, lo, hi):
        return [{"ad_id": a, "path": p, "visits": n} for a, p, n in self.av]

    def daily(self, lo, hi):
        return [{"day": d, "meta_spend": sum(a[2] for a in self.a), "google_spend": 20.0, "new_customers": 10, "revenue": 600.0} for d in self._days(lo, hi)]

    def orders(self, lo, hi):
        return [o for o in self.o if lo <= o["order_date"] <= hi]

    def visits(self, lo, hi):
        return [{"day": d, "path": p, "visits": n, "atc_visits": n // 10, "ic_visits": 3 if p.endswith("checkout") else 0} for d in self._days(lo, hi) for p, n in self.v.items()]

    funnel_rows: list = []
    seen: dict = {"/pages/try-beef-liver": (0, 30), "/bl/sp": (20, 0)}      # page -> people reaching (Checkout Champ, Shopify) checkout, each day

    def checkout_days(self, lo, hi):
        return [{"day": d, "path": p, "champ": c, "shopify": s} for d in self._days(lo, hi) for p, (c, s) in self.seen.items()]

    no_starts: tuple = ()

    def checkout_starts(self, lo, hi):
        return [{"day": d, "shopify": 12, "champ": 8} for d in self._days(lo, hi) if d not in self.no_starts]

    def product_spend_daily(self, lo, hi):
        return [{"day": d, "product": p, "spend": s} for d in self._days(lo, hi) for _a, p, s, _r, _c in self.a]

    funnel_stored: list = []

    def funnel_windows(self, lo, hi):
        return self.funnel_stored

    def funnel(self, lo, hi):
        return self.funnel_rows

    def spans(self):
        return {"visits": (self.first, self.last), "ad_visits": (self.first, self.last), "actuals": (self.first, self.last), "orders": (self.orders_first, self.orders_last),
                "spend": (self.first, self.last)}


# ------------------------------------------------------------------------------------------------- keys and pulls

def test_page_keys_normalise_and_private_addresses_are_never_kept():
    assert P.page_key("https://lonvera.com/pages/Try-Beef-Liver/?utm_source=x#top") == P.page_key("/pages/try-beef-liver") == "/pages/try-beef-liver"
    assert P.page_key("https://shop.lonvera.com/bl/sp?lvr=a") == "/bl/sp" and P.page_key("/en-gb/pages/x") == "/pages/x" and P.page_key("https://www.lonvera.com/") == "/"
    assert P.page_key("https://other.example.com/b") == "other.example.com/b"
    for private in ("/59129069641/orders/abc/authenticate", "/checkouts/cn/Z2NwLXVzLWVhc3QxOjAx", "/a/account/login", "/cart/c/hWN8abc123?key=1", "/account"):
        assert P.page_key(private) == P.PRIVATE_KEY, private
    assert P.page_key("") is None and P.page_key(None) is None


def test_visit_rows_are_keyed_added_and_stripped_of_private_paths():
    row = lambda path, event, n: {"dt": "2026-12-01T00:00:00.000", "path": path, "event_name": event, "tracked.sessions": n}
    got = V.shape([row("/pages/a", "page_view", 30), row("/pages/A/", "page_view", 2), row("/pages/a", "add_to_cart", 4), row("/checkouts/xyz", "page_view", 9),
                   row("/pages/only-cart", "add_to_cart", 3), row("/pages/a", "initiate_checkout", 2), row("/b", "page_view", 0), row("/pages/a", "purchase", 5)])
    assert got == {(D(2026, 12, 1), "/pages/a"): [32, 4, 2]}
    ad = lambda content, path, n: {"dt": "2026-12-01T00:00:00", "utm_content": content, "path": path, "tracked.sessions": n}
    assert V.shape_ads([ad(A1, "/pages/a", 5), ad(A1, "/pages/A/", 1), ad("None", "/pages/a", 9), ad(A1, "/checkouts/x", 4)]) == {(D(2026, 12, 1), A1, "/pages/a"): 6}
    assert V.chunks(D(2026, 11, 1), D(2026, 11, 10)) == [(D(2026, 11, 1), D(2026, 11, 7)), (D(2026, 11, 8), D(2026, 11, 10))]


def raw_order(xid=1, source="web", tags="", total="59.00", cancelled=None, test="false", landing="/pages/try-beef-liver?lvr=a", utm=None, lines=None):
    return (xid, "7000000000001", dt.datetime(2026, 12, 3, 4, 30), total, source, tags, cancelled, test, landing, utm,
            lines if lines is not None else [{"sku": "LV-BLC180", "p": "59.00", "q": "1", "d": "0"}], dt.datetime(2026, 12, 3, 5))


def test_only_a_new_customers_first_real_sale_is_stored():
    got = LO.order_row(raw_order(), {1})
    d = dict(zip(LO.COLS, got))
    assert d["order_date"] == D(2026, 12, 2) and d["checkout"] == "Shopify" and d["landing_path"] == "/pages/try-beef-liver" and d["redirect_tag"] == "a"
    assert float(d["total_price"]) == 59.0 and d["product"] == "BeefLiver"
    assert LO.order_row(raw_order(), set()) is None                                                      # a returning customer
    assert LO.order_row(raw_order(source=LO.CHECKOUT_CHAMP_SOURCE, tags="Recurring"), {1}) is None
    assert LO.order_row(raw_order(source=LO.CHECKOUT_CHAMP_SOURCE, tags=""), {1}) is None
    champ = LO.order_row(raw_order(source=LO.CHECKOUT_CHAMP_SOURCE, tags="New Sale, LV", landing=None, utm={"utm_source": "facebook", "utm_content": A2}), {1})
    assert dict(zip(LO.COLS, champ))["checkout"] == "CheckoutChamp" and dict(zip(LO.COLS, champ))["utm_content"] == A2
    for bad in (raw_order(cancelled="2026-12-03"), raw_order(test="true"), raw_order(total="0.00"), raw_order(tags="Replacement Order"), raw_order(source="tiktok")):
        assert LO.order_row(bad, {1}) is None, bad


def test_main_product_is_the_largest_line_of_ours():
    lines = [{"sku": "LV-VBULL", "p": "10", "q": "1", "d": "0"}, {"sku": "LV-BLC180", "p": "30", "q": "2", "d": "5"}, {"sku": "INSURANCE", "p": "99", "q": "1", "d": "0"}]
    assert LO.main_product(lines) == "BeefLiver" and LO.main_product([]) is None


def test_nightly_scripts_have_the_nonfatal_landing_steps():
    etl = (ROOT / "scripts" / "deploy" / "run_etl.sh").read_text()
    assert "python -m etl.page_visits || echo" in etl and "python -m etl.landing_pages --no-pages || echo" in etl
    assert etl.index("python -m etl.run_daily") < etl.index("python -m etl.landing_pages --no-pages || echo")
    assert "python -m etl.landing_orders || echo" in (ROOT / "scripts" / "deploy" / "run_feeds.sh").read_text()


# ------------------------------------------------------------------------------------------------- the view

META = q.DataMeta(daily_start=D(2026, 5, 6), data_through=D(2026, 11, 7), impressions_from=D(2026, 5, 6))
WINDOW = q.parse_window({"from": "2026-11-01", "to": "2026-11-07"}, META)
PAGE = "/pages/try-beef-liver"


def view_src(**kw):
    day = D(2026, 11, 2)
    ads = [(A1, "beef-liver", 100.0, 0, 0), (A2, "beef-liver", 40.0, 0, 0), (A5, "vita-bull", 10.0, 0, 0)]
    orders = [order(day, total=100.0, path=PAGE), order(day, total=50.0, path=PAGE), order(day, total=30.0), order(day, "CheckoutChamp", total=90.0, content=A2),
              order(day, "CheckoutChamp", total=70.0, content=A1)]
    return Src(visits={PAGE: 80, "/bl/sp": 20, "/bl/checkout": 60}, orders=orders, ads=ads, ad_visits=[(A1, PAGE, 3), (A1, "/bl/sp", 1)], **kw)


def test_headline_is_blended_actuals_and_the_total_matches():
    d = M.build(view_src(), WINDOW, META)
    h = d["headline"]
    assert h["spend"] == 1190.0 and h["new_customers"] == 70 and h["cpa"] == 17.0 and h["revenue"] == 4200.0 and h["roas"] == round(4200 / 1190, 2)
    assert h["visitors"] == 700 and h["cost_per_visitor"] == 1.7
    assert d["total"]["spend"] == h["spend"] and d["total"]["cpa"] == h["cpa"] and d["total"]["roas"] == h["roas"] and d["total"]["orders"] == 70
    assert round(sum(r["spend"] or 0 for r in d["products"] + d["unassigned"]), 2) == h["spend"]
    assert sum(r["orders"] or 0 for r in d["products"] + d["unassigned"]) == 70


def test_spend_follows_visits_and_orders_are_never_traced_to_ads():
    d = M.build(view_src(), WINDOW, META)
    bl = next(p for p in d["products"] if p["slug"] == "beef-liver")
    assert bl["spend"] == 980.0 and bl["orders"] == 5 and bl["cpa"] == 196.0 and bl["atc"] == 112 and bl["checkout_started"] == 21 and bl["cost_per_visitor"] == 1.4
    groups = {c["label"]: c for c in bl["rows"]}
    shop, champ = groups["Shopify"], groups["Checkout Champ"]
    assert shop["orders"] == 3 and champ["orders"] == 2 and shop["spend"] == 525.0 and champ["spend"] == 175.0 and groups[M.NO_VISIT]["spend"] == 280.0
    page = next(r for r in shop["rows"] if r["key"] == PAGE)
    assert page["orders"] == 2 and page["aov"] == 75.0 and page["cpa"] == 262.5 and page["visitors"] == 560 and page["cost_per_visitor"] == 0.94
    cc_page = next(r for r in champ["rows"] if r["key"] == "/bl/sp")
    assert cc_page["orders"] is None and cc_page["cpa"] is None and "carry no page" in cc_page["why"]["cpa"]
    assert [r["orders"] for r in champ["rows"] if r["key"] == "no_page"] == [2] and d["orders_without_page"] == 68
    assert next(p for p in d["products"] if p["slug"] == "vita-bull")["rows"][-1]["label"] == M.NO_VISIT


def test_a_page_that_moved_checkout_is_divided_by_day():
    src = view_src()
    moved = D(2026, 11, 5)                  # try-beef-liver sent buyers to Checkout Champ for 4 days, then to Shopify for 3
    src.checkout_days = lambda lo, hi: [{"day": d, "path": PAGE, "champ": 30 if d < moved else 0, "shopify": 0 if d < moved else 30} for d in src._days(lo, hi)]
    d = M.build(src, WINDOW, META)
    bl = next(p for p in d["products"] if p["slug"] == "beef-liver")
    groups = {c["label"]: c for c in bl["rows"]}
    assert groups["Checkout Champ"]["visitors"] == 320 and groups["Shopify"]["visitors"] == 240 and groups["Checkout not clear"]["visitors"] == 140
    assert groups["Shopify"]["orders"] == 3 and bl["orders"] == 5 and round(sum(c["spend"] or 0 for c in bl["rows"]), 2) == bl["spend"]
    row = next(r for r in d["checkout_projection"]["rows"] if r["slug"] == "beef-liver")
    assert row["days"] == 0 and row["why"] and row["shopify"]["cpa"] is None          # a fifth of each day's visits is unclear: no day can be used


def test_checkout_slug():
    assert M.checkout_slug("/vb/checkout-a") == M.checkout_slug("/vb/checkout") == "vita-bull" and M.checkout_slug("/checkout/bl-3") is None


def test_projection_uses_the_product_cost_per_visitor_for_both_checkouts_and_states_its_days():
    d = M.build(view_src(), WINDOW, META)
    p = d["checkout_projection"]
    bl = next(r for r in p["rows"] if r["slug"] == "beef-liver")
    shop, champ = bl["shopify"], bl["champ"]
    cpv = 980.0 / (shop["visitors"] + champ["visitors"])
    assert shop["visitors"] == 560 and champ["visitors"] == 140 and shop["orders"] == 3 and champ["orders"] == 2
    assert shop["cpa"] == round(cpv / (3 / 560), 2) and champ["roas"] == round(80.0 * (2 / 140) / cpv, 2)
    assert (p["asked_from"], p["from"], bl["from"], bl["to"], bl["days"], shop["days"]) == ("2026-11-01", "2026-11-01", "2026-11-01", "2026-11-07", 7, 7)


def test_weeks_and_months_take_ratios_from_sums_and_mark_partial():
    d = M.build(view_src(), WINDOW, META)
    month = d["monthly"][0]
    assert month["partial"] and month["visitors"] == 700 and month["cvr"] == 0.1 and month["cpa"] == 17.0
    assert [w["day"] for w in d["weekly"]] == ["2026-10-26", "2026-11-02"] and d["weekly"][0]["partial"] and d["weekly"][0]["spend"] == 170.0


def test_daily_columns_and_partial_visit_coverage():
    d = M.build(view_src(), WINDOW, META)
    day = d["daily"][0]
    assert len(d["daily"]) == 7 and day["visitors"] == 100 and day["atc"] == 16 and day["orders"] == 10 and day["spend"] == 170.0
    assert day["cvr"] == 0.1 and day["atc_rate"] == 0.16 and day["cost_per_visitor"] == 1.7 and day["cpa"] == 17.0
    assert day["checkout_started"] == 20 and day["start_rate"] == 0.2 and day["cost_per_atc"] == 10.62 and day["cost_per_start"] == 8.5 and day["roas"] == 3.53
    month = d["monthly"][0]                                                    # ratios from the period sums
    assert month["checkout_started"] == 140 and month["cost_per_start"] == 8.5 and month["cost_per_atc"] == 10.62 and month["start_rate"] == 0.2 and month["roas"] == 3.53
    gap = view_src()
    gap.no_starts = (D(2026, 11, 3),)                                          # one day without a count: no partial total for its week and month
    g = M.build(gap, WINDOW, META)
    assert g["monthly"][0]["checkout_started"] is None and g["monthly"][0]["cost_per_start"] is None and g["monthly"][0]["start_rate"] is None and g["monthly"][0]["roas"] == 3.53
    src = view_src()
    src.spans = lambda: {**Src.spans(src), "visits": (D(2026, 11, 4), D(2026, 11, 7))}
    part = M.build(src, WINDOW, META)
    assert part["headline"]["visitors"] is None and part["headline"]["cost_per_visitor"] is None and "not loaded for every day" in part["warning"]


# ------------------------------------------------------------------------------------------------- checkout test

ROUTES = [{"product": "Beef Liver", "kind": "ad_link", "entry": SP, "via": None, "notes": [], "destinations": [
              {"checkout": "CheckoutChamp", "url": SP, "share": 50, "tag": None}, {"checkout": "Shopify", "url": "https://lonvera.com/pages/try-beef-liver-s", "share": 17.5, "tag": "a"},
              {"checkout": "Shopify", "url": "https://lonvera.com/pages/landing-a", "share": 32.5, "tag": "b"}]},
          {"product": "Beef Liver", "kind": "page_redirect", "entry": TRY, "via": "https://shop.lonvera.com/try-bl", "notes": [], "destinations": [
              {"checkout": "CheckoutChamp", "url": SP, "share": 50, "tag": None}, {"checkout": "Shopify", "url": "https://lonvera.com/pages/try-beef-liver-s", "share": 50, "tag": "t"}]}]


def test_statistics_against_hand_computed_values():
    c = T.conversion_test(60, 1000, 40, 1000)
    assert c["diff"] == pytest.approx(0.02) and c["p"] == pytest.approx(0.0403, abs=0.001) and c["low"] == pytest.approx(0.0009, abs=0.0005)
    assert T.needed_per_side(0.04) == pytest.approx(17950, rel=0.03)
    w = T.welch_test(1000, 3000, 180000, 1000, 2000, 120000)
    assert w["diff"] == pytest.approx(1.0) and 0 < w["p"] < 1
    assert T.sample_ratio(500, 500, 0.5)["mismatch"] is False and T.sample_ratio(700, 300, 0.5)["mismatch"] is True
    assert T.conversion_test(0, 0, 1, 10) is None and T.needed_per_side(0) is None


def test_verdict_waits_for_orders_and_days():
    a = {"visitors": 5000, "orders": 300, "revenue": 18000, "revenue_sq": 1_100_000}
    b = {"visitors": 5000, "orders": 200, "revenue": 12000, "revenue_sq": 740_000}
    assert T.compare(a, b, 7, "Checkout Champ", "Shopify")["verdict"] == "Checkout Champ ahead"
    assert T.compare(b, a, 7, "Checkout Champ", "Shopify")["verdict"] == "Shopify ahead"
    assert T.compare(a, a, 7, "Checkout Champ", "Shopify")["verdict"] == "No clear difference"
    assert T.compare(a, b, 6, "Checkout Champ", "Shopify")["verdict"] == "Too early"
    assert T.compare(a, {**b, "orders": 49}, 7, "Checkout Champ", "Shopify")["verdict"] == "Too early"
    assert T.compare({**a, "visitors": None}, b, 7, "Checkout Champ", "Shopify")["verdict"] == "Visitor counts unavailable"


def visitors(days):
    out = []
    for d in [D(2026, 12, 2), *days]:
        for path, variant, source, n in (("/bl/sp", "k", "ccnew", 100), ("/bl/sp", "s", "ccnew", 80), ("/try-bl", "k", "ccnew", 10), ("/try-bl", "s", "ccnew", 10),
                                         ("/bl/sp", "a", "new", 28), ("/applovin/beef-liver", "b", "new", 52)):
            out.append({"date": d, "path": path, "variant": variant, "source": source, "n": n})
    return out


def readout_src():
    days = [D(2026, 12, 3), D(2026, 12, 4)]
    a_page, b_page = "/pages/try-beef-liver-s", "/pages/landing-a"
    orders = []
    for d in days:
        orders += [order(d, "CheckoutChamp", total=80.0, content=A2) for _ in range(20)] + [order(d, "CheckoutChamp", total=80.0, content=A1), order(d, "CheckoutChamp", total=80.0)]
        orders += [order(d, total=60.0, path=a_page, tag="a") for _ in range(2)] + [order(d, total=60.0, path=a_page, tag="t")] + [order(d, total=70.0, path=b_page, tag="b") for _ in range(3)]
        orders += [order(d, total=55.0, path=a_page), order(d, total=55.0)]
    links = [{"ad_id": A2, "url": SP, "product": "beef-liver"}, {"ad_id": A1, "url": "https://shop.lonvera.com/bl-old", "product": "beef-liver"}]
    return Src(first=D(2026, 12, 1), last=D(2026, 12, 4), orders_last=D(2026, 12, 5), orders=[*orders, order(D(2026, 12, 5), total=1.0)], ads=[(A2, "beef-liver", 1000.0, 500.0, 5.0)], links=links)


def test_readout_variants_projection_and_matching():
    d = T.build_test(readout_src(), ROUTES, visitors([D(2026, 12, 3), D(2026, 12, 4)]), D(2026, 12, 6))
    assert d["through"] == "2026-12-04" and d["days"] == 2 and d["message"] is None
    p = d["products"][0]
    assert p["visitors"] == 400 and p["spend"] == 2000.0 and p["cost_per_visitor"] == 5.0 and p["assigned_since_start"] == {"champ": 330, "shopify": 270}
    v = {x["label"]: x for x in p["variants"]}
    champ, shop = v["Checkout Champ"], v["Shopify (all pages)"]
    assert champ["visitors"] == 220 and champ["orders"] == 44 and champ["cvr"] == 0.2 and champ["spend"] == 1100.0 and champ["cpa"] == 25.0 and champ["roas"] == 3.2
    assert shop["visitors"] == 180 and shop["orders"] == 12
    assert v["Shopify page lonvera.com/pages/try-beef-liver-s (tag t)"]["visitors"] == 20 and v["Shopify page lonvera.com/pages/landing-a (tag b)"]["visitors"] == 104
    assert p["comparison"]["verdict"] == "Too early"
    assert p["matching"] == {"online_orders": 16, "with_landing_address": 14, "with_tag": 12, "counted_for_shopify": 12, "on_test_pages": 14, "on_test_pages_tagged": 12}
    rows = {r["page"]: r for r in p["projection"]["rows"]}
    cc = rows["shop.lonvera.com/bl/sp"]
    assert cc["share"] == 0.5 and cc["spend"] == 1000.0 and cc["visitors"] == 200 and cc["orders"] == 40.0 and cc["cpa"] == 25.0 and cc["all_orders"] == 80.0
    assert sum(r["share"] for r in rows.values()) == pytest.approx(1.0)
    assert rows["lonvera.com/pages/landing-a"]["too_early"] and rows["lonvera.com/pages/landing-a"]["orders"] is None and p["projection"]["blended"] is None
    typed = T.build_test(readout_src(), ROUTES, visitors([D(2026, 12, 3), D(2026, 12, 4)]), D(2026, 12, 6), {"beef-liver": 500.0})["products"][0]
    assert typed["spend_typed"] and typed["projection"]["rows"][0]["spend"] == 250.0 and typed["spend"] == 2000.0
    assert p["page_comparisons"][0]["verdict"] == "Too early"


def test_readout_without_visitor_counts_shows_no_invented_numbers():
    p = T.build_test(readout_src(), ROUTES, None, D(2026, 12, 6), visitors_error="Visitor counts unavailable.")
    assert p["visitors_status"] == "unavailable"
    x = p["products"][0]
    assert x["visitors"] is None and x["cost_per_visitor"] is None and x["assigned_since_start"] is None and x["sample_ratio"] is None
    assert all(v["visitors"] is None and v["cvr"] is None and v["cpa"] is None for v in x["variants"]) and x["variants"][0]["orders"] == 44
    assert x["spend"] == 2000.0 and x["projection"]["blended"] is None


def test_readout_before_the_first_whole_day_and_when_feeds_fail():
    d = T.build_test(Src(first=D(2026, 11, 25), last=D(2026, 12, 2), orders=[order(D(2026, 12, 2))]), ROUTES, visitors([]), D(2026, 12, 3))
    assert d["through"] is None and d["message"].startswith("The first whole day") and d["products"][0]["variants"][0]["orders"] is None
    assert d["products"][0]["assigned_since_start"] == {"champ": 110, "shopify": 90} and d["products"][0]["comparison"]["verdict"] == "Too early"

    def down(path):
        raise ValueError("the redirect service answered 503")

    gone = T.readout(readout_src(), D(2026, 12, 6), fetch=down)
    assert gone["routes_status"] == "unavailable" and gone["products"] == [] and "503" in gone["visitors_error"]
    assert T.routing(fetch=down)["status"] == "unavailable"
    assert T.routing(fetch=lambda p: {"entries": [{"product": "x"}]})["status"] == "unavailable"
    bad = {"entries": [{"product": "x", "entry": "javascript:alert(1)", "destinations": []}]}
    assert T.routing(fetch=lambda p: bad)["status"] == "unavailable"


# ------------------------------------------------------------------------------------------------- page results (Upstack people)

def test_checkout_is_observed_per_day():
    day = lambda n: D(2026, 11, n)
    c = M.Checkouts([{"day": day(1), "path": "/p", "champ": 20, "shopify": 1}, {"day": day(2), "path": "/p", "champ": 10, "shopify": 10}, {"day": day(3), "path": "/p", "champ": 0, "shopify": 9},
                     {"day": day(20), "path": "/p", "champ": 1, "shopify": 1}])
    assert [c.of("/p", day(n)) for n in (1, 2, 3, 5, 20)] == ["CheckoutChamp", "mixed", "Shopify", "Shopify", None]
    assert c.over("/p", day(1), day(1)) == "CheckoutChamp" and c.over("/p", day(1), day(3)) == "mixed" and c.over("/other", day(1), day(3)) is None


def test_funnel_windows_are_presets_and_whole_periods():
    from etl import landing_funnel as F
    got = F.windows(D(2026, 12, 1))
    assert (D(2026, 11, 25), D(2026, 12, 1)) in got and (D(2026, 12, 1), D(2026, 12, 1)) in got and (D(2026, 11, 23), D(2026, 11, 29)) in got and (D(2026, 11, 1), D(2026, 11, 30)) in got
    assert max((b - a).days + 1 for a, b in got) == 90 and len(got) == len(set(got))
    past = F.calendar_windows(D(2026, 8, 4), D(2026, 12, 1))
    assert (D(2026, 8, 10), D(2026, 8, 16)) in past and (D(2026, 9, 1), D(2026, 9, 30)) in past and (D(2026, 8, 1), D(2026, 8, 31)) not in past and (D(2026, 11, 30), D(2026, 12, 6)) not in past


def test_funnel_checkout_step_and_new_customers_by_checkout():
    from etl import landing_funnel as F

    class Client:
        pixel, calls = "px", 0

        def __init__(self):
            self.bodies = []

        def post(self, path, body, what):
            self.bodies.append(body)
            return {"orderFiltersApplied": "orderFilters" in body, "rows": [{"stepCounts": [100, 7]}]}

    client = Client()
    funnels, day = F.Funnels(client, pace=0), D(2026, 11, 30)
    champ = F.measure(funnels, day, day, {"level": "page", "product": "beef-liver", "checkout": "CheckoutChamp", "path": "/bl/sp", "paths": ["/bl/sp"]})
    assert champ[6:] == (100, None, 7, 7)
    assert client.bodies[0]["orderFilters"] == {"and": [F.NEW]} and "/bl/checkout-a" in client.bodies[1]["steps"][1]["where"]["and"][0]["value"]
    shop = F.measure(funnels, day, day, {"level": "page", "product": "beef-liver", "checkout": "Shopify", "path": "/pages/try-beef-liver", "paths": ["/pages/try-beef-liver"]})
    assert shop[6:] == (100, 7, 7, 7) and [b["steps"][1]["eventName"] for b in client.bodies[2:]] == ["purchase", "add_to_cart", "initiate_checkout"]
    assert client.bodies[-1]["steps"][1] == F.SHOP_START
    mixed = F.measure(funnels, day, day, {"level": "page", "product": "beef-liver", "checkout": "", "path": "/pages/x", "paths": ["/pages/x"]})
    assert mixed[7:9] == (None, None)


def test_page_funnel_places_spend_and_keeps_unstored_ranges_blank():
    src = Src(ads=[(A1, "beef-liver", 100.0, 0, 0)], ad_visits=[(A1, "/pages/try-beef-liver", 5)],
                                                                              orders=[order(D(2026, 11, 2)) for _ in range(10)])
    rules, lo, hi = M.PageRules(src.ad_links(), NAMES), D(2026, 11, 1), D(2026, 11, 7)
    assert "set ranges" in M.page_funnel(src, rules, NAMES, lo, hi)["message"]
    assert "90 days" in M.page_funnel(src, rules, NAMES, D(2026, 6, 1), hi)["message"]
    row = lambda level, product, checkout, path, v, n: {"level": level, "product": product, "checkout": checkout, "path": path, "visitors": v, "atc": None, "checkout_started": None, "purchases": n}
    src.funnel_stored = [(lo, hi)]
    src.funnel_rows = [row("product", "beef-liver", "", "", 200, 7), row("page", "beef-liver", "Shopify", "/pages/try-beef-liver", 200, 7), row("total", "", "", "", 200, 7), row("paid", "", "Shopify", "", 200, 4)]
    got = M.page_funnel(src, rules, NAMES, lo, hi)
    page = got["products"][0]["rows"][0]
    assert (page["spend"], page["purchases"], page["cvr"], page["cpa"], page["atc"]) == (700.0, 7, 0.035, 100.0, None)
    assert got["coverage"] == [{"checkout": "Shopify", "upstack": 4, "orders": 10, "share": 0.4}] and (got["from"], got["to"]) == ("2026-11-01", "2026-11-07")
