"""Month pacing (Automated Pacing), Month Snapshot, payback box and the intraday Meta spend projection.

Month pacing compares a month's actuals so far with the scenario's P&L goal for that month. For every metric:
  MTD actual        sum over the days with data (through yesterday)
  Last 7-day avg    average per day over the last 7 full days
  MTD should be     goal x share of the month elapsed
  EOM goal          the P&L amount for the month
  EOM projection    MTD / days with data x days in the month (ratios carry their MTD value)
  Pacing            projection / goal; status colors read the direction (revenue and profit: more is better; costs and CPA: less is better)
  Daily needed      what each remaining day must average to land on the goal (ratios: the incremental ratio the rest of the month needs)
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from .feeds import Frame
from .periods import add_months, data_through as dthru, days_elapsed as dels, days_in_month, iter_days, month_end, month_start
from .rollup import Period, aggregate, project
from ..financing import calc as fin_calc, model as fin_model, params as fin_params
from . import levers as lv
from .levers import Levers
from .targets import TargetBook

GOOD, WARN, BAD, PLAN, NONE = "good", "warn", "bad", "plan", "none"


# ---------------------------------------------------------------------------------------------------------------- building blocks

@dataclass
class Amt:
    """A flow metric for one month: month-to-date total, per-day average of the last 7 days, and the month's goal."""
    mtd: float
    l7: float
    goal: float | None

    def __add__(self, o: "Amt") -> "Amt":
        g = None if self.goal is None or o.goal is None else self.goal + o.goal
        return Amt(self.mtd + o.mtd, self.l7 + o.l7, g)

    def __sub__(self, o: "Amt") -> "Amt":
        g = None if self.goal is None or o.goal is None else self.goal - o.goal
        return Amt(self.mtd - o.mtd, self.l7 - o.l7, g)


@dataclass
class Ctx:
    month: date
    book: TargetBook
    mtd: dict                  # summed bases, month start .. data_through
    l7: dict                   # summed bases, last 7 full days
    elapsed: int
    dim: int
    frac: float                # share of the month elapsed
    levers: Levers = field(default_factory=Levers)
    fr: Frame | None = None    # the frame the sums came from (ratios across feeds are cut to the days every feed has)
    thr: date | None = None    # last day counted in mtd

    @property
    def remaining(self) -> int:
        return self.dim - self.elapsed


def base_amt(c: Ctx, key: str, goal: float | None) -> Amt:
    return Amt(c.mtd[key], c.l7[key] / c.levers.last_days, goal)


def plan_amt(c: Ctx, goal: float | None) -> Amt:
    """A plan-only line (no measured feed): spread evenly over the month."""
    g = goal or 0.0
    return Amt(g * c.frac, g / c.dim, goal)


def line_amt(c: Ctx, key: str, drivers: dict[str, Amt]) -> Amt:
    """A P&L cost line: rate x driver (variable) or goal x share elapsed (fixed)."""
    line = c.book.line(key)
    goal = c.book.line_goal(line, c.month)
    if line.driver == "fixed":
        return Amt(goal * c.frac, goal / c.dim, goal)
    rate = c.book.rate(line, c.month)
    d = drivers[line.driver]
    return Amt(d.mtd * rate, d.l7 * rate, goal)


# ---------------------------------------------------------------------------------------------------------------- the table

@dataclass
class Spec:
    key: str
    label: str
    group: str
    fmt: str
    direction: str | None            # 'up' | 'down' | None (no status)
    indent: int = 0
    kind: str = "line"               # line | subtotal | ratio | memo
    note: str = ""


def _status(p: float | None, direction: str | None, L: Levers | None = None) -> str:
    """Revenue and profit (up): on pace from pace_good, watch from pace_warn. Costs (down): within plan up to 1/pace_good-style 100%, watch up to cost_warn."""
    L = L or Levers()
    if p is None or not math.isfinite(p) or direction is None:
        return NONE
    if direction == "up":
        return GOOD if p >= L.pace_good else WARN if p >= L.pace_warn else BAD
    return GOOD if p <= 1 else WARN if p <= L.cost_warn else BAD


def _row(spec: Spec, mtd, l7, goal, projection, should_be, needed, L: Levers | None = None) -> dict:
    pacing = None
    if goal not in (None, 0) and projection is not None and (goal > 0 or spec.direction is None):       # a negative goal only reads as a pace on rows with no status
        pacing = projection / goal
    return {"key": spec.key, "label": spec.label, "group": spec.group, "fmt": spec.fmt, "indent": spec.indent, "kind": spec.kind,
            "direction": spec.direction, "note": spec.note, "mtd": mtd, "last7": l7, "goal": goal, "projection": projection, "should_be": should_be,
            "daily_needed": needed, "pacing": pacing, "status": _status(pacing, spec.direction, L)}


def amount_row(c: Ctx, spec: Spec, a: Amt, plan_only: bool = False) -> dict:
    proj = a.goal if plan_only else (a.mtd / c.elapsed * c.dim if c.elapsed else None)
    if plan_only and a.goal is None:
        proj = None
    should = a.goal * c.frac if a.goal is not None else None
    needed = (a.goal - a.mtd) / c.remaining if a.goal is not None and c.remaining > 0 else None
    return _row(spec, a.mtd, a.l7, a.goal, proj, should, needed, c.levers)


def ratio_row(c: Ctx, spec: Spec, num: Amt, den: Amt, scale: float = 1.0, like: tuple[Amt, Amt, date | None, int, int] | None = None) -> dict:
    """num / den. The projection is the MTD ratio; the needed ratio is the incremental num / incremental den the rest of the month requires.
    `like` = (num, den, last day, days used, days loaded) over only the days every feed behind the ratio has: the ratio then reads those, the amounts keep all days."""
    f = lambda n, d: (n / d * scale) if d else None                                  # noqa: E731
    rn, rd = (like[0], like[1]) if like else (num, den)
    mtd, l7 = f(rn.mtd, rd.mtd), f(rn.l7, rd.l7)
    goal = f(num.goal, den.goal) if num.goal is not None and den.goal is not None else None
    needed = None
    if num.goal is not None and den.goal is not None and den.goal - den.mtd > 0:
        needed = (num.goal - num.mtd) / (den.goal - den.mtd) * scale
    row = _row(spec, mtd, l7, goal, mtd, goal, needed, c.levers)
    if like:
        thru, used, loaded = like[2], like[3], like[4]
        row["ratio_thru"] = thru.isoformat() if thru else None
        row["note"] = (spec.note + " " if spec.note else "") + (f"Ratio uses the {used} of {loaded} loaded days that every source behind it has"
                                                                 + (f" (through {thru.strftime('%b')} {thru.day})" if thru else "") + "; the amounts include every loaded day.")
    return row


