"""The Google and Meta + Google funnel basis against a real database (app/funnel.py paid_frame / paid_payload): which days count, which source feeds which step, and that
Meta + Google ties to the Total NC ROAS definition (actual new-customer revenue / Meta + Google spend). Rows live in 2019 so no fixture data meets them."""
import datetime as dt

import psycopg
import pytest
from psycopg.rows import dict_row

from app import funnel as F

from .conftest import DB_URL

D = dt.date
A, B = D(2019, 3, 1), D(2019, 3, 3)


@pytest.fixture()
def conn(fx):
    with psycopg.connect(DB_URL, row_factory=dict_row) as c:
        def clean():
            for t in ("funnel_pixel_daily", "funnel_daily", "upstack_orders_daily"):
                c.execute(f"DELETE FROM {t} WHERE day BETWEEN %s AND %s", (A, B))
            c.execute("DELETE FROM google_daily WHERE day BETWEEN %s AND %s", (A, B))
            c.commit()
        clean()
        yield c
        c.rollback()
        clean()


def seed(c, days=(A, D(2019, 3, 2)), pixel_google=True):
    for d in days:
        c.execute("INSERT INTO google_daily (day, campaign_key, campaign_name, campaign_type, in_feed, spend, impressions, nc, nc_rev) VALUES (%s, 'zz', 'zz', 'Other', true, 50, 4000, 5, 400)", (d,))
        for acct, spend in (("Lonvera Main", 900), ("Lonvera BackUp", 100)):
            c.execute("INSERT INTO funnel_daily VALUES (%s, %s, %s, 100000, 2000, 1500, 300, 4, 300)", (d, acct, spend))
        c.execute("INSERT INTO upstack_orders_daily (day, nc_rev, nc_orders) VALUES (%s, 2000, 25)", (d,))
        c.execute("INSERT INTO funnel_pixel_daily VALUES (%s, 'Meta Ads', 3000, 3400, 400, 120)", (d,))
        if pixel_google:
            c.execute("INSERT INTO funnel_pixel_daily VALUES (%s, 'Google Ads', 200, 260, 30, 12)", (d,))
    c.commit()


def test_google_basis_uses_google_spend_pixel_steps_and_google_attributed_customers(conn):
    seed(conn)
    frame, loaded = F.paid_frame(conn, "google", A, B)
    assert sorted(frame) == [A, D(2019, 3, 2)] and loaded is not None
    assert frame[A] == {"sessions": 200.0, "add_to_carts": 30.0, "spend": 50.0, "impressions": 4000.0, "nc_customers": 5.0, "nc_revenue": 400.0, "new_visitors": None}


def test_both_basis_adds_spend_and_pixel_sources_but_takes_actual_new_customers_once(conn):
    seed(conn)
    frame, _ = F.paid_frame(conn, "both", A, B)
    assert frame[A] == {"sessions": 3200.0, "add_to_carts": 430.0, "spend": 1050.0, "impressions": 204000.0, "nc_customers": 25.0, "nc_revenue": 2000.0, "new_visitors": None}
    m = F.column(frame, "x", "history", "X", A, D(2019, 3, 2), F.PAID)["m"]
    assert abs(m["nc_roas"] - 4000 / 2100) < 1e-12                           # Total NC ROAS: actual new-customer revenue / (Meta + Google spend)


def test_a_day_missing_any_part_is_dropped_never_zero_filled(conn):
    seed(conn, days=(A, D(2019, 3, 2)))
    conn.execute("DELETE FROM funnel_daily WHERE day = %s AND account = 'Lonvera BackUp'", (D(2019, 3, 2),))        # one Meta account missing that day
    conn.commit()
    assert sorted(F.paid_frame(conn, "both", A, B)[0]) == [A]
    assert sorted(F.paid_frame(conn, "google", A, B)[0]) == [A, D(2019, 3, 2)]                                     # Google alone does not need Meta
    conn.execute("DELETE FROM funnel_pixel_daily WHERE source = 'Google Ads' AND day = %s", (A,))
    conn.commit()
    assert sorted(F.paid_frame(conn, "google", A, B)[0]) == [D(2019, 3, 2)]


def test_api_rejects_an_unknown_platform_and_serves_the_platform_views(client):
    assert client.get("/api/funnel?platform=tiktok").status_code == 400
    for platform in ("google", "both"):
        r = client.get(f"/api/funnel?platform={platform}&grain=month")
        assert r.status_code == 200
        j = r.get_json()
        assert j["platform"] == platform and j["title"] and j["rows"] and j["product_rows"] == []
        assert [x["key"] for x in j["driver_rows"]] == [k for k, _, _ in F.PAID_DRIVERS]
        if j["loaded"]:
            assert all("link_clicks" not in c["m"] for c in j["columns"])


