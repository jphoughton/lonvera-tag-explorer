"""The /landing-pages funnel: how a day is pulled (etl/lp_funnel.py) and how days are shown and summed (app/lp_funnel_view.py)."""
import datetime as dt
from pathlib import Path

from app import lp_funnel_view as V
from etl import landing_funnel as lf, lp_funnel as E

D = dt.date
ROOT = Path(__file__).resolve().parents[1]


def test_spend_is_named_by_ad_set_then_campaign_and_the_rest_is_shared_out():
    assert E.named_product("Oct/Nov Winners", "BeefLiver_WW_Scaling") == "beef-liver"
    assert E.named_product("Liver Champions - 7DC", "") == "beef-liver"
    assert E.named_product("VitaBelle | Internal", "All_WW_Testing") == "vita-belle"
    assert E.named_product("Vital Bull | Madre", "All_WW_Testing") == "vita-bull"
    assert E.named_product("All_WW_Internal_R1-R4-Statics", "All_WW_Testing_CostCaps") is None
    row = lambda adset, spend: {"adsetName": adset, "campaignName": "All_WW_Testing", "meta.spend": spend}
    got = E.allocate(1000.0, [row("BeefLiver_x", 300), row("Boneflex_x", 100), row("VitaBelle_x", 100), row("All_x", 400)])
    assert got == {"all": 1000.0, "beef-liver": 600.0, "vita-bull": 0.0, "boneflex": 200.0, "vita-belle": 200.0}


def test_counts_link_sessions_add_both_checkouts_and_buy_as_new_customers():
    class Client:
        pixel, calls = "px", 0

        def __init__(self):
            self.bodies = []

        def post(self, path, body, what):
            self.bodies.append(body)
            return {"orderFiltersApplied": "orderFilters" in body, "rows": [{"stepCounts": [100, 7]}]}

    client, day = Client(), D(2026, 12, 1)
    got = E.counts(lf.Funnels(client, pace=0), day, "beef-liver", ["/pages/try-beef-liver"])
    assert got == (100, 7, 14, 7)
    assert [b["link"] for b in client.bodies] == ["session", "session", "session", "visitor"]
    assert client.bodies[1]["steps"][1] == lf.SHOP_START and "/bl/checkout" in client.bodies[2]["steps"][1]["where"]["and"][0]["value"]
    assert client.bodies[3]["orderFilters"] == {"and": [lf.NEW]}


def row(day, product="all", spend=100.0, sessions=50, atc=10, checkouts=8, purchases=2, aov=80.0):
    return {"day": day, "product": product, "spend": spend, "sessions": sessions, "atc": atc, "checkouts": checkouts, "purchases": purchases, "aov": aov, "loaded_at": None}


def test_totals_take_ratios_from_sums_and_today_is_left_out():
    lo, hi, today = D(2026, 11, 29), D(2026, 12, 2), D(2026, 12, 3)
    rows = [row(D(2026, 12, 1), spend=100, purchases=1, aov=50), row(D(2026, 12, 2), spend=500, purchases=4, aov=100), row(today, spend=999)]
    got = V.payload(rows, lo, hi, today)
    assert [c["key"] for c in got["columns"]] == ["2026-12-01", "2026-12-02", "2026-12-03", "total"] and got["columns"][2]["partial"]
    every = got["tables"][0]["values"]
    assert every["spend"][-1] == 600 and every["cpa"] == [100.0, 125.0, 499.5, 120.0] and every["roas"][-1] == 0.75
    assert [m["label"] for m in got["metrics"]] == ["Spend", "Sessions", "Cost per session", "Add to carts", "Add to cart rate", "Cost per add to cart", "Checkout starts",
                                                    "Session to checkout", "Add to cart to checkout", "Purchases", "Checkout to purchase", "Session to purchase", "Average order value", "CPA", "ROAS"]
    assert got["tables"][1]["values"]["spend"] == [None, None, None, None] and (got["days_held"], got["days_in_range"]) == (2, 4)
    assert V.payload([], lo, hi, today)["columns"] == []


def test_nightly_and_hourly_scripts_run_the_pull():
    assert "python -m etl.lp_funnel || echo" in (ROOT / "scripts" / "deploy" / "run_etl.sh").read_text()
    assert "python -m etl.lp_funnel --today || echo" in (ROOT / "scripts" / "deploy" / "run_live.sh").read_text()