def _amts(c: Ctx) -> dict[str, Amt]:
    """The measured amounts the ratio rows divide, from the sums held by `c` (so a ctx cut to some days gives the amounts of those days)."""
    g = lambda name: c.book.goal(name, c.month)                                      # noqa: E731
    nc = base_amt(c, "o_nc_rev", g("nc_rev"))
    ncc = base_amt(c, "o_nc_orders", g("nc_orders"))
    meta = base_amt(c, "m_spend", g("spend_meta"))
    goog = base_amt(c, "g_spend", g("spend_google"))
    aads = base_amt(c, "a_ad_spend", g("spend_amazon"))
    tik = plan_amt(c, g("spend_tiktok"))
    adv = meta + goog + aads + tik
    adv.goal = g("spend_total")
    dtc_ad = meta + goog
    dtc_ad.goal = g("dtc_ad_spend")
    co_rev = Amt(nc.mtd + c.mtd["a_nc_rev"], nc.l7 + c.l7["a_nc_rev"] / c.levers.last_days, None)
    co_cus = Amt(ncc.mtd + c.mtd["a_nc_orders"], ncc.l7 + c.l7["a_nc_orders"] / c.levers.last_days, None)
    co_adv = Amt(adv.mtd, adv.l7, None)
    return {"nc": nc, "ncc": ncc, "dtc_ad": dtc_ad, "co_rev": co_rev, "co_cus": co_cus, "co_adv": co_adv}


FEEDS_NC_ROAS = ("orders", "meta", "google")
FEEDS_COMPANY = ("orders", "amazon", "meta", "google")


def _like(c: Ctx, feeds: tuple[str, ...]) -> tuple[Ctx, date | None, int, int] | None:
    """A ctx over only the days every feed in `feeds` has a row (within the elapsed days / the recent window), or None when that is every elapsed day
    (nothing to cut) or the frame is unknown. Returns (ctx, last such day, days used, days loaded)."""
    if c.fr is None or c.thr is None or not c.elapsed:
        return None
    present = [p for p in (c.fr.present.get(f) for f in feeds) if p]            # a feed with no row anywhere in the frame is not loaded at all: nothing to align to
    if not present:
        return None
    month_days = [d for d in iter_days(c.month, c.thr)]
    common = [d for d in month_days if all(d in p for p in present)]
    if len(common) == len(month_days):
        return None
    cs = set(common)
    mtd: dict = defaultdict(float)
    for d in common:
        for k, v in (c.fr.days.get(d) or {}).items():
            mtd[k] += v
    l7: dict = defaultdict(float)
    for k in range(c.levers.last_days):
        d = c.thr - timedelta(days=k)
        if d in cs:
            for key, v in (c.fr.days.get(d) or {}).items():
                l7[key] += v
    return replace(c, mtd=mtd, l7=l7), (max(common) if common else None), len(common), len(month_days)


# The new chart (qb2026): every cost line is a plan percent of total income, so month to date it is that percent x month-to-date total income (estimated;
# the advertising lines with a live feed keep it). These are the lines the table shows under each heading, in account order.
QB_COGS_LINES = ("cogs_amazon", "cogs_shopify", "cogs_tiktok", "threepl_services", "fba_fees", "adyen_fees", "amazon_fees", "paypal_fees", "shopify_fees",
                 "tiktok_fees", "pay_processing")
QB_OPEX_LINES = ("creative_agency", "email_agency", "marketing_svcs", "accounting", "chargeback_management", "consulting", "customer_service", "insurance_exp",
                 "legal", "office_supplies", "software_marketing", "software_operations", "bank_fees", "other_business")


def _is_qb(c: Ctx) -> bool:
    return getattr(getattr(c.book, "pnl", None), "chart", "sheet") == "qb2026"


def _qb_goal(c: Ctx, key: str) -> float:
    return float(((getattr(c.book.pnl, "lines", None) or {}).get(key) or {}).get(c.month, 0.0) or 0.0)


def _qb_label(key: str) -> str:
    from ..pnl.charts import qb2026
    return qb2026.LINE_KEYS[key].label


def _qb_rate_amt(c: Ctx, key: str, income: Amt) -> Amt:
    """A qb2026 line estimated at its plan share of total income: goal / the month's total-income goal x month-to-date total income."""
    goal = _qb_goal(c, key)
    ti = income.goal
    rate = goal / ti if ti else 0.0
    return Amt(income.mtd * rate, income.l7 * rate, goal)


# Agency retainers, overhead and interest do not move with revenue: for the current month they are held at the previous month's QuickBooks books
# (not a plan percent of income, which shrinks them whenever revenue runs under plan). Needs the previous month loaded as books; else the percent logic.
HELD_FIXED = ("creative_agency", "email_agency", "accounting", "consulting", "customer_service", "insurance_exp", "legal", "office_supplies",
              "software_marketing", "software_operations", "interest_expense")


def held_fixed(c: Ctx, key: str) -> float | None:
    """The previous month's QuickBooks actual of `key` (a loaded leaf with no value is 0), or None when that month is not loaded as books."""
    prev = add_months(c.month, -1)
    if getattr(c.book.pnl, "month_status", {}).get(prev) != "books":
        return None
    return float(((getattr(c.book.pnl, "lines", None) or {}).get(key) or {}).get(prev, 0.0) or 0.0)


def held_amt(c: Ctx, key: str, prior: float) -> Amt:
    """A held line: the prior month's dollars spread over the days (month to date = share of the month elapsed), the goal stays the plan's."""
    return Amt(prior * c.frac, prior / c.dim if c.dim else 0.0, _qb_goal(c, key))


def held_row(c: Ctx, spec: Spec, key: str, prior: float, a: Amt) -> dict:
    row = amount_row(c, spec, a)
    prev = add_months(c.month, -1)
    row["note"] = f"Held at {prev.strftime('%b')} QuickBooks actual (${prior:,.0f}), not a percent of income"
    row["held"] = prior
    return row


