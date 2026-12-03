"""Landing pages: page keys, the two nightly pulls (visits, new customers' orders), and the pure payload builders: the page table (app/landing_view.py), the conversion rate section
(app/landing_conversion.py) and the checkout test readout (app/landing_test.py). All rows are made up."""
import datetime as dt
from pathlib import Path

import pytest

from app import landing_conversion as C, landing_test as T, landing_view as M, queries as q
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
    """Per day over [first, last]: the visits, orders and ad rows given."""

    def __init__(self, first=D(2026, 11, 1), last=D(2026, 11, 7), visits=None, orders=(), ads=(), links=None, orders_first=None, orders_last=None):
        self.first, self.last, self.orders_first, self.orders_last = first, last, orders_first or first, orders_last or last
        self.v = visits or {}
        self.o = list(orders)
        self.a = list(ads)
        self.links = links if links is not None else [{"ad_id": A1, "url": TRY, "product": "beef-liver"}, {"ad_id": A2, "url": SP, "product": "beef-liver"},
                                                      {"ad_id": A3, "url": AGE, "product": "boneflex"}, {"ad_id": A4, "url": TRY, "product": "beef-liver"},
                                                      {"ad_id": A4, "url": SP, "product": "beef-liver"}]

    def _days(self, lo, hi):
        return [self.first + dt.timedelta(days=i) for i in range((self.last - self.first).days + 1) if lo <= self.first + dt.timedelta(days=i) <= hi]

    def product_names(self):
        return NAMES

    def ad_links(self):
        return self.links

    def ad_daily(self, lo, hi):
        return [{"day": d, "ad_id": a, "product": p, "spend": s, "up_spend": s, "nc_revenue": rev, "new_customers": n} for d in self._days(lo, hi) for a, p, s, rev, n in self.a]

    def ad_spend(self, lo, hi):
        n = len(self._days(lo, hi))
        return [{"ad_id": a, "product": p, "spend": s * n, "up_spend": s * n, "nc_revenue": rev * n, "new_customers": c * n} for a, p, s, rev, c in self.a]

    def ads(self, ids, names):
        return [{"ad_id": i, "ad_name": "Hook", "adset_id": "900", "adset_name": "Set A"} for i in ids]

    def orders(self, lo, hi):
        return [o for o in self.o if lo <= o["order_date"] <= hi]

    def visits(self, lo, hi):
        return [{"day": d, "path": p, "visits": n, "atc_visits": n // 10} for d in self._days(lo, hi) for p, n in self.v.items()]

    def spans(self):
        return {"visits": (self.first, self.last), "orders": (self.orders_first, self.orders_last), "spend": (self.first, self.last)}

    def unmatched_nc_revenue(self, lo, hi):
        return 12.5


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
                   row("/pages/only-cart", "add_to_cart", 3), row("/b", "page_view", 0), row("/pages/a", "purchase", 5)])
    assert got == {(D(2026, 12, 1), "/pages/a"): [32, 4]}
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


# ------------------------------------------------------------------------------------------------- page table

def test_ad_tags_place_a_checkout_champ_order_only_when_unambiguous():
    src = Src()
    rules = M.PageRules(src.ad_links(), NAMES)

    class Ads:
        def ads(self, ids, names):
            ad = lambda i, s="900", n="Set A": {"ad_id": i, "ad_name": "Hook", "adset_id": s, "adset_name": n}
            return [ad(A1), ad(A2, "901", "Set B"), ad(A4, "902", "Set C")]

    day = D(2026, 11, 1)
    orders = [order(day, "CheckoutChamp", content=c, term=t) for c, t in ((A2, "900"), ("900", A1), ("Hook", "901"), ("Hook", None), (A4, None), (None, None))]
    tags = M.AdTags(Ads(), rules, orders)
    assert [tags.page(o) for o in orders] == ["/bl/sp", "/pages/try-beef-liver", "/bl/sp", None, None, None]