def test_checkout_split_places_spend_by_sessions_and_the_same_day_table_adds_up():
    from app import landing_view as lv
    day = D(2026, 12, 2)
    seen = lv.Checkouts([{"day": day, "path": "/a", "champ": 0, "shopify": 9}, {"day": day, "path": "/b", "champ": 9, "shopify": 0}, {"day": day, "path": "/c", "champ": 4, "shopify": 4}])
    assert E.by_side(["/a", "/b", "/c"], seen, day) == {"shopify": ["/a"], "champ": ["/b"]}
    assert E.by_side(["/c"], seen, day, lambda p: "shopify") == {}                     # seen on both: left out
    assert E.by_side(["/d"], seen, day, lambda p: E.session_side((1, 7))) == {"shopify": ["/d"]}
    assert [E.session_side(x) for x in ((6, 1), (1, 2), (0, 2))] == ["champ", "none", "none"]
    assert [c["checkout"] for c in V.payload([row(day)], day, day, day, [{**row(day), "checkout": "shopify"}])["tables"][0]["checkouts"]] == ["shopify", "champ"]
    assert E.share(100.0, {"shopify": 3, "champ": 1}) == {"shopify": 75.0, "champ": 25.0} and E.share(10.0, {}) == {"none": 10.0}
    store = {"day": day, "sessions_all": 4065, "sessions_landing": 3709, "new_customers": 60, "nc_revenue": 5050, "spend": 7893}
    got = V.payload([row(day)], day, day, day, [{**row(day, spend=40), "checkout": "champ"}, {**row(day), "checkout": "none"}], [store])
    s = got["store"]["values"]
    assert (s["sessions_other"][-1], s["cpa"][-1], s["roas"][-1], s["aov"][-1]) == (356, 131.55, 0.64, 84.17)
    assert [m["label"] for m in got["store"]["metrics"]][:4] == ["Spend", "Sessions, landing pages", "Sessions, other", "Sessions, all"]
    assert (s["cost_per_landing_session"][-1], s["cost_per_session"][-1]) == (2.13, 1.94)
    assert [c["name"] for c in got["tables"][0]["checkouts"]] == ["Shopify", "Checkout Champ", "No checkout identified"] and got["tables"][0]["checkouts"][1]["values"]["spend"][-1] == 40


def test_weeks_and_months_sum_their_days_and_say_when_short():
    days = [D(2026, 11, 30) + __import__("datetime").timedelta(days=i) for i in range(3)]
    got = V.payload([row(d) for d in days], days[0], days[-1], days[-1], group="month")
    assert [c.get("label") for c in got["columns"]] == ["Nov 2026 (1d)", "Dec 2026 (2d)", None]
    spend = got["tables"][0]["values"]["spend"]
    assert spend[1] == 2 * spend[0] and spend[2] == 3 * spend[0]


def test_pull_button_does_not_start_twice_or_without_upstack(monkeypatch):
    from app import lp_refresh as R
    started = []
    monkeypatch.setattr(R.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: started.append(kw["name"])})())
    config = {"UPSTACK_API_KEY": "k", "UPSTACK_PIXEL_ID": "p", "DATABASE_URL": "x"}
    for state, n in (({"running": True, "finished_at": None, "error": None}, 0), ({"running": False, "finished_at": None, "error": None}, 1)):
        monkeypatch.setattr(R, "status", lambda conn, s=state: s)
        R.start(None, config)
        assert len(started) == n
    assert "not configured" in R.start(None, {})["error"] and len(started) == 1


def test_a_product_counts_only_pages_its_address_names():
    from app import landing_view as lv
    rules = lv.PageRules([{"ad_id": "1", "url": "https://lonvera.com/", "product": "vita-bull"}], {"vita-bull": "Vital Bull"})
    got = E.landing_paths({"/": 100, "/vb/sp": 50, "/pages/vital-bull-lp": 5}, rules, {"vita-bull": "Vital Bull"})
    assert got["vita-bull"] == ["/pages/vital-bull-lp", "/vb/sp"] and "/" in got["all"]
    routes = [{"destinations": [{"url": "https://shop.lonvera.com/vb/sp", "checkout": "CheckoutChamp"}]}]
    assert E.configured(routes) == {"/vb/sp": "champ"}


