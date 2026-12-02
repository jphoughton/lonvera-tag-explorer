"""etl/backfill_meta_purchases.py: fills only meta_purchases of existing funnel rows, never inserts, dry run by default. Rows live in 2019; Graph is faked."""
import datetime as dt

import psycopg
import pytest

from etl import backfill_meta_purchases as B
from etl import db

from .conftest import DB_URL

D = dt.date
A = D(2019, 3, 1)
ACCTS = ("Lonvera Main", "Lonvera BackUp")


def test_plan_zero_fills_a_stored_row_with_no_delivery_and_ignores_unstored_days():
    days = {(A, "Lonvera Main"): [1, 1, 1, 1, 1, 12.0], (D(2019, 3, 9), "Lonvera Main"): [1, 1, 1, 1, 1, 99.0]}
    prod = {(A, "Lonvera Main", "boneflex"): [1, 1, 1, 1, 1, 5.0]}
    p = B.plan({(A, "Lonvera Main"), (A, "Lonvera BackUp")}, {(A, "Lonvera Main", "boneflex"), (A, "Lonvera Main", "mixed")}, days, prod)
    assert p["account"] == {(A, "Lonvera Main"): 12.0, (A, "Lonvera BackUp"): 0.0}
    assert p["product"] == {(A, "Lonvera Main", "boneflex"): 5.0, (A, "Lonvera Main", "mixed"): 0.0}


@pytest.fixture()
def conn(fx):
    with psycopg.connect(DB_URL) as c:
        def clean():
            c.execute("DELETE FROM funnel_daily WHERE day BETWEEN '2019-03-01' AND '2019-03-05'")
            c.execute("DELETE FROM funnel_product_daily WHERE day BETWEEN '2019-03-01' AND '2019-03-05'")
            c.commit()
        clean()
        for a in ACCTS:
            c.execute("INSERT INTO funnel_daily (day, account, spend, impressions, link_clicks, landing_page_views, add_to_carts, nc_purchases, nc_revenue) VALUES (%s, %s, 10, 1000, 50, 40, 5, 2, 100)", (A, a))
            c.execute("INSERT INTO funnel_product_daily (day, account, product, spend, impressions, link_clicks, landing_page_views, add_to_carts, nc_purchases, nc_revenue) VALUES (%s, %s, 'boneflex', 10, 1000, 50, 40, 5, 2, 100)", (A, a))
        c.commit()
        yield c
        c.rollback()
        clean()


def snap(c):
    return (c.execute("SELECT day, account, spend, impressions, link_clicks, landing_page_views, add_to_carts, nc_purchases, nc_revenue, loaded_at FROM funnel_daily WHERE day BETWEEN '2019-03-01' AND '2019-03-05' ORDER BY 1, 2").fetchall(),
            c.execute("SELECT day, account, product, spend, link_clicks, nc_purchases, loaded_at FROM funnel_product_daily WHERE day BETWEEN '2019-03-01' AND '2019-03-05' ORDER BY 1, 2, 3").fetchall())


def test_dry_run_writes_nothing_apply_fills_only_meta_purchases_and_inserts_nothing(conn, monkeypatch):
    days = {(A, "Lonvera Main"): [10, 1000, 50, 40, 5, 12.0], (D(2019, 3, 2), "Lonvera Main"): [10, 1000, 50, 40, 5, 7.0]}
    prod = {(A, "Lonvera Main", "boneflex"): [10, 1000, 50, 40, 5, 5.0]}
    monkeypatch.setattr(B, "pull_meta", lambda token, a, b: (days, {}, prod))
    before = snap(conn)
    out = B.run(conn, "t", A, D(2019, 3, 5), apply=False)
    assert snap(conn) == before and out["funnel_daily_rows_to_fill"] == 2 and out["funnel_product_daily_rows_to_fill"] == 2 and out["rows_changed"] is None
    out = B.run(conn, "t", A, D(2019, 3, 5), apply=True)
    conn.commit()
    assert out["rows_changed"] == {"account": 2, "product": 2} and snap(conn) == before                      # every other column, loaded_at too, untouched; no row added (3/2 had none)
    got = dict(((r[0], r[1]), r[2]) for r in conn.execute("SELECT day, account, meta_purchases FROM funnel_daily WHERE day BETWEEN '2019-03-01' AND '2019-03-05'").fetchall())
    assert got == {(A, "Lonvera Main"): 12, (A, "Lonvera BackUp"): 0}
    assert conn.execute("SELECT meta_purchases FROM funnel_product_daily WHERE account = 'Lonvera Main'").fetchone()[0] == 5


def test_an_empty_pull_fails_and_writes_nothing(conn, monkeypatch):
    monkeypatch.setattr(B, "pull_meta", lambda token, a, b: ({}, {}, {}))
    with pytest.raises(db.JobFailed):
        B.run(conn, "t", A, D(2019, 3, 5), apply=True)
