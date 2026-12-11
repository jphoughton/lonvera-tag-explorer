"""The qb2026 product cost lines (5010 Amazon, 5020 Shopify) on the month pacing table come from units shipped x China unit cost."""
import datetime as dt
from collections import defaultdict
from types import SimpleNamespace

import pytest

from app.projection.pacing import feeds, month as M
from app.projection.pacing.levers import Levers

MONTH = dt.date(2026, 12, 1)
THR = dt.date(2026, 12, 9)
COST = {"bull": 2.26, "liver": 4.16, "boneflex": 2.59, "belle": 2.65}
GOAL = {"cogs_shopify": 41000.0, "cogs_amazon": 6000.0, "total_income": 500000.0}


def frame(days=9, intl_days=None, amazon_days=None):
    fr = feeds.Frame(MONTH, THR)
    fr.unit_cost = dict(COST)
    for loc, n in (("revamp", days), ("intl", days if intl_days is None else intl_days), ("amazon", days if amazon_days is None else amazon_days)):
        for prod, base in (("bull", 300), ("liver", 250), ("boneflex", 120), ("belle", 20)):
            for i in range(n):
                d = MONTH + dt.timedelta(days=i)
                fr.units.setdefault((loc, prod), {})[d] = float(base * (1 if loc == "revamp" else 0.4 if loc == "intl" else 0.1) + i)
                fr.present.setdefault("units_" + loc, set()).add(d)
    return fr


def ctx(fr, elapsed=9):
    book = SimpleNamespace(pnl=SimpleNamespace(chart="qb2026", lines={k: {MONTH: v} for k, v in GOAL.items()}), levers=Levers())
    return M.Ctx(MONTH, book, defaultdict(float), defaultdict(float), elapsed, 31, elapsed / 31, Levers(), fr, THR)


def expect(fr, locs, upto=9):
    return sum(u * COST[p] for (loc, p), byday in fr.units.items() if loc in locs for d, u in byday.items() if d < MONTH + dt.timedelta(days=upto))


def test_shopify_line_is_revamp_plus_intl_units_times_cost():
    fr = frame()
    u = M.unit_cogs(ctx(fr), "cogs_shopify")
    assert u.amt.mtd == pytest.approx(expect(fr, ("revamp", "intl")), abs=1e-6)
    assert u.days == 9 and u.thru == THR and u.units == pytest.approx(sum(v for (loc, _), byday in fr.units.items() if loc != "amazon" for v in byday.values()))


def test_amazon_line_is_amazon_units_times_cost():
    fr = frame()
    assert M.unit_cogs(ctx(fr), "cogs_amazon").amt.mtd == pytest.approx(expect(fr, ("amazon",)), abs=1e-6)


def test_row_projects_the_pace_and_keeps_the_plan_goal():
    c = ctx(frame())
    u = M.unit_cogs(c, "cogs_shopify")
    row = M.unit_cogs_row(c, M.Spec("qb_cogs_shopify", "5020 Shopify cost of goods (units)", "COST OF GOODS SOLD", "money", "down", 1), u)
    assert row["goal"] == GOAL["cogs_shopify"]                                   # the month goal is the plan value, unchanged
    assert row["mtd"] == pytest.approx(u.amt.mtd) and row["projection"] == pytest.approx(u.amt.mtd / 9 * 31)
    assert row["pacing"] == pytest.approx(row["projection"] / GOAL["cogs_shopify"]) and row["units_thru"] == "2026-12-09"
    assert row["last7"] == pytest.approx(sum(M.unit_cogs(c, "cogs_shopify").amt.l7 for _ in [0]))


def test_a_day_without_units_is_not_loaded_never_zero():
    fr = frame(days=9, intl_days=7)                                               # the international feed stops after Dec 7
    c = ctx(fr)
    u = M.unit_cogs(c, "cogs_shopify")
    assert u.days == 7 and u.thru == dt.date(2026, 12, 7)
    assert u.amt.mtd == pytest.approx(expect(fr, ("revamp", "intl"), 7))
    row = M.unit_cogs_row(c, M.Spec("k", "l", "g", "money", "down", 1), u)
    assert row["projection"] == pytest.approx(u.amt.mtd / 7 * 31) and "7 of 9 days" in row["note"]
    assert M.unit_cogs(c, "cogs_amazon").days == 9                               # the Amazon line has its own days


def test_no_units_or_costs_keeps_the_plan_share_estimate():
    fr = frame()
    fr.unit_cost = {}
    assert M.unit_cogs(ctx(fr), "cogs_shopify") is None
    assert M.unit_cogs(ctx(feeds.Frame(MONTH, THR)), "cogs_amazon") is None