def page_src(**kw):
    ads = [(A1, "beef-liver", 100.0, 50.0, 1.0), (A2, "beef-liver", 50.0, 60.0, 1.0), (A5, "vita-bull", 10.0, 0.0, 0.0), (A4, "beef-liver", 5.0, 1.0, 0.0)]
    day = D(2026, 11, 2)
    orders = [order(day, total=100.0, path="/pages/try-beef-liver", tag="a"), order(day, total=50.0, path="/pages/try-beef-liver"), order(day, total=20.0, path="/pages/contact", product="VitaBull"),
              order(day, total=30.0), order(day, "CheckoutChamp", total=90.0, content=A2), order(day, "CheckoutChamp", total=70.0)]
    return Src(visits={"/pages/try-beef-liver": 80, "/bl/sp": 20, "/pages/lovin-vita-bull": 10, "/pages/contact": 99}, orders=orders, ads=ads, **kw)


META = q.DataMeta(daily_start=D(2026, 5, 6), data_through=D(2026, 11, 7), impressions_from=D(2026, 5, 6))
WINDOW = q.parse_window({"from": "2026-11-01", "to": "2026-11-07"}, META)


def by_key(rows):
    return {r["key"]: r for r in rows}


def test_page_table_places_spend_orders_and_visits_and_keeps_the_rest_apart():
    d = M.build(page_src(), WINDOW, META)
    r = by_key(d["rows"])
    try_page = r["/pages/try-beef-liver"]
    assert try_page["sessions"] == 560 and try_page["orders"] == 2 and try_page["aov"] == 75.0 and try_page["spend"] == 700.0 and try_page["nc_roas"] == 0.5 and try_page["cpa"] == 100.0
    assert "1 of 2 orders arrived through" in try_page["note"]
    assert r["/bl/sp"]["orders"] == 1 and r["/bl/sp"]["aov"] == 90.0 and r["/bl/sp"]["spend"] == 350.0
    assert r["/pages/lovin-vita-bull"]["orders"] == 0 and r["/pages/lovin-vita-bull"]["aov"] is None and r["/pages/lovin-vita-bull"]["spend"] is None
    assert r[M.NO_DESTINATION]["spend"] == 70.0 and r[M.NO_DESTINATION]["orders"] is None and r[M.MANY_DESTINATIONS]["spend"] == 35.0
    assert r[M.OTHER_PAGE]["orders"] == 1 and r[M.NO_PAGE]["orders"] == 2 and "/pages/contact" not in r
    assert d["total"]["spend"] == 1155.0 and d["total"]["orders"] == 6 and d["coverage"]["spend_on_page"] == 1050.0
    assert d["coverage"]["orders_on_page"] == 3 and d["coverage"]["orders_total"] == 6


def test_page_table_blank_before_orders_are_loaded_and_product_filter():
    d = M.build(page_src(orders_first=D(2026, 12, 1)), WINDOW, META)
    assert by_key(d["rows"])["/pages/try-beef-liver"]["orders"] is None and d["coverage"]["orders_loaded"] is False
    only = M.build(page_src(), WINDOW, META, "vita-bull")
    assert set(by_key(only["rows"])) == {"/pages/lovin-vita-bull", M.NO_DESTINATION, M.OTHER_PAGE}


# ------------------------------------------------------------------------------------------------- conversion rate

def conv_src():
    """Two whole weeks (Mon Nov 2 - Sun Nov 15). Each day: 100 visits to the try page, 50 to the Checkout Champ page; one online order on the try page, one Checkout Champ order from the
    shop page's ad, one online order with no page."""
    first, last = D(2026, 11, 2), D(2026, 11, 15)
    days = [first + dt.timedelta(days=i) for i in range(14)]
    orders = [o for d in days for o in (order(d, total=60.0, path="/pages/try-beef-liver"), order(d, "CheckoutChamp", total=90.0, content=A2), order(d, total=10.0))]
    return Src(first=first, last=D(2026, 11, 16), visits={"/pages/try-beef-liver": 100, "/bl/sp": 50}, orders=[*orders, order(D(2026, 11, 16), total=1.0)],
               ads=[(A1, "beef-liver", 100.0, 50.0, 1.0), (A2, "beef-liver", 50.0, 60.0, 1.0), (A5, "vita-bull", 10.0, 0.0, 0.0)])


def test_buckets_are_whole_periods():
    assert C.complete_buckets(D(2026, 11, 3), D(2026, 11, 17), "week") == [(D(2026, 11, 2), D(2026, 11, 8)), (D(2026, 11, 9), D(2026, 11, 15))]
    assert C.complete_buckets(D(2026, 10, 15), D(2026, 11, 30), "month") == [(D(2026, 10, 1), D(2026, 10, 31)), (D(2026, 11, 1), D(2026, 11, 30))]