def test_a_page_the_redirect_sends_to_keeps_its_checkout_even_when_visitors_reach_both():
    from app import landing_view as lv
    day = D(2026, 12, 3)
    seen = lv.Checkouts([{"day": day, "path": "/pages/liver-a", "champ": 5, "shopify": 11}])
    got = E.own_sides(None, day, {"beef-liver": ["/pages/liver-a"]}, seen, {"/pages/liver-a": "shopify"})
    assert got["beef-liver"] == {"shopify": ["/pages/liver-a"]}
    assert E.own_sides(None, D(2026, 11, 3), {"beef-liver": ["/pages/liver-a"]}, lv.Checkouts([{"day": D(2026, 11, 3), "path": "/pages/liver-a", "champ": 5, "shopify": 11}]), {"/pages/liver-a": "shopify"})["beef-liver"] == {}


def test_today_counts_in_the_total_only_when_asked():
    import datetime as dt
    from app import lp_funnel_view as V
    d, today = dt.date(2026, 12, 5), dt.date(2026, 12, 6)
    row = lambda day, n: {"day": day, "product": "all", "spend": 10, "sessions": 100, "atc": 5, "checkouts": 4, "purchases": n, "aov": 50, "loaded_at": None}
    rows = [row(d, 3), row(today, 2)]
    store = [{"day": d, "sessions_all": 120, "sessions_landing": 100, "new_customers": 3, "nc_revenue": 150.0, "spend": 10},
             {"day": today, "sessions_all": 120, "sessions_landing": 100, "new_customers": 2, "nc_revenue": 100.0, "spend": 10}]
    out = V.payload(rows, d, d, today, [], store)
    assert out["total_includes_today"] is False and out["store"]["values"]["new_customers"][-1] == 3
    out = V.payload(rows, d, d, today, [], store, today_in_total=True)
    assert out["total_includes_today"] is True and out["store"]["values"]["new_customers"][-1] == 5 and out["tables"][0]["values"]["purchases"][-1] == 5


def test_product_revenue_comes_from_orders_and_estimates_days_with_missing_orders():
    import datetime as dt
    from app import lp_funnel_view as V
    d1, d2 = dt.date(2026, 12, 4), dt.date(2026, 12, 5)
    row = lambda day, product, purchases: {"day": day, "checkout": "shopify", "product": product, "sessions": 100, "starts": 5, "purchases": purchases, "nc_revenue": 1000.0 if product == "all" else None, "spend": 50.0}
    checkout = [row(d1, "all", 10), row(d1, "beef-liver", 6), row(d2, "all", 10), row(d2, "beef-liver", 6)]
    orders = [{"order_date": d1, "checkout": "Shopify", "product": "BeefLiver", "n": 6, "rev": 420, "sq": 29600}, {"order_date": d1, "checkout": "Shopify", "product": "VitaBull", "n": 4, "rev": 300, "sq": 23000},
              {"order_date": d2, "checkout": "Shopify", "product": "BeefLiver", "n": 2, "rev": 140, "sq": 9800}]          # Dec 5: only 2 of 10 orders loaded

    class Res:
        def __init__(self, rows): self.rows = rows
        def fetchall(self): return self.rows

    class Conn:
        calls = 0
        def execute(self, sql, args=()):
            Conn.calls += 1
            return Res([dict(r) for r in checkout] if Conn.calls == 1 else orders)
    got = {(r["day"], r["product"]): r for r in V.checkout_rows(Conn(), d1, d2)}
    assert got[(d1, "beef-liver")]["rev"] == 420 and got[(d1, "beef-liver")]["rev_orders"] == 6
    assert got[(d1, "beef-liver")]["purchases"] == 6 and got[(d2, "beef-liver")]["purchases"] is None   # new customers = the checkout's orders of the product; an incomplete day is blank
    assert got[(d2, "beef-liver")]["rev"] is None and got[(d2, "beef-liver")]["rev_orders"] == 0
    col = V.checkout_column([got[(d1, "beef-liver")], got[(d2, "beef-liver")]])
    assert col["nc_revenue"] == 420 and col["aov"] == 70 and col["rpv"] == 4.2 and col["roas"] == 8.4   # the incomplete day is out of all of them
    assert col["aov_sd"] is not None and col["aov_sd"] > 0


def test_checkout_column_add_to_cart_rates_skip_days_without_atc():
    from app import lp_funnel_view as V
    base = {"sessions": 100, "starts": 5, "purchases": 2, "spend": 50.0}
    col = V.checkout_column([{**base, "atc": 20}, {**base, "atc": None}])
    assert col["atc"] == 20 and col["atc_rate"] == 0.2 and col["atc_to_start"] == 0.25    # the day without atc is left out of both rates
    col = V.checkout_column([{**base, "atc": None}])
    assert col["atc"] is None and col["atc_rate"] is None and col["atc_to_start"] is None