UNIT_COGS = {"cogs_shopify": ("revamp", "intl"), "cogs_amazon": ("amazon",)}      # qb2026 product cost lines worked out from units shipped x China unit cost


@dataclass
class UnitCogs:
    """Month-to-date product cost from units: `amt` over the days loaded; `roll` the same pace carried to every elapsed day (what the subtotals add)."""
    amt: Amt
    roll: Amt
    days: int
    thru: date
    units: float


def unit_cogs(c: Ctx, key: str) -> UnitCogs | None:
    """Sum over the month's days (through the last complete day) and products of units x the product's China unit cost, for the locations behind `key`.
    A day counts only when every location behind the line has units for it; the month stops at the last such day (a missing day is not loaded, never zero).
    None when there are no units or costs at all (the line then keeps the plan-share estimate)."""
    fr, locs = c.fr, UNIT_COGS.get(key)
    if fr is None or c.thr is None or not locs or not fr.unit_cost or not c.elapsed:
        return None
    have = [fr.present.get("units_" + l) for l in locs]
    if not all(have):
        return None
    loaded = [d for d in iter_days(c.month, c.thr) if all(d in h for h in have)]
    if not loaded:
        return None
    cost_of: dict[date, float] = defaultdict(float)
    units_of: dict[date, float] = defaultdict(float)
    for (loc, prod), byday in fr.units.items():
        if loc in locs and prod in fr.unit_cost:
            for d, u in byday.items():
                cost_of[d] += u * fr.unit_cost[prod]
                units_of[d] += u
    mtd = sum(cost_of[d] for d in loaded)
    last = [d for d in (c.thr - timedelta(days=k) for k in range(c.levers.last_days)) if d in set(loaded)]
    l7 = sum(cost_of[d] for d in last) / len(last) if last else 0.0
    goal = _qb_goal(c, key)
    n = len(loaded)
    return UnitCogs(Amt(mtd, l7, goal), Amt(mtd / n * c.elapsed, l7, goal), n, max(loaded), sum(units_of[d] for d in loaded))


def unit_cogs_row(c: Ctx, spec: Spec, u: UnitCogs) -> dict:
    """The row of a unit-based cost line: the projection is the pace over the days loaded carried to the whole month; the goal stays the plan's."""
    a = u.amt
    proj = a.mtd / u.days * c.dim
    should = a.goal * c.frac if a.goal is not None else None
    left = c.dim - u.days
    needed = (a.goal - a.mtd) / left if a.goal is not None and left > 0 else None
    row = _row(spec, a.mtd, a.l7, a.goal, proj, should, needed, c.levers)
    row["units_thru"] = u.thru.isoformat()
    row["units_mtd"] = u.units
    row["note"] = (f"Units shipped x China unit cost, {u.units:,.0f} units through {u.thru.strftime('%b')} {u.thru.day}"
                   + ("" if u.days == c.elapsed else f" ({u.days} of {c.elapsed} days loaded)") + ". Goal: the plan's percent of total income.")
    return row


