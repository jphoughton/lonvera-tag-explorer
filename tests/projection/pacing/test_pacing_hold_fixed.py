"""qb2026 month pacing: agency, overhead and interest lines are held at the previous month's QuickBooks books; the other lines stay a plan percent of income."""
import datetime as dt
from collections import defaultdict
from types import SimpleNamespace

import pytest

from app.projection.pacing import month as M
from app.projection.pacing.levers import Levers
from app.projection.pacing.targets import TargetBook

DEC, NOV = dt.date(2026, 12, 1), dt.date(2026, 11, 1)
NOV_ACT = {"creative_agency": 31981.45, "email_agency": 8500.0, "accounting": 1500.0, "consulting": 17100.0, "customer_service": 8970.0, "insurance_exp": 2305.13,
           "legal": 0.0, "office_supplies": 2850.0, "software_marketing": 8418.0, "software_operations": 6796.62, "interest_expense": 32508.89}
PCT = ("marketing_svcs", "chargeback_management", "bank_fees", "other_business")
GOAL_TI = 900000.0


def rows(mtd_income, status="books", with_nov=True, elapsed=10):
    lines = {"total_income": {DEC: GOAL_TI}}
    for k in M.QB_OPEX_LINES + ("interest_expense",):
        lines[k] = {DEC: 10000.0, **({NOV: NOV_ACT.get(k, 4321.0)} if with_nov else {})}
    pnl = SimpleNamespace(chart="qb2026", lines=lines, month_status={NOV: status} if status else {})
    book = TargetBook(pnl, None, None, levers=Levers())
    book.goal = lambda name, m: GOAL_TI if name == "total_rev" else 0.0         # the month's total-income goal (the base of every percent line)
    mtd = defaultdict(float)
    c = M.Ctx(DEC, book, mtd, defaultdict(float), elapsed, 31, elapsed / 31, Levers(), None, dt.date(2026, 12, 10))
    # income is the (est.) base of every percent line: pin it through the revenue rows
    c.mtd["o_total_rev"] = mtd_income
    return {r["key"]: r for r in M.build_rows(c)}


@pytest.mark.parametrize("income", [100000.0, 400000.0])
def test_held_lines_project_to_prior_month_regardless_of_revenue_pace(income):
    r = rows(income)
    for k in M.HELD_FIXED:
        row = r["qb_" + k] if k != "interest_expense" else r[k]
        assert row["projection"] == pytest.approx(NOV_ACT[k]), k
        assert row["goal"] == 10000.0                                  # the plan goal is unchanged
        assert "Held at Nov" in row["note"] and row["label"].endswith("(held)")


def test_percent_lines_still_scale_with_revenue():
    lo, hi = rows(100000.0), rows(400000.0)
    for k in PCT:
        assert hi["qb_" + k]["projection"] > lo["qb_" + k]["projection"] > 0
        assert hi["qb_" + k]["label"].endswith("(est.)")


def test_interest_is_a_memo_row_and_not_in_noi():
    a, b = rows(400000.0), rows(400000.0)
    assert a["interest_expense"]["kind"] == "memo"
    assert a["noi"]["projection"] == pytest.approx(a["ebitda"]["projection"])


def test_missing_prior_books_falls_back_to_the_percent_logic():
    for kw in ({"status": None}, {"status": "feeds"}):
        r = rows(400000.0, **kw)
        assert r["qb_consulting"]["label"].endswith("(est.)") and "interest_expense" not in r
        assert r["qb_consulting"]["projection"] != pytest.approx(NOV_ACT["consulting"])


def test_a_loaded_month_without_a_value_holds_at_zero():
    r = rows(400000.0)
    assert r["qb_legal"]["projection"] == 0.0