def test_new_visitors_come_from_the_pixel_per_source_and_a_null_source_blanks_the_day(conn):
    seed(conn)
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = 1000 WHERE source = 'Meta Ads'")
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = 70 WHERE source = 'Google Ads'")
    conn.commit()
    assert F.paid_frame(conn, "google", A, B)[0][A]["new_visitors"] == 70.0                      # Google view: Google Ads only
    assert F.paid_frame(conn, "both", A, B)[0][A]["new_visitors"] == 1070.0                      # Meta + Google: the sum of both
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = NULL WHERE source = 'Google Ads' AND day = %s", (D(2019, 3, 2),))
    conn.commit()
    frame, _ = F.paid_frame(conn, "both", A, B)
    assert frame[D(2019, 3, 2)]["new_visitors"] is None and frame[D(2019, 3, 2)]["spend"] == 1050.0     # the day stays, only the new row is blank
    m = F.column(frame, "x", "history", "X", A, D(2019, 3, 2), F.PAID)["m"]
    assert m["new_visitors"] is None and m["spend"] == 2100.0


def test_meta_payload_reads_meta_ads_new_visitors_and_hides_the_rows_off_the_all_accounts_view(conn, monkeypatch):
    monkeypatch.setattr(F, "FIRST_DAY", A)                                                       # the rows live in 2019
    seed(conn)
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = 500 WHERE source = 'Meta Ads'")
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = 9 WHERE source = 'Google Ads'")
    conn.commit()
    j = F.payload(conn, "all", today=D(2019, 3, 3), grain="day")
    by = {c["key"]: c["m"] for c in j["columns"]}
    assert j["hide_rows"] == [] and by["d2019-03-01"]["new_visitors"] == 500.0                    # Meta Ads only, never Google's 9
    assert by["d2019-03-01"]["nc_conv_rate"] == 8 / 500                                           # 2 account rows x 4 purchases
    assert by["mtd"]["new_visitors"] == 1000.0 and by["mtd"]["nc_conv_rate"] == 16 / 1000
    assert F.payload(conn, "main", today=D(2019, 3, 3), grain="day")["hide_rows"] == ["new_visitors", "nc_conv_rate"]
    assert F.payload(conn, "all", today=D(2019, 3, 3), grain="day", product="boneflex")["hide_rows"] == ["new_visitors", "nc_conv_rate"]
    conn.execute("UPDATE funnel_pixel_daily SET new_visitors = NULL WHERE source = 'Meta Ads' AND day = %s", (D(2019, 3, 2),))
    conn.commit()
    by = {c["key"]: c["m"] for c in F.payload(conn, "all", today=D(2019, 3, 3), grain="day")["columns"]}
    assert by["mtd"]["new_visitors"] is None and by["mtd"]["nc_conv_rate"] is None and by["mtd"]["conv_rate"] is not None


def test_meta_purchases_sum_over_accounts_and_a_missing_account_blanks_only_that_day(conn, monkeypatch):
    monkeypatch.setattr(F, "FIRST_DAY", A)
    seed(conn)
    conn.execute("UPDATE funnel_daily SET meta_purchases = 30 WHERE account = 'Lonvera Main'")
    conn.execute("UPDATE funnel_daily SET meta_purchases = 10 WHERE account = 'Lonvera BackUp'")
    conn.commit()
    by = {c["key"]: c["m"] for c in F.payload(conn, "all", today=D(2019, 3, 3), grain="day")["columns"]}
    assert by["d2019-03-01"]["meta_purchases"] == 40.0 and by["d2019-03-01"]["meta_conv_rate"] == 40 / 4000       # 2 rows x 2000 clicks
    main = {c["key"]: c["m"] for c in F.payload(conn, "main", today=D(2019, 3, 3), grain="day")["columns"]}
    assert main["d2019-03-01"]["meta_conv_rate"] == 30 / 2000 and F.payload(conn, "main", today=D(2019, 3, 3), grain="day")["hide_rows"] == ["new_visitors", "nc_conv_rate"]
    conn.execute("UPDATE funnel_daily SET meta_purchases = NULL WHERE account = 'Lonvera BackUp' AND day = %s", (D(2019, 3, 2),))
    conn.commit()
    by = {c["key"]: c["m"] for c in F.payload(conn, "all", today=D(2019, 3, 3), grain="day")["columns"]}
    assert by["d2019-03-01"]["meta_conv_rate"] is not None and by["d2019-03-02"]["meta_conv_rate"] is None and by["mtd"]["meta_conv_rate"] is None
    assert by["mtd"]["conv_rate"] is not None                                                                          # the other rows keep their numbers
    main = {c["key"]: c["m"] for c in F.payload(conn, "main", today=D(2019, 3, 3), grain="day")["columns"]}
    assert main["mtd"]["meta_conv_rate"] == 60 / 4000                                                                  # Main alone is fully loaded