def build_rows(c: Ctx) -> list[dict]:
    """Every metric row of the month pacing table, in sheet order."""
    bk = c.book
    m = c.month
    g = lambda name: bk.goal(name, m)                                                # noqa: E731
    dtc = base_amt(c, "o_total_rev", g("dtc_rev"))
    nc = base_amt(c, "o_nc_rev", g("nc_rev"))
    rep = base_amt(c, "o_rc_rev", g("repeat_rev"))
    amz = base_amt(c, "a_revenue", g("amazon_rev"))
    qb = _is_qb(c)
    if qb:        # shipping income and refunds and discounts are plan rates on gross sales, applied to the gross sales so far; revenue is total income
        gross_goal = sum(_qb_goal(c, k) for k in ("dtc_sales", "amazon_sales", "tiktok_sales"))
        gross = dtc + amz
        ship = Amt(0.0, 0.0, _qb_goal(c, "shipping_income"))
        refd = Amt(0.0, 0.0, _qb_goal(c, "refunds_discounts"))
        for part, amt in (("shipping_income", ship), ("refunds_discounts", refd)):
            rt = _qb_goal(c, part) / gross_goal if gross_goal else 0.0
            amt.mtd, amt.l7 = gross.mtd * rt, gross.l7 * rt
        tax = ship + refd
        tax.goal = (ship.goal or 0.0) + (refd.goal or 0.0)
    else:
        tax_rate = bk.tax_rate(m)
        tax = Amt(dtc.mtd * tax_rate, dtc.l7 * tax_rate, g("tax"))
    total = dtc + amz + tax
    total.goal = g("total_rev")
    dr = {"total_rev": total, "dtc_rev": dtc, "amazon_rev": amz}

    ncc = base_amt(c, "o_nc_orders", g("nc_orders"))
    meta = base_amt(c, "m_spend", g("spend_meta"))
    goog = base_amt(c, "g_spend", g("spend_google"))
    aads = base_amt(c, "a_ad_spend", g("spend_amazon"))
    tik = plan_amt(c, g("spend_tiktok"))
    adv = meta + goog + aads + tik
    adv.goal = g("spend_total")
    dtc_ad = meta + goog
    dtc_ad.goal = g("dtc_ad_spend")

    if qb:
        axon = _qb_rate_amt(c, "axon_ads", total)
        adv = adv + axon
        adv.goal = _qb_goal(c, "marketing_media_total")
        qcl = {k: _qb_rate_amt(c, k, total) for k in QB_COGS_LINES + QB_OPEX_LINES}
        ucg = {k: unit_cogs(c, k) for k in UNIT_COGS}
        qcl_pace = dict(qcl)                  # product cost from units shipped: the rows show the days loaded; EBITDA carries that pace to every elapsed day
        for k, u in ucg.items():
            if u is not None:
                qcl[k] = u.amt
                qcl_pace[k] = u.roll
        cogs_total = Amt(0.0, 0.0, 0.0)
        cogs_pace = Amt(0.0, 0.0, 0.0)
        for k in QB_COGS_LINES:
            cogs_total = cogs_total + qcl[k]
            cogs_pace = cogs_pace + qcl_pace[k]
        held = {}
        for k in HELD_FIXED:
            v = held_fixed(c, k) if c.elapsed else None
            if v is not None:
                held[k] = v
        for k in QB_OPEX_LINES:
            if k in held:
                qcl[k] = held_amt(c, k, held[k])
        opex = Amt(0.0, 0.0, 0.0)
        for k in QB_OPEX_LINES:
            opex = opex + qcl[k]
    else:
        cl = {ln.key: line_amt(c, ln.key, dr) for ln in bk.lines_()}
        fees = cl["amazon_fees_var"] + cl["amazon_fees_fixed"]
        cogs_total = fees + cl["cogs_direct"] + cl["fulfillment"] + cl["inbound"] + cl["payment"]
        cogs_pace = cogs_total
        mkt = cl["mkt_fixed"] + cl["mkt_software"]
        ovh = cl["ovh_fixed"] + cl["ovh_dtc"] + cl["ovh_total"]
        opex = mkt + cl["other_biz"] + cl["headcount"] + ovh
    below_goal = bk.below_ebitda(m)
    ebitda = total - cogs_pace - adv - opex
    ebitda.goal = bk.ebitda_goal(m)
    below = plan_amt(c, below_goal)
    noi = ebitda - below
    noi.goal = g("noi")

    rows: list[dict] = []
    add = rows.append
    S_ = Spec
    cuts: dict[tuple, Any] = {}

    def rr(spec: Spec, num: Amt, den: Amt, nk: str, dk: str, feeds: tuple[str, ...]) -> dict:
        """A ratio whose two sides come from different feeds: read over the days all of them have (amounts keep every loaded day)."""
        if feeds not in cuts:
            cut = _like(c, feeds)
            cuts[feeds] = None if cut is None else (_amts(cut[0]), cut[1], cut[2], cut[3])
        cut = cuts[feeds]
        like = None if cut is None else (cut[0][nk], cut[0][dk], cut[1], cut[2], cut[3])
        return ratio_row(c, spec, num, den, 1.0, like)
    add(amount_row(c, S_("total_rev", "Revenue", "REVENUE", "money", "up", 0, "subtotal",
                         "Total income: DTC + Amazon + shipping income (est.) + refunds and discounts (est.)" if qb else "DTC + Amazon + estimated sales tax (net of tax)"), total))
    add(amount_row(c, S_("dtc_rev", "DTC revenue", "REVENUE", "money", "up", 1, note="Shopify total revenue"), dtc))
    add(amount_row(c, S_("nc_rev", "DTC new-customer revenue", "REVENUE", "money", "up", 1), nc))
    add(amount_row(c, S_("repeat_rev", "DTC repeat revenue", "REVENUE", "money", "up", 1), rep))
    add(rr(S_("nc_roas", "DTC NC ROAS", "REVENUE", "x", "up", 1, "ratio", "New-customer revenue / DTC ad spend"), nc, dtc_ad, "nc", "dtc_ad", FEEDS_NC_ROAS))
    add(rr(S_("nc_cpa", "DTC NC CPA", "REVENUE", "money2", "down", 1, "ratio", "DTC ad spend / new customers"), dtc_ad, ncc, "dtc_ad", "ncc", FEEDS_NC_ROAS))
    add(ratio_row(c, S_("dtc_nc_aov", "DTC NC AOV", "REVENUE", "money2", "up", 1, "ratio",
                        "New-customer revenue / new customers, month to date. Goal: the plan's new-customer revenue / the plan's new customers (the plan's AOV)."), nc, ncc))
    add(amount_row(c, S_("amazon_rev", "Amazon revenue", "REVENUE", "money", "up", 1), amz))
    if qb:        # the new chart has no sales-tax line: shipping income and refunds and discounts, each estimated with the plan rate on the gross sales so far
        add(amount_row(c, S_("shipping_income", "Shipping income (est.)", "REVENUE", "money", None, 1, "memo",
                             "Plan rate on gross sales x gross sales so far (account 4200)"), ship))
        add(amount_row(c, S_("refunds_discounts", "Refunds and discounts (est.)", "REVENUE", "money", None, 1, "memo",
                             "Plan rate on gross sales x gross sales so far, negative (account 4400). No sales tax is deducted."), refd))
    else:
        add(amount_row(c, S_("sales_tax", "Sales tax (est.)", "REVENUE", "money", None, 1, "memo", "DTC revenue x the plan's sales-tax rate"), tax))
    add(_proj_only(c, S_("refunds", "Refunds (actual)", "REVENUE", "money", None, 1, "memo", "Shopify refunds so far. The plan's revenue does not deduct refunds."),
                   base_amt(c, "o_refunds", None)))

    cogs_row = amount_row(c, S_("cogs", "Cost of goods sold", "COST OF GOODS SOLD", "money", "down", 0, "subtotal",
                                "Each line: plan percent of total income x total income so far (est.); the two product cost lines come from units shipped x China unit cost"
                                if qb else ""), cogs_total)
    add(cogs_row)
    if qb:
        for k in QB_COGS_LINES:
            u = ucg.get(k)
            if u is not None:
                add(unit_cogs_row(c, S_("qb_" + k, _qb_label(k) + " (units)", "COST OF GOODS SOLD", "money", "down", 1), u))
            else:
                add(amount_row(c, S_("qb_" + k, _qb_label(k) + " (est.)", "COST OF GOODS SOLD", "money", "down", 1), qcl[k]))
        if any(u is not None for u in ucg.values()):          # the subtotal's projection is its lines' projections (a unit line may have fewer days loaded)
            kids = [r for r in rows if r["key"].startswith("qb_") and r["group"] == "COST OF GOODS SOLD"]
            if all(r["projection"] is not None for r in kids):
                cogs_row["projection"] = sum(r["projection"] for r in kids)
                cogs_row["pacing"] = cogs_row["projection"] / cogs_row["goal"] if cogs_row["goal"] else None
                cogs_row["status"] = _status(cogs_row["pacing"], "down", c.levers)
    else:
        add(amount_row(c, S_("amazon_fees", "Amazon fees", "COST OF GOODS SOLD", "money", "down", 1), fees))
        add(amount_row(c, S_("cogs_direct", "COGS (direct)", "COST OF GOODS SOLD", "money", "down", 1), cl["cogs_direct"]))
        add(amount_row(c, S_("fulfillment", "Fulfillment", "COST OF GOODS SOLD", "money", "down", 1), cl["fulfillment"]))
        add(amount_row(c, S_("inbound", "Inbound shipping", "COST OF GOODS SOLD", "money", "down", 1), cl["inbound"]))
        add(amount_row(c, S_("payment", "Payment processing", "COST OF GOODS SOLD", "money", "down", 1), cl["payment"]))

    add(amount_row(c, S_("advertising", "Advertising", "ADVERTISING", "money", "down", 0, "subtotal"), adv))
    add(amount_row(c, S_("ad_meta", "Meta", "ADVERTISING", "money", "down", 1), meta))
    add(amount_row(c, S_("ad_google", "Google", "ADVERTISING", "money", "down", 1), goog))
    add(amount_row(c, S_("ad_amazon", "Amazon", "ADVERTISING", "money", "down", 1), aads))
    add(amount_row(c, S_("ad_tiktok", "TikTok (plan)", "ADVERTISING", "money", None, 1, "memo", "No daily feed: the plan spread over the month"), tik, plan_only=True))
    if qb:
        add(amount_row(c, S_("ad_axon", _qb_label("axon_ads") + " (est.)", "ADVERTISING", "money", "down", 1, note="No daily feed: plan percent of total income x total income so far"), axon))

    add(amount_row(c, S_("opex", "Other operating expenses", "OTHER OPERATING EXPENSES", "money", "down", 0, "subtotal",
                         "Each line: plan percent of total income x total income so far (est.)" if qb else ""), opex))
    if qb:
        for k in QB_OPEX_LINES:
            if k in held:
                add(held_row(c, S_("qb_" + k, _qb_label(k) + " (held)", "OTHER OPERATING EXPENSES", "money", "down", 1), k, held[k], qcl[k]))
            else:
                add(amount_row(c, S_("qb_" + k, _qb_label(k) + " (est.)", "OTHER OPERATING EXPENSES", "money", "down", 1), qcl[k]))
    else:
        add(amount_row(c, S_("marketing_opex", "Marketing opex", "OTHER OPERATING EXPENSES", "money", "down", 1), mkt))
        add(amount_row(c, S_("other_business", "Other business", "OTHER OPERATING EXPENSES", "money", "down", 1), cl["other_biz"]))
        add(amount_row(c, S_("headcount", "Headcount", "OTHER OPERATING EXPENSES", "money", None, 1, "memo", "Fixed monthly plan"), cl["headcount"], plan_only=True))
        add(amount_row(c, S_("overhead", "Overhead", "OTHER OPERATING EXPENSES", "money", "down", 1), ovh))

    add(amount_row(c, S_("ebitda", "EBITDA", "PROFIT", "money", "up", 0, "total"), ebitda))
    add(amount_row(c, S_("below_ebitda", "Items below EBITDA", "PROFIT", "money", None, 1, "memo", "Marketing influencers + uncategorized, plan"), below, plan_only=True))
    add(amount_row(c, S_("noi", "NOI", "PROFIT", "money", "up", 0, "total", "Net operating income"), noi))
    if qb and "interest_expense" in held:          # below net operating income in this chart; shown so the held dollars are visible, not subtracted from NOI
        add(held_row(c, S_("interest_expense", _qb_label("interest_expense") + " (held)", "PROFIT", "money", None, 1, "memo"), "interest_expense", held["interest_expense"],
                     held_amt(c, "interest_expense", held["interest_expense"])))
    cm_mtd = (total.mtd - cogs_pace.mtd - adv.mtd) / total.mtd if total.mtd else None
    cm_l7 = (total.l7 - cogs_pace.l7 - adv.l7) / total.l7 if total.l7 else None
    add(_row(S_("contribution_margin", "Contribution margin", "PROFIT", "pct1", None, 1, "ratio", "(Revenue - COGS - advertising) / revenue"), cm_mtd, cm_l7, None, None, None, None))
    need_ebitda = (ebitda.goal - ebitda.mtd) / c.remaining if ebitda.goal is not None and c.remaining > 0 else None
    add(_row(S_("required_daily_ebitda", "Required daily EBITDA, rest of month", "PROFIT", "money", None, 1, "memo"), None, None, None, None, None, need_ebitda))
    run = ebitda.mtd / c.elapsed if c.elapsed else None
    extra = None
    if need_ebitda is not None and run is not None and cm_mtd and cm_mtd > 0:
        extra = (need_ebitda - run) / cm_mtd
    add(_row(S_("required_extra_revenue", "Required additional daily revenue", "PROFIT", "money", None, 1, "memo", "Extra revenue per remaining day at the current contribution margin"),
             None, None, None, None, None, extra))

    add(amount_row(c, S_("nc_count", "New customers", "NEW CUSTOMERS (DTC)", "int", "up", 0), ncc))
    add(amount_row(c, S_("dtc_ad_spend", "DTC ad spend", "NEW CUSTOMERS (DTC)", "money", "down", 0, note="Meta + Google"), dtc_ad))
    add(amount_row(c, S_("nc_rev2", "DTC new-customer revenue", "NEW CUSTOMERS (DTC)", "money", "up", 0), nc))
    add(rr(S_("nc_cpa2", "NC CPA", "NEW CUSTOMERS (DTC)", "money2", "down", 0, "ratio"), dtc_ad, ncc, "dtc_ad", "ncc", FEEDS_NC_ROAS))
    add(ratio_row(c, S_("nc_aov", "NC AOV", "NEW CUSTOMERS (DTC)", "money2", "up", 0, "ratio", "New-customer revenue / new customers"), nc, ncc))
    add(rr(S_("nc_roas2", "NC ROAS", "NEW CUSTOMERS (DTC)", "x", "up", 0, "ratio"), nc, dtc_ad, "nc", "dtc_ad", FEEDS_NC_ROAS))

    co_rev = Amt(nc.mtd + c.mtd["a_nc_rev"], nc.l7 + c.l7["a_nc_rev"] / c.levers.last_days, None)
    co_cus = Amt(ncc.mtd + c.mtd["a_nc_orders"], ncc.l7 + c.l7["a_nc_orders"] / c.levers.last_days, None)
    co_adv = Amt(adv.mtd, adv.l7, None)
    add(_proj_only(c, S_("co_nc_rev", "Company new-customer revenue", "COMPANY-WIDE (DTC + AMAZON)", "money", None, 0), co_rev))
    add(_proj_only(c, S_("co_nc_count", "Company new customers", "COMPANY-WIDE (DTC + AMAZON)", "int", None, 0), co_cus))
    add(rr(S_("co_nc_cpa", "Company NC CPA", "COMPANY-WIDE (DTC + AMAZON)", "money2", None, 0, "ratio", "All advertising / company new customers"), co_adv, co_cus, "co_adv", "co_cus", FEEDS_COMPANY))
    add(rr(S_("co_nc_aov", "Company NC AOV", "COMPANY-WIDE (DTC + AMAZON)", "money2", None, 0, "ratio"), co_rev, co_cus, "co_rev", "co_cus", ("orders", "amazon")))
    add(rr(S_("co_nc_roas", "Company NC ROAS", "COMPANY-WIDE (DTC + AMAZON)", "x", None, 0, "ratio"), co_rev, co_adv, "co_rev", "co_adv", FEEDS_COMPANY))
    return rows


