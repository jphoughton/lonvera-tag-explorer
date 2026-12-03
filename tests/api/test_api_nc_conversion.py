"""GET /api/nc-conversion: sources stay on their own rows, a missing count is None (never 0), and the coverage table flags a falling share."""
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


def test_coverage_flags_a_drop():
    def col(i, source, actual):
        cells = {k: {"v": None, "to": f"d{i}", "pct": None} for k, *_ in nc.ROWS}
        cells["purchase_upstack"]["v"], cells["purchase"]["v"] = source, actual
        return {"from": f"d{i}", "to": f"d{i}", "cells": cells, "anchor_to": lambda *a: None}

    got = nc.coverage([col(0, 90, 100), col(1, 92, 100), col(2, 91, 100), col(3, 60, 100), col(4, None, 100)])[0]["cells"]
    assert [c["flag"] for c in got] == [False, False, False, True, False]
    assert got[3]["gap"] == -40 and got[4]["share"] is None


def test_september_product_rows_keep_the_address_based_upstack_counts(client, pg):
    pg.execute("DELETE FROM nc_funnel_values")
    pg.execute("INSERT INTO nc_funnel_values (grain, period_start, data_to, product, checkout, source, step, value) VALUES "
               "('month', '2026-09-01', '2026-09-30', 'beef-liver', 'champ', 'upstack', 'reached', 50)")
    pg.commit()
    try:
        d = client.get("/api/nc-conversion?grain=month&product=beef-liver").get_json()
        assert d["columns"][0]["from"] == "2026-09-01" and d["columns"][0]["cells"]["reached_champ"]["v"] == 50
    finally:
        pg.execute("DELETE FROM nc_funnel_values")
        pg.commit()


def test_endpoint(client, pg):
    day = D(2026, 11, 30)
    pg.execute("DELETE FROM nc_funnel_values")
    pg.execute("INSERT INTO nc_funnel_values (grain, period_start, data_to, product, checkout, source, step, value) VALUES "
               "('week', %s, %s, 'all', 'champ', 'upstack', 'reached', 50), ('week', %s, %s, 'all', 'champ', 'champ', 'contact', 40)", (day, day, day, day))
    pg.commit()
    try:
        r = client.get("/api/nc-conversion?grain=week")
        assert r.status_code == 200, r.get_data(as_text=True)
        d = r.get_json()
        assert {r["key"] for r in d["rows"]} >= {"spend", "contact", "purchase", "cpa"}
        assert all(set(c["cells"]) >= {"visitors"} and c["cells"]["visitors"]["v"] is None for c in d["columns"])
        champ = client.get("/api/nc-conversion?checkout=champ").get_json()
        assert not any(r["checkout"] == "shopify" for r in champ["rows"])
        assert client.get("/api/nc-conversion?grain=year").status_code == 400
    finally:
        pg.execute("DELETE FROM nc_funnel_values")
        pg.commit()
