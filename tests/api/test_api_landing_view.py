"""/api/landing-pages/performance, /conversion, /routing and /test against the real schema (migration 292): the SQL runs, login is required, bad input is 400, and a redirect service that
does not answer reads 'unavailable' (it is never called for real here)."""
import datetime as dt

import pytest

from app import landing_test as T
from etl import landing_orders as LO, page_visits as V

D = dt.date


@pytest.fixture()
def seeded(pg):
    def clean():
        pg.execute("DELETE FROM page_visits_daily")
        pg.execute("DELETE FROM landing_new_orders")
        pg.commit()

    clean()
    day = pg.execute("SELECT max(day) FROM analytics.meta_ad_daily").fetchone()[0]
    for i in range(14):
        d = day - dt.timedelta(days=i)
        pg.execute("INSERT INTO page_visits_daily (day, path, visits, atc_visits) VALUES (%s, '/pages/try-beef-liver', 100, 10)", (d,))
        pg.execute("""INSERT INTO landing_new_orders (order_id, processed_at, order_date, checkout, product, total_price, landing_path, redirect_tag)
                      VALUES (%s, %s, %s, 'Shopify', 'BeefLiver', 59.00, '/pages/try-beef-liver', 'a')""", (900000 + i, dt.datetime.combine(d, dt.time(20), dt.timezone.utc), d))
    pg.commit()
    yield day
    clean()


@pytest.fixture()
def redirect(monkeypatch):
    docs = {"/__routes": {"entries": [{"product": "Beef Liver", "kind": "ad_link", "entry": "https://shop.lonvera.com/bl/sp", "via": None, "notes": [],
                                       "destinations": [{"checkout": "CheckoutChamp", "url": "https://shop.lonvera.com/bl/sp", "share": 50, "tag": None},
                                                        {"checkout": "Shopify", "url": "https://lonvera.com/pages/try-beef-liver", "share": 50, "tag": "a"}]}]},
            "/__visitors": {"timezone": "America/Los_Angeles", "rows": [{"date": "2026-12-02", "path": "/bl/sp", "variant": "k", "source": "ccnew", "n": 7}]}}

    def fake(path):
        if path not in docs:
            raise ValueError("the redirect service answered 503")
        return docs[path]

    monkeypatch.setattr(T, "fetch_json", fake)
    return docs


def test_page_table_runs_on_the_real_schema(client, seeded):
    d = client.get(f"/api/landing-pages/performance?from={seeded - dt.timedelta(days=6)}&to={seeded}").get_json()
    row = next(r for r in d["rows"] if r["key"] == "/pages/try-beef-liver")
    assert row["sessions"] == 700 and row["orders"] == 7 and row["aov"] == 59.0 and d["new_customers_only"]
    assert d["coverage"]["orders_total"] == 7 and d["total"]["orders"] == 7


@pytest.mark.parametrize("by", ["site", "checkout", "product", "page", "product_checkout", "product_page"])
def test_conversion_runs_for_every_breakdown(client, seeded, by):
    d = client.get(f"/api/landing-pages/conversion?by={by}&grain=day").get_json()
    assert d["by"] == by and d["periods"] and d["rows"][-1]["key"] == "total" and len(d["sources"]) == 3


def test_routing_and_readout(client, seeded, redirect):
    r = client.get("/api/landing-pages/routing").get_json()
    assert r["status"] == "ok" and [x["share"] for x in r["entries"][0]["destinations"]] == [50.0, 50.0]
    t = client.get("/api/landing-pages/test").get_json()
    assert t["routes_status"] == "ok" and t["visitors_status"] == "ok" and t["products"][0]["slug"] == "beef-liver"
    assert t["products"][0]["assigned_since_start"] == {"champ": 7, "shopify": 0}
    assert client.get("/api/landing-pages/test?product=beef-liver&spend=500").status_code == 200
    del redirect["/__visitors"]
    gone = client.get("/api/landing-pages/test").get_json()
    assert gone["visitors_status"] == "unavailable" and gone["products"][0]["visitors"] is None


@pytest.mark.parametrize("q", ["spend=abc", "spend=-1", "spend=nan", "spend=99999999999"])
def test_bad_spend_is_400(client, redirect, q):
    assert client.get("/api/landing-pages/test?product=beef-liver&" + q).status_code == 400


@pytest.mark.parametrize("path", ["performance", "conversion", "routing", "test"])
def test_login_required(anon, path):
    assert anon.get("/api/landing-pages/" + path).status_code == 401


# ------------------------------------------------------------------------------------------------- the two nightly writes (fake sources, real tables)

class Upstack:
    pixel = "p"

    def __init__(self, rows):
        self.rows = rows

    def post(self, path, body, label):
        a, b = body["dateRange"]["start"], body["dateRange"]["end"]
        assert body["filters"]["and"][0]["value"] == ["page_view", "add_to_cart"] and body["dimensions"] == ["path", "event_name"]
        return {"results": [{"data": {"primary": [r for r in self.rows if a <= r["dt"][:10] <= b]}}]}


def test_visits_pull_replaces_only_days_it_got_and_can_run_twice(seeded, pg):
    pg.execute("DELETE FROM page_visits_daily")
    pg.execute("INSERT INTO page_visits_daily (day, path, visits) VALUES ('2026-10-02', '/pages/old', 5), ('2026-10-01', '/pages/old', 7)")
    pg.commit()
    row = lambda event, n: {"dt": "2026-10-01T00:00:00", "path": "/pages/a", "event_name": event, "tracked.sessions": n}
    client = Upstack([row("page_view", 40), row("add_to_cart", 4)])
    for _ in range(2):
        stats = V.run(pg, client, D(2026, 10, 1), D(2026, 10, 2))
        pg.commit()
    assert stats["days_without_data"] == ["2026-10-02"]
    got = pg.execute("SELECT day, path, visits, atc_visits FROM page_visits_daily ORDER BY day, path").fetchall()
    assert [tuple(r) for r in got] == [(D(2026, 10, 1), "/pages/a", 40, 4), (D(2026, 10, 2), "/pages/old", 5, 0)]


class Warehouse:
    def __init__(self, orders):
        self.orders = orders

    def query(self, sql, params):
        if "firsts" in sql:
            return [(r[0],) for r in self.orders]
        return [r for r in self.orders if params["a"] <= r[2] < params["b"]]


def test_orders_pull_writes_and_can_run_twice(seeded, pg):
    raw = (1, "7000000000001", dt.datetime(2026, 10, 3, 4, 30), "59.00", "web", "", None, "false", "/pages/try-beef-liver?lvr=a", None,
           [{"sku": "LV-BLC180", "p": "59.00", "q": "1", "d": "0"}], dt.datetime(2026, 10, 3, 5))
    pg.execute("DELETE FROM landing_new_orders")
    pg.commit()
    for _ in range(2):
        stats = LO.run(pg, Warehouse([raw]), D(2026, 10, 4), days=7)
        pg.commit()
    assert stats["orders"] == 1 and stats["with_page"] == 1 and stats["with_redirect_tag"] == 1
    got = pg.execute("SELECT order_date, checkout, product, total_price, landing_path, redirect_tag FROM landing_new_orders").fetchall()
    assert [tuple(r) for r in got] == [(D(2026, 10, 2), "Shopify", "BeefLiver", 59, "/pages/try-beef-liver", "a")]