def test_conversion_by_product_counts_both_checkouts_and_keeps_the_unplaced_apart():
    d = C.build(conv_src(), "product", "week")
    assert d["periods"]["current"] == {"from": "2026-11-09", "to": "2026-11-15"} and d["periods"]["previous"] == {"from": "2026-11-02", "to": "2026-11-08"}
    r = by_key(d["rows"])
    bl = r["beef-liver"]["current"]
    assert bl["visits"] == 1050 and bl["orders"] == 14 and bl["cvr"] == round(14 / 1050, 4) and bl["aov"] == 75.0 and bl["spend"] == 1050.0 and bl["cpa"] == 75.0
    assert r[C.U_OTHER]["current"]["orders"] == 7 and r[C.U_OTHER]["current"]["visits"] is None and r[C.U_OTHER]["current"]["cvr"] is None
    assert r[C.TOTAL]["current"]["orders"] == 21 and r[C.TOTAL]["current"]["spend"] == 1120.0 and r[C.TOTAL]["current"]["cvr"] is None


def test_conversion_by_checkout_shows_orders_but_never_a_rate():
    d = C.build(conv_src(), "checkout", "week")
    r = by_key(d["rows"])
    for key in ("Shopify", "CheckoutChamp"):
        assert r[key]["current"]["orders"] > 0 and r[key]["current"]["visits"] is None and r[key]["current"]["cvr"] is None and r[key]["current"]["spend"] is None and r[key]["why"]
    assert r[C.U_SPEND]["current"]["spend"] == 1120.0 and r[C.ALL]["current"]["visits"] == 1050 and r[C.ALL]["current"]["spend"] is None and r[C.TOTAL]["current"]["spend"] == 1120.0


def test_conversion_by_page_and_site_leaves_checkout_champ_pages_blank():
    r = by_key(C.build(conv_src(), "page", "week")["rows"])
    assert r["/pages/try-beef-liver"]["current"]["cvr"] == 0.01 and r["/bl/sp"]["current"]["orders"] is None and r["/bl/sp"]["current"]["visits"] == 350 and r["/bl/sp"]["why"] == C.WHY_CHAMP_PAGE
    assert r[C.U_CHAMP]["current"]["orders"] == 7 and r[C.U_SPEND]["current"]["spend"] == 70.0
    assert r[C.ALL]["current"]["spend"] + r[C.U_SPEND]["current"]["spend"] == r[C.TOTAL]["current"]["spend"]             # spend adds up
    s = by_key(C.build(conv_src(), "site", "week")["rows"])
    assert s["lonvera.com"]["current"]["cvr"] == 0.01 and s["shop.lonvera.com"]["current"]["cvr"] is None and s["shop.lonvera.com"]["current"]["spend"] == 350.0


def test_a_lonvera_page_that_also_sold_through_checkout_champ_has_no_rate():
    src = conv_src()
    src.o.append(order(D(2026, 11, 10), "CheckoutChamp", content=A1))
    r = by_key(C.build(src, "page", "week")["rows"])
    assert r["/pages/try-beef-liver"]["current"]["cvr"] is None and r["/pages/try-beef-liver"]["current"]["orders"] == 7 and r["/pages/try-beef-liver"]["why"] == C.WHY_MIXED
    assert r["/pages/try-beef-liver"]["previous"]["cvr"] == 0.01


def test_trend_is_blank_before_a_source_starts_and_never_zero():
    src = conv_src()
    src.orders_first = D(2026, 11, 9)
    t = C.build(src, "product", "week", row="beef-liver")["trend"]
    assert t["key"] == "beef-liver" and [p["orders"] for p in t["points"]] == [None, 14] and t["points"][0]["visits"] == 1050 and t["points"][0]["cvr"] is None
    assert C.build(Src(visits={}, orders=()), "product", "month")["periods"] is None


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


def test_readout_variants_projection_matching_and_contamination():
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
    assert p["contamination"] == {"champ_orders": 44, "from_test_link": 40, "from_other_pages": 2, "unknown": 2}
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