def _proj_only(c: Ctx, spec: Spec, a: Amt) -> dict:
    return _row(spec, a.mtd, a.l7, None, a.mtd / c.elapsed * c.dim if c.elapsed else None, None, None, c.levers)


# ---------------------------------------------------------------------------------------------------------------- payback

def fin_payback(aov: float | None, cac: float | None, product_cost_pct: float, fulfillment: float, curve: list[float], horizon: int = 36,
                loaded_rate: float | None = None) -> dict:
    """The financing module's payback, so Pacing and Cash & debt show the same numbers: on product margin (product cost share and fulfillment per order, the
    sheet's Payback tab), or after all variable costs when `loaded_rate` (variable cost as a share of order value) is given. months is None past the horizon."""
    if not aov or aov <= 0 or cac is None or cac < 0 or not curve:
        return {"first_order_margin": None, "months": None, "label": "n/a"}
    p = fin_calc.payback(aov, cac, product_cost_pct, fulfillment, curve, horizon, fully_loaded=loaded_rate is not None, loaded_rate=loaded_rate)
    return {"first_order_margin": p.cm_first, "months": p.months, "label": str(p.months) if p.months is not None else f"{horizon}+"}


def payback_months(aov: float | None, cac: float | None, product_cost_pct: float, fulfillment: float, curve: list[float], horizon: int = 36) -> dict:
    """Payback on product margin: first-order margin = aov x (1 - product cost share) - fulfillment per order."""
    return fin_payback(aov, cac, product_cost_pct, fulfillment, curve, horizon)


