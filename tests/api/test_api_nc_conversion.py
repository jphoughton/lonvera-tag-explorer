"""GET /api/nc-conversion: Upstack rows only, a missing count is None (never 0), rate and CPA come from the same column."""
from __future__ import annotations

import datetime as dt

from app import nc_conversion as nc

D = dt.date


def test_periods_are_whole_days_weeks_months_and_the_last_may_be_partial():
    until = D(2026, 12, 1)
    assert len(nc.periods("day", until)) == 14 and nc.periods("week", until)[-1] == (D(2026, 11, 30), until)
    assert nc.periods("month", until) == [(D(2026, 9, 1), D(2026, 9, 30)), (D(2026, 10, 1), D(2026, 10, 31)), (D(2026, 11, 1), D(2026, 11, 30)), (D(2026, 12, 1), until)]


def test_a_missing_day_makes_the_sum_none():
    series = {D(2026, 11, 1): 2.0, D(2026, 11, 3): 1.0}
    assert nc.total(series, D(2026, 11, 1), D(2026, 11, 3)) is None and nc.total(series, D(2026, 11, 3), D(2026, 11, 3)) == 1.0


def seed(pg, rows):
    pg.execute("DELETE FROM nc_funnel_values")
    for grain, start, to, product, checkout, source, step, value in rows:
        pg.execute("INSERT INTO nc_funnel_values (grain, period_start, data_to, product, checkout, source, step, value) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                   (grain, start, to, product, checkout, source, step, value))
    pg.commit()


def wipe(pg):
    pg.execute("DELETE FROM nc_funnel_values")
    pg.commit()


def test_september_product_rows_keep_the_address_based_upstack_counts(client, pg):
    seed(pg, [("month", D(2026, 9, 1), D(2026, 9, 30), "beef-liver", "champ", "upstack", "reached", 50),
              ("month", D(2026, 9, 1), D(2026, 9, 30), "beef-liver", "champ", "upstack", "purchase_tied", 10)])
    try:
        d = client.get("/api/nc-conversion?grain=month&product=beef-liver").get_json()
        cells = d["columns"][0]["cells"]
        assert d["columns"][0]["from"] == "2026-09-01" and cells["reached_champ"] == 50 and cells["rate_champ"] == 0.2
        assert not any(r["checkout"] == "shopify" or r["key"] == "cpa" for r in d["rows"])
    finally:
        wipe(pg)


def test_endpoint_reads_upstack_only(client, pg):
    day = D(2026, 11, 30)
    rows = [("day", day, day, "all", c, "upstack", step, v) for c, step, v in (
        ("all", "reached", 200), ("champ", "reached", 100), ("shopify", "reached", 100), ("all", "purchase", 50), ("champ", "purchase", 20), ("shopify", "purchase", 30),
        ("all", "spend_cents", 500000), ("all", "clicks", 900))]
    seed(pg, rows + [("day", day, day, "all", "champ", "champ", "contact", 40), ("day", day, day, "all", "shopify", "shopify", "visitors", 7)])
    try:
        r = client.get("/api/nc-conversion?grain=day")
        assert r.status_code == 200, r.get_data(as_text=True)
        d = r.get_json()
        assert d["rows"][0]["key"] == "rate_all" and "contact" not in {r["key"] for r in d["rows"]}
        cells = d["columns"][-1]["cells"]
        assert cells["rate_champ"] == 0.2 and cells["rate_shopify"] == 0.3 and cells["rate_all"] == 0.25
        assert cells["spend"] == 5000 and cells["cpa"] == 100 and cells["visitors"] is None
        assert d["columns"][0]["cells"]["spend"] is None and d["columns"][0]["cells"]["rate_all"] is None
        champ = client.get("/api/nc-conversion?checkout=champ").get_json()
        assert not any(r["checkout"] == "shopify" for r in champ["rows"])
        assert client.get("/api/nc-conversion?grain=year").status_code == 400
    finally:
        wipe(pg)
