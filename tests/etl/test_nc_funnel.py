"""etl.nc_funnel (no network) and the single-day checkout pull of etl.landing_funnel."""
from __future__ import annotations

import datetime as dt

import pytest

from etl import landing_funnel as F
from etl import nc_funnel as N
from etl import upstack_api

D = dt.date


def test_steps_have_shopify_rows_for_all_products_only():
    assert {c for c, _, _ in N.steps("all", [])} == {"all", "champ", "shopify"}
    assert {c for c, _, _ in N.steps("beef-liver", ["/bl/sp"])} == {"all", "champ"}


def test_an_unfiltered_checkout_split_is_refused():
    day = lambda c, v, n: ("day", D(2026, 11, n), D(2026, 11, n), "all", c, "upstack", "purchase", v)
    N.check_purchases([day("all", 10, 1), day("champ", 6, 1), day("shopify", 4, 1)])
    with pytest.raises(upstack_api.UpstackError):
        N.check_purchases([day(c, 10, n) for n in (1, 2, 3) for c in ("all", "champ", "shopify")])


def test_wanted_periods():
    until = D(2026, 12, 1)
    nightly = N.wanted(until, False, {})
    assert ("day", D(2026, 11, 29), D(2026, 11, 29)) in nightly and ("day", D(2026, 11, 28), D(2026, 11, 28)) not in nightly
    full = N.wanted(until, True, {("day", until): until})
    assert ("day", until, until) not in full and ("month", D(2026, 9, 1), D(2026, 9, 30)) in full


def test_platform_spend_is_split_by_campaign_name():
    class Client:
        pixel = "p"

        def post(self, path, body, what):
            assert [m["measure"] for m in body["measures"]] == ["meta.spend", "meta.outbound_clicks"]
            return {"results": [{"data": {"primary": [{"campaignName": "Beef Liver Scaling", "meta.spend": 10.5, "meta.outbound_clicks": 4},
                                                      {"campaignName": "All_US", "meta.spend": 2, "meta.outbound_clicks": 1}]}}]}

    got = {(r[3], r[6]): r[7] for r in N.pull_platform(Client(), D(2026, 12, 1), D(2026, 12, 1), pace=0)}
    assert got[("all", "spend_cents")] == 1250 and got[("beef-liver", "spend_cents")] == 1050 and got[("boneflex", "clicks")] == 0 and got[("all", "clicks")] == 5


def test_checkouts_are_asked_one_day_at_a_time():
    asked, written = [], []

    class Funnels:
        def counts(self, lo, hi, first, then):
            asked.append((lo, hi))
            return 10, 3

    class Rules:
        is_landing = staticmethod(lambda p: True)
        product = staticmethod(lambda p: "beef-liver")

    class Conn:
        def execute(self, sql, args=()):
            self.sql = sql
            if sql.startswith("DELETE"):
                written.append(args[0])
            return self

        def fetchone(self):
            return None

        def fetchall(self):
            return [("/pages/try-beef-liver",)]

        def transaction(self):
            import contextlib
            return contextlib.nullcontext()

    from etl import db
    original, db.bulk_copy = db.bulk_copy, lambda *a: None
    try:
        n = F.pull_checkouts(Conn(), Funnels(), Rules(), D(2026, 11, 29), D(2026, 11, 30))
    finally:
        db.bulk_copy = original
    assert n == 2 and all(lo == hi for lo, hi in asked) and len(asked) == 4 and written == [D(2026, 11, 30), D(2026, 11, 29)]