def loaded_rate(book: TargetBook | None, scn_params: dict | None) -> dict:
    """Variable cost per order as a share of order value from the P&L's own rates, as the financing module reads it (`financing.payback.loaded_*` levers)."""
    if book is None or book.pnl is None:
        return {"rate": None, "missing": ["pnl"], "parts": [], "source": None}
    return fin_model.loaded_rate_info(fin_params.effective(scn_params), book.pnl)


def payback_params(scn_params: dict | None) -> tuple[float, float, int]:
    """Payback box inputs of the scenario: product cost share, fulfillment per order, horizon in months (levers; defaults are the sheet's Payback cells)."""
    L = lv.parse(scn_params)
    return L.product_cost_pct, L.fulfillment_per_order, L.payback_horizon


def payback_status(diff: int | None, L: Levers) -> str:
    """Payback months against the goal: on pace at or under it, behind up to `payback_bad_months` over, well behind beyond."""
    if diff is None:
        return NONE
    return GOOD if diff <= 0 else WARN if diff < L.payback_bad_months else BAD


def payback_box(rows: list[dict], cohorts: Any, scn_params: dict | None, book: TargetBook | None = None) -> dict | None:
    """Payback two ways: on product margin (product cost and fulfillment only, the sheet's Payback tab) and after all variable costs (every rate-type cost line of the plan)."""
    by = {r["key"]: r for r in rows}
    aov, cpa = by.get("nc_aov"), by.get("nc_cpa2")
    if aov is None or cpa is None:
        return None
    pc, ful, hz = payback_params(scn_params)
    L = lv.parse(scn_params)
    live = list(getattr(cohorts, "curve_live", None) or [])
    goal = list(getattr(cohorts, "curve_goal", None) or [])
    if not live and not goal:
        return {"available": False, "reason": "The cohort curve is not available."}
    now = payback_months(aov["mtd"], cpa["mtd"], pc, ful, live or goal, hz)
    plan = payback_months(aov["goal"], cpa["goal"], pc, ful, goal or live, hz)
    diff = None if now["months"] is None or plan["months"] is None else now["months"] - plan["months"]
    out = {"available": True, "product_cost_pct": pc, "fulfillment_per_order": ful, "horizon_months": hz,
           "aov": {"mtd": aov["mtd"], "goal": aov["goal"]}, "cpa": {"mtd": cpa["mtd"], "goal": cpa["goal"]},
           "first_order_margin": {"mtd": now["first_order_margin"], "goal": plan["first_order_margin"]},
           "months": {"mtd": now["months"], "mtd_label": now["label"], "goal": plan["months"], "goal_label": plan["label"], "diff": diff, "status": payback_status(diff, L)},
           "note": "Month-to-date AOV and CPA on the live curve versus the plan's AOV and CPA on the goal curve."}
    info = loaded_rate(book, scn_params)
    if info["rate"] is not None:
        lnow = fin_payback(aov["mtd"], cpa["mtd"], pc, ful, live or goal, hz, info["rate"])
        lplan = fin_payback(aov["goal"], cpa["goal"], pc, ful, goal or live, hz, info["rate"])
        ldiff = None if lnow["months"] is None or lplan["months"] is None else lnow["months"] - lplan["months"]
        out["loaded"] = {"variable_cost_rate": info["rate"], "source": info["source"], "parts": info["parts"], "window": info["months"],
                         "first_order_margin": {"mtd": lnow["first_order_margin"], "goal": lplan["first_order_margin"]},
                         "months": {"mtd": lnow["months"], "mtd_label": lnow["label"], "goal": lplan["months"], "goal_label": lplan["label"], "diff": ldiff,
                                    "status": payback_status(ldiff, L)}}
    else:
        out["loaded_unavailable"] = "The P&L lines for the variable costs are missing: " + ", ".join(info["missing"] or ["no rate"]) + "."
    return out


