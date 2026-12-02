"""etl/backfill_new_visitors.py: only UPDATEs the new_visitors column of rows that exist, never inserts, never writes before 2025-05-08, dry run by default.
Rows live in 2025-05 / 2019 so no fixture data meets them; the Upstack client is a fake (no network)."""
import datetime as dt

import psycopg
import pytest
from psycopg.rows import dict_row

from etl import backfill_new_visitors as B

from .conftest import DB_URL

D = dt.date
DAYS = (D(2025, 5, 6), D(2025, 5, 7), D(2025, 5, 8), D(2025, 5, 9), D(2025, 5, 10))


def test_plan_skips_before_history_never_inserts_and_counts_unmatched():
    existing = {(d, s) for d in DAYS[:4] for s in B.PIXEL_SOURCES}
    got = {(D(2025, 5, 7), "Meta Ads"): 99.0, (D(2025, 5, 8), "Meta Ads"): 10.0, (D(2025, 5, 9), "Meta Ads"): 20.0, (D(2025, 5, 9), "Google Ads"): 3.0, (D(2025, 5, 10), "Meta Ads"): 30.0}
    p = B.plan(existing, got, {D(2025, 5, 7), D(2025, 5, 8), D(2025, 5, 9), D(2025, 5, 10)}, DAYS[0], DAYS[-1])
    assert p["updates"] == {(D(2025, 5, 8), "Meta Ads"): 10.0, (D(2025, 5, 9), "Meta Ads"): 20.0, (D(2025, 5, 9), "Google Ads"): 3.0, (D(2025, 5, 8), "Google Ads"): 0.0}
    assert p["unmatched"] == [(D(2025, 5, 10), "Meta Ads")]                          # Upstack has it, the app has no row: counted, not inserted
    assert p["before_history"] == 4 and all(k[0] >= B.HISTORY_FROM for k in p["updates"])


def test_a_day_upstack_returned_nothing_for_stays_null_not_zero():
    existing = {(D(2025, 5, 9), "Meta Ads"), (D(2025, 5, 9), "Google Ads")}
    p = B.plan(existing, {}, set(), D(2025, 5, 9), D(2025, 5, 9))
    assert p["updates"] == {} and p["left_null"] == 2


class FakeClient:
    pixel = "p"

    def __init__(self, rows):
        self.rows, self.bodies = rows, []

    def post(self, path, body, what, retries=7):
        self.bodies.append(body)
        a, b = dt.date.fromisoformat(body["dateRange"]["start"]), dt.date.fromisoformat(body["dateRange"]["end"])
        return {"results": [{"data": {"primary": [{"dt": d.isoformat(), "utm_source": s, "tracked.new_visitors": v} for (d, s), v in self.rows.items() if a <= d <= b]}}]}


@pytest.fixture()
def conn(fx):
    with psycopg.connect(DB_URL, row_factory=None) as c:
        c.execute("DELETE FROM funnel_pixel_daily WHERE day BETWEEN '2025-05-01' AND '2025-05-31'")
        for d in DAYS[:4]:
            for s in B.PIXEL_SOURCES:
                c.execute("INSERT INTO funnel_pixel_daily (day, source, sessions, page_views, add_to_carts, initiate_checkouts) VALUES (%s, %s, 5, 6, 7, 8)", (d, s))
        c.commit()
        yield c
        c.rollback()
        c.execute("DELETE FROM funnel_pixel_daily WHERE day BETWEEN '2025-05-01' AND '2025-05-31'")
        c.commit()


def snapshot(c):
    return c.execute("SELECT day, source, sessions, page_views, add_to_carts, initiate_checkouts, new_visitors, loaded_at FROM funnel_pixel_daily WHERE day BETWEEN '2025-05-01' AND '2025-05-31' ORDER BY 1, 2").fetchall()


def test_dry_run_writes_nothing_and_apply_updates_only_new_visitors_of_existing_rows(conn):
    rows = {(D(2025, 5, 7), "Meta Ads"): 99.0, (D(2025, 5, 8), "Meta Ads"): 2411.0, (D(2025, 5, 9), "Meta Ads"): 20.0, (D(2025, 5, 9), "Google Ads"): 3.0, (D(2025, 5, 10), "Meta Ads"): 30.0}
    before = snapshot(conn)
    out = B.run(conn, FakeClient(rows), DAYS[0], DAYS[-1], apply=False)
    assert snapshot(conn) == before and out["would_update"] == 4 and out["rows_changed"] is None and out["applied"] is False
    assert out["upstack_rows_without_existing_row"] == 1 and out["existing_rows_before_2025-05-08_left_null"] == 4
    out = B.run(conn, FakeClient(rows), DAYS[0], DAYS[-1], apply=True)
    conn.commit()
    after = snapshot(conn)
    assert len(after) == len(before) == 8                                                       # no row inserted (5/10 had no row)
    assert out["rows_changed"] == 4
    nv = {(r[0], r[1]): r[6] for r in after}
    assert nv[(D(2025, 5, 6), "Meta Ads")] is None and nv[(D(2025, 5, 7), "Meta Ads")] is None   # before 2025-05-08: NULL, the 99 was ignored
    assert nv[(D(2025, 5, 8), "Meta Ads")] == 2411 and nv[(D(2025, 5, 8), "Google Ads")] == 0 and nv[(D(2025, 5, 9), "Google Ads")] == 3
    assert [r[:6] + r[7:] for r in after] == [r[:6] + r[7:] for r in before]                    # every other column (loaded_at too) is untouched


def test_the_query_asks_only_for_new_visitors_by_utm_source_and_not_before_the_history_start(conn):
    fc = FakeClient({})
    B.run(conn, fc, D(2025, 1, 1), D(2025, 5, 10), apply=False)
    assert fc.bodies and fc.bodies[0]["dateRange"]["start"] == "2025-05-08"
    assert all(b["measures"] == [{"measure": "tracked.new_visitors"}] and b["dimensions"] == ["utm_source"] for b in fc.bodies)