# ---------------------------------------------------------------------------------------------------------------- intraday

def intraday_projection(hourly: list[float], spent: float, hours: float) -> dict:
    """Projected end-of-day Meta spend: spend so far / share of a typical day's spend already gone by `hours` (0-24, Pacific)."""
    total = float(sum(hourly))
    if len(hourly) != 24 or total <= 0:
        return {"share": None, "projected_eod": None, "to_go": None, "reason": "The hourly spend curve is not loaded."}
    hours = max(0.0, min(24.0, hours))
    f = min(int(hours), 23)
    cum = sum(hourly[:f]) / total
    share = cum + hourly[f] / total * (hours - f)
    if share <= 0:
        return {"share": 0.0, "projected_eod": None, "to_go": None, "reason": "Too early in the day to project."}
    eod = spent / share
    return {"share": share, "projected_eod": eod, "to_go": eod - spent}


# ---------------------------------------------------------------------------------------------------------------- orchestration

def month_context(fr: Frame, month: date, today: date, book: TargetBook) -> Ctx:
    L = book.levers
    thr = dthru(today, L.data_lag_days)
    elapsed = dels(month, today, L.data_lag_days)
    dim = days_in_month(month)
    p = Period("month", month.strftime("%Y-%m"), month, month_end(month), min(month_end(month), thr) if elapsed else month - timedelta(days=1), elapsed, dim, elapsed < dim)
    mtd = aggregate(fr, p) if elapsed else aggregate(fr, Period("month", "", month, month_end(month), month - timedelta(days=1), 0, dim, True))
    # the recent window: the last `last_days` full days ending at the last complete day (may start in the previous month)
    l7: dict = defaultdict(float)
    for k in range(L.last_days):
        d = thr - timedelta(days=k)
        row = fr.days.get(d)
        if row:
            for key, v in row.items():
                l7[key] += v
    return Ctx(month, book, mtd, l7, elapsed, dim, elapsed / dim if dim else 0.0, L, fr, thr)


def month_state(month: date, actual_through: date | None, elapsed: int, dim: int) -> str:
    """books: the books (QuickBooks) hold the month; feeds: the month is complete in the daily feeds but not in the books; projected: the month is still running or ahead."""
    if actual_through is not None and month <= actual_through:
        return "books"
    return "feeds" if elapsed >= dim else "projected"


def cpa_context(c: Ctx, today: date, rows_by_key: dict, ref: Any = None) -> dict | None:
    """Realized cost per new customer over the last `cpa_window_days` days beside the month's, for the month that holds those days.

    The number is the Spend plan page's: it comes from `drivers.reference.load_reference` (a feed with fewer than window-2 days, or a result outside the sanity range,
    is not offered; the reason says why). Without a reference nothing is shown, so this figure is never unguarded."""
    L = c.levers
    thr = dthru(today, L.data_lag_days)
    if ref is None or month_start(thr) != c.month or not c.elapsed:
        return None
    label = f"Last {L.cpa_window_days} days"
    w = getattr(ref, "cpa_window", None)
    if not w:
        return {"label": label, "value": None, "days": 0, "pacing": None, "status": NONE, "unavailable": (getattr(ref, "unavailable", {}) or {}).get("cpa") or "The feeds do not cover the window"}
    value = w["cpa"]
    goal = rows_by_key.get("nc_cpa", {}).get("goal")
    return {"label": label, "days": w["days"], "from": w["from"], "to": w["to"], "value": value, "pacing": (value / goal) if goal else None,
            "status": _status(value / goal, "down", L) if goal else NONE}


def aov_context(c: Ctx, today: date, rows_by_key: dict, ref: Any = None) -> dict | None:
    """Realized new-customer AOV over the last `cpa_window_days` days beside the month's: the Spend plan page's number (`ref.aov_window`), same window and guards as the CPA one."""
    L = c.levers
    thr = dthru(today, L.data_lag_days)
    if ref is None or month_start(thr) != c.month or not c.elapsed:
        return None
    label = f"Last {L.cpa_window_days} days"
    w = getattr(ref, "aov_window", None)
    if not w:
        return {"label": label, "value": None, "days": 0, "pacing": None, "status": NONE, "unavailable": (getattr(ref, "unavailable", {}) or {}).get("aov") or "The feeds do not cover the window"}
    value = w["aov"]
    goal = rows_by_key.get("dtc_nc_aov", {}).get("goal")
    return {"label": label, "days": w["days"], "from": w["from"], "to": w["to"], "value": value, "pacing": (value / goal) if goal else None,
            "status": _status(value / goal, "up", L) if goal else NONE}


def pacing_month(fr: Frame, month: date, today: date, book: TargetBook, cohorts: Any = None, scn_params: dict | None = None,
                 actual_through: date | None = None, cpa_ref: Any = None) -> dict:
    c = month_context(fr, month, today, book)
    L = book.levers
    rows = build_rows(c) if c.elapsed else []
    by = {r["key"]: r for r in rows}
    ctx28 = cpa_context(c, today, by, cpa_ref) if rows else None
    if ctx28:
        for k in ("nc_cpa", "nc_cpa2"):
            if k in by:
                by[k]["context"] = ctx28
    aov28 = aov_context(c, today, by, cpa_ref) if rows else None
    if aov28 and "dtc_nc_aov" in by:
        by["dtc_nc_aov"]["context"] = aov28
    tl = tldr(by) if rows else []
    return {"month": month.isoformat(), "state": month_state(month, actual_through, c.elapsed, c.dim), "as_of": today.isoformat(),
            "data_through": dthru(today, L.data_lag_days).isoformat(), "days_in_month": c.dim,
            "days_elapsed": c.elapsed, "days_remaining": c.remaining, "share_elapsed": c.frac, "early": 0 < c.elapsed < L.early_days,
            "rows": rows, "tldr": tl, "payback": payback_box(rows, cohorts, scn_params, book) if rows else None,
            "missing_goal_rows": book.missing_rows()}


def _pct_text(p: float | None) -> str:
    return "n/a" if p is None else f"{p * 100:.0f}%"


def tldr(by: dict[str, dict]) -> list[dict]:
    """Three to five headline numbers for the page header."""
    out = []
    for key, label in (("total_rev", "Revenue"), ("noi", "NOI"), ("nc_roas", "NC ROAS"), ("advertising", "Ad spend"), ("nc_cpa", "NC CPA")):
        r = by.get(key)
        if r is None:
            continue
        out.append({"key": key, "label": label, "pacing": r["pacing"], "status": r["status"], "projection": r["projection"], "goal": r["goal"], "fmt": r["fmt"]})
    return out


def tldr_sentence(tl: list[dict]) -> str:
    parts = []
    names = {"total_rev": "Revenue tracking", "noi": "NOI", "nc_roas": "NC ROAS", "advertising": "Ad spend", "nc_cpa": "NC CPA"}
    for t in tl:
        if t["pacing"] is not None:
            parts.append(f"{names.get(t['key'], t['label'])} {_pct_text(t['pacing'])}")
    return "; ".join(parts) + (" of goal" if parts else "")


# ---------------------------------------------------------------------------------------------------------------- month snapshot

# Month Snapshot rows: (key, label, group, snapshot key in the month pacing table, direction). The snapshot is the month pacing table for the chosen month,
# so the page states one number per metric: the sheet's snapshot took EBITDA and NOI from a different estimate than its pacing tab.
SNAPSHOT_ROWS = (
    ("total_rev", "Total revenue", "REVENUE", "total_rev", "money", "up"),
    ("dtc_rev", "DTC revenue", "REVENUE", "dtc_rev", "money", "up"),
    ("nc_rev", "NC revenue", "REVENUE", "nc_rev", "money", "up"),
    ("repeat_rev", "Repeat revenue", "REVENUE", "repeat_rev", "money", "up"),
    ("amazon_rev", "Amazon revenue", "REVENUE", "amazon_rev", "money", "up"),
    ("nc_orders", "NC orders", "NEW-CUSTOMER ACQUISITION (DTC)", "nc_count", "int", "up"),
    ("dtc_ad_spend", "DTC ad spend", "NEW-CUSTOMER ACQUISITION (DTC)", "dtc_ad_spend", "money", "down"),
    ("nc_cpa", "NC CPA", "NEW-CUSTOMER ACQUISITION (DTC)", "nc_cpa2", "money2", "down"),
    ("nc_aov", "NC AOV", "NEW-CUSTOMER ACQUISITION (DTC)", "nc_aov", "money2", "up"),
    ("nc_roas", "NC ROAS", "NEW-CUSTOMER ACQUISITION (DTC)", "nc_roas2", "x", "up"),
    ("total_spend", "Total ad spend", "ADVERTISING", "advertising", "money", "down"),
    ("meta", "Meta", "ADVERTISING", "ad_meta", "money", "down"),
    ("google", "Google", "ADVERTISING", "ad_google", "money", "down"),
    ("amazon_ads", "Amazon ads", "ADVERTISING", "ad_amazon", "money", "down"),
    ("ebitda", "EBITDA", "PROFIT", "ebitda", "money", "up"),
    ("noi", "NOI", "PROFIT", "noi", "money", "up"),
)


def snapshot_month(fr: Frame, month: date, today: date, book: TargetBook, cohorts: Any = None, scn_params: dict | None = None,
                   actual_through: date | None = None) -> dict:
    """Month Snapshot: Actual / Projected* / Target / Diff / Diff % for any month. A running month projects at its run-rate; a closed month is its own projection."""
    L = book.levers
    elapsed = dels(month, today, L.data_lag_days)
    dim = days_in_month(month)
    partial = 0 < elapsed < dim
    by: dict[str, dict] = {}
    if elapsed:
        by = {r["key"]: r for r in build_rows(month_context(fr, month, today, book))}
    out = []
    for key, label, group, src, fmt, direction in SNAPSHOT_ROWS:
        r = by.get(src)
        actual = None if r is None else r["mtd"]
        projected = None if r is None else r["projection"]
        target = None if r is None else r["goal"]
        diff = None if projected is None or target is None else projected - target
        diff_pct = None if diff is None or not target else projected / target - 1
        out.append({"key": key, "label": label, "group": group, "fmt": fmt, "direction": direction, "actual": actual, "projected": projected, "target": target,
                    "diff": diff, "diff_pct": diff_pct, "status": _status(None if diff_pct is None else 1 + diff_pct, direction, L)})
    vals = {r["key"]: r for r in out}
    pc, ful, hz = payback_params(scn_params)
    pb = None
    if elapsed:
        live = list(getattr(cohorts, "curve_live", None) or [])
        goal_curve = list(getattr(cohorts, "curve_goal", None) or [])
        if live or goal_curve:
            now = payback_months(vals["nc_aov"]["actual"], vals["nc_cpa"]["actual"], pc, ful, live or goal_curve, hz)
            plan = payback_months(vals["nc_aov"]["target"], vals["nc_cpa"]["target"], pc, ful, goal_curve or live, hz)
            pb = {"first_order_margin": {"actual": now["first_order_margin"], "target": plan["first_order_margin"]},
                  "months": {"actual": now["months"], "actual_label": now["label"], "target": plan["months"], "target_label": plan["label"]}}
            info = loaded_rate(book, scn_params)
            if info["rate"] is not None:
                ln = fin_payback(vals["nc_aov"]["actual"], vals["nc_cpa"]["actual"], pc, ful, live or goal_curve, hz, info["rate"])
                lp = fin_payback(vals["nc_aov"]["target"], vals["nc_cpa"]["target"], pc, ful, goal_curve or live, hz, info["rate"])
                pb["loaded"] = {"variable_cost_rate": info["rate"], "first_order_margin": {"actual": ln["first_order_margin"], "target": lp["first_order_margin"]},
                                "months": {"actual": ln["months"], "actual_label": ln["label"], "target": lp["months"], "target_label": lp["label"]}}
    return {"month": month.isoformat(), "state": month_state(month, actual_through, elapsed, dim), "partial": partial, "days_elapsed": elapsed, "days_in_month": dim, "scale": (dim / elapsed) if partial else 1.0,
            "rows": out, "payback": pb,
            "status_text": ("Month to date: %d of %d days" % (elapsed, dim)) if partial else ("Closed month" if elapsed else "No data for this month yet")}
