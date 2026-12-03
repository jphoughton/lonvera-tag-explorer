"""New-customer conversion (/nc-conversion, GET /api/nc-conversion): one funnel table, rows = steps with their source, columns = days, weeks or months.

Anchor = actual new customers: first Shopify order ever (table shopify_orders), real sales only; checkout = where the order came from. Spend = Upstack's Meta feed
(upstack_channel_daily), with Meta's own spend beside it. Unique outbound clicks = Meta. Upstack steps, Checkout Champ and Shopify-session counts = nc_funnel_values.
A cell is a count over exactly the column's days; a source that stops earlier shows its last day on the cell, and ratios against additive anchors (spend, orders) use the same days.
A count that is missing is a dash. See docs/NC_CONVERSION.md.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from etl.funnel_daily import classify_product

from .queries import ApiError

PT = ZoneInfo("America/Los_Angeles")
GRAINS = ("day", "week", "month")
FIRST_DAY = dt.date(2026, 9, 1)                  # earliest day with every source (orders keep 120 days; Checkout Champ and Shopify counts were loaded from here)
FIRST_WEEK = dt.date(2026, 10, 5)
PRODUCTS = (("all", "All products"), ("beef-liver", "Beef Liver"), ("vita-bull", "Vital Bull"), ("boneflex", "Boneflex"))
CHECKOUTS = (("all", "Both checkouts"), ("champ", "Checkout Champ"), ("shopify", "Shopify checkout"))
CLICK_PRODUCT = {"beef-liver": "Beef Liver", "vita-bull": "VitaBull", "boneflex": "Boneflex"}
SLUG_OF = {"BeefLiver": "beef-liver", "VitaBull": "vita-bull", "Boneflex": "boneflex"}
CHAMP_SOURCE, WEB_SOURCES = "322223865857", ("web", "3890849")
COVERAGE_DROP, COVERAGE_MIN_ORDERS = 0.10, 20
VB_PATH_SHARED_BEFORE = dt.date(2026, 9, 22)      # until about Sep 21 Beef Liver used /vb/checkout: Upstack's address-based checkout rows cannot separate the two products

# key, stage, checkout the row belongs to ('all' rows show in every view), source, label, base row key for "% of previous" (None: no ratio), what the % is of, cost per
ROWS = (
    ("spend", "Ad spend", "all", "Upstack", "Meta ad spend", None, "", False),
    ("spend_meta", "Ad spend", "all", "Meta", "Meta ad spend", None, "", False),
    ("clicks", "Clicks", "all", "Meta", "Unique outbound clicks", None, "", True),
    ("visitors", "Visitors", "all", "Upstack", "People who viewed a page", None, "", True),
    ("reached", "Checkout reached", "all", "Upstack", "Either checkout", "visitors", "of visitors", True),
    ("reached_champ", "Checkout reached", "champ", "Upstack", "Checkout Champ page", "visitors", "of visitors", True),
    ("reached_champ_own", "Checkout reached", "champ", "Checkout Champ", "Checkout page sessions (IP + browser)", None, "", True),
    ("reached_shop", "Checkout reached", "shopify", "Upstack", "Shopify checkout page", "visitors", "of visitors", True),
    ("reached_shop_own", "Checkout reached", "shopify", "Shopify", "Sessions that reached checkout", None, "", True),
    ("contact", "Contact entered", "champ", "Checkout Champ", "New order record created (read as contact entered)", "reached_champ", "of Upstack Champ reached *", True),
    ("contact_shop", "Contact entered", "shopify", None, "Not recorded as its own step", None, "", False),
    ("address", "Address entered", "champ", "Checkout Champ", "City stored", "contact", "of order records", True),
    ("zip", "ZIP entered", "champ", "Checkout Champ", "ZIP stored", "address", "of city stored", True),
    ("shipping_champ", "Shipping info", "champ", "Upstack", "Checkout Champ shipping event", "reached_champ", "of Upstack Champ reached", True),
    ("shipping_shop", "Shipping info", "shopify", "Upstack", "Shopify shipping event (undercounts)", "reached_shop", "of Upstack Shopify reached", True),
    ("payment_champ", "Payment added", "champ", None, "Not recorded (the event fires when the page loads)", None, "", False),
    ("payment_shop", "Payment added", "shopify", "Upstack", "Shopify payment event (undercounts)", "shipping_shop", "of shipping event", True),
    ("click", "Pay clicked / card typed", "all", None, "Not recorded on either checkout", None, "", False),
    ("attempted", "Charge tried", "champ", "Checkout Champ", "Card or PayPal charge tried", "zip", "of ZIP stored", True),
    ("attempted_shop", "Charge tried", "shopify", None, "Not available (Shopify declines not loaded)", None, "", False),
    ("approved", "Approved", "champ", "Checkout Champ", "Charge approved", "attempted", "of tried", True),
    ("completed_shop", "Approved", "shopify", "Shopify", "Sessions that completed checkout (all customers)", "reached_shop_own", "of Shopify sessions reached", True),
    ("purchase", "New-customer purchase", "all", "Orders", "Actual new customers (first Shopify order)", "reached", "of Upstack reached *", True),
    ("purchase_upstack", "New-customer purchase", "all", "Upstack", "Upstack new customers", "reached", "of Upstack reached", True),
    ("purchase_champ", "New-customer purchase", "champ", "Orders", "Actual, from Checkout Champ", "reached_champ", "of Upstack Champ reached *", True),
    ("purchase_champ_upstack", "New-customer purchase", "champ", "Upstack", "Upstack, from Checkout Champ", "reached_champ", "of Upstack Champ reached", True),
    ("purchase_shop", "New-customer purchase", "shopify", "Orders", "Actual, from Shopify checkout", "reached_shop", "of Upstack Shopify reached *", True),
    ("purchase_shop_upstack", "New-customer purchase", "shopify", "Upstack", "Upstack, from Shopify checkout", "reached_shop", "of Upstack Shopify reached", True),
    ("upsell_tried", "Upsell", "champ", "Checkout Champ", "Upsell charge tried", "approved", "of approved", True),
    ("upsell", "Upsell", "champ", "Checkout Champ", "Upsell approved", "upsell_tried", "of upsell tried", True),
    ("upsell_shop", "Upsell", "shopify", None, "Not recorded", None, "", False),
    ("cpa", "CPA", "all", "Orders", "Upstack Meta spend / actual new customers", None, "", False),
)
STORED = {  # row key -> (source, checkout, step) in nc_funnel_values (period rows)
    "visitors": ("upstack", "all", "visitors"), "reached": ("upstack", "all", "reached"), "reached_champ": ("upstack", "champ", "reached"),
    "reached_champ_own": ("champ", "champ", "reached"), "reached_shop": ("upstack", "shopify", "reached"), "contact": ("champ", "champ", "contact"),
    "address": ("champ", "champ", "address"), "zip": ("champ", "champ", "zip"), "shipping_champ": ("upstack", "champ", "shipping"),
    "shipping_shop": ("upstack", "shopify", "shipping"), "payment_shop": ("upstack", "shopify", "payment"), "attempted": ("champ", "champ", "attempted"),
    "approved": ("champ", "champ", "approved"), "upsell_tried": ("champ", "champ", "upsell_tried"), "upsell": ("champ", "champ", "upsell"),
}
DAILY = {  # row key -> additive daily series
    "spend": "spend", "spend_meta": "spend_meta", "purchase": "nc_all", "purchase_champ": "nc_champ", "purchase_shop": "nc_shopify",
    "purchase_upstack": "up_all", "purchase_champ_upstack": "up_champ", "purchase_shop_upstack": "up_shopify",
    "reached_shop_own": "shop_reached", "completed_shop": "shop_completed",
}
COVERAGE = (  # label, source value row, actual orders row
    ("Upstack, both checkouts", "purchase_upstack", "purchase", "all"),
    ("Upstack, Checkout Champ", "purchase_champ_upstack", "purchase_champ", "champ"),
    ("Checkout Champ approved, against Checkout Champ orders", "approved", "purchase_champ", "champ"),
    ("Upstack, Shopify checkout", "purchase_shop_upstack", "purchase_shop", "shopify"),
    ("Shopify completed sessions (includes returning), against Shopify orders", "completed_shop", "purchase_shop", "shopify"),
)


def periods(grain: str, until: dt.date) -> list[tuple[dt.date, dt.date]]:
    """The columns of a grain, oldest first, each (first day, last day it can hold). The last one may be partial."""
    if grain == "day":
        return [(d, d) for d in (until - dt.timedelta(days=i) for i in range(13, -1, -1)) if d >= FIRST_DAY]
    out = []
    if grain == "week":
        a = max(FIRST_WEEK, until - dt.timedelta(days=until.weekday() + 49))
        while a <= until:
            out.append((a, min(until, a + dt.timedelta(days=6))))
            a += dt.timedelta(days=7)
        return out
    a = FIRST_DAY
    while a <= until:
        nxt = (a + dt.timedelta(days=32)).replace(day=1)
        out.append((a, min(until, nxt - dt.timedelta(days=1))))
        a = nxt
    return out


def total(series: dict, a: dt.date, b: dt.date):
    """Sum of a daily series over a..b, None unless every day is there (NULL is not zero)."""
    got = [series.get(a + dt.timedelta(days=i)) for i in range((b - a).days + 1)]
    return None if not got or any(v is None for v in got) else sum(got)


def _filled(rows, lo: dt.date, hi: dt.date | None) -> dict:
    """{day: value} from (day, value) rows; days inside lo..hi without a row are real zeros (an order table with no order that day)."""
    out = {d: float(v) for d, v in rows}
    if hi:
        d = lo
        while d <= hi:
            out.setdefault(d, 0.0)
            d += dt.timedelta(days=1)
    return out


def daily_series(conn, product: str, until: dt.date) -> dict:
    s = {}
    spend, loaded = {}, set()
    for r in conn.execute("SELECT day, campaign_name, spend FROM upstack_channel_daily WHERE day BETWEEN %s AND %s", (FIRST_DAY, until)).fetchall():
        loaded.add(r["day"])
        if product == "all" or classify_product(r["campaign_name"]) == product:
            spend[r["day"]] = spend.get(r["day"], 0.0) + float(r["spend"] or 0)
    s["spend"] = {d: spend.get(d, 0.0) for d in loaded}
    if product == "all":
        got = conn.execute("SELECT day, sum(spend) AS v FROM funnel_daily WHERE day BETWEEN %s AND %s GROUP BY day", (FIRST_DAY, until)).fetchall()
    else:
        got = conn.execute("SELECT day, sum(spend) AS v FROM funnel_product_daily WHERE product = %s AND day BETWEEN %s AND %s GROUP BY day", (product, FIRST_DAY, until)).fetchall()
    s["spend_meta"] = {r["day"]: float(r["v"]) for r in got}
    # actual new customers: complete through the day before the last load of the order table
    last = conn.execute("SELECT max(loaded_at) AS at FROM shopify_orders").fetchone()["at"]
    through = min(until, last.astimezone(PT).date() - dt.timedelta(days=1)) if last else None
    orders = conn.execute(
        """SELECT o.order_date AS day, o.source_name,
                  (SELECT l.product FROM shopify_order_lines l WHERE l.order_id = o.order_id AND l.product <> 'Other' ORDER BY l.line_net DESC NULLS LAST, l.line_no LIMIT 1) AS product
           FROM shopify_orders o
           WHERE o.is_new_customer AND NOT o.is_test AND NOT o.is_cancelled AND NOT o.is_rebill AND NOT o.is_trybe_gift AND o.total_price > 0 AND o.order_date BETWEEN %s AND %s""",
        (FIRST_DAY, through or FIRST_DAY)).fetchall()
    counts = {"all": {}, "champ": {}, "shopify": {}}
    for r in orders:
        if product != "all" and SLUG_OF.get(r["product"]) != product:
            continue
        keys = ["all"] + (["champ"] if r["source_name"] == CHAMP_SOURCE else ["shopify"] if r["source_name"] in WEB_SOURCES else [])
        for k in keys:
            counts[k][r["day"]] = counts[k].get(r["day"], 0) + 1
    for k, v in counts.items():
        s["nc_" + k] = _filled(v.items(), FIRST_DAY, through) if through else {}
    stored = conn.execute("SELECT period_start AS day, checkout, source, step, value, data_to FROM nc_funnel_values WHERE grain = 'day' AND product = 'all' AND (step = 'purchase' OR source = 'shopify')").fetchall()
    for c in ("all", "champ", "shopify"):
        days = {r["day"]: float(r["value"]) for r in stored if r["step"] == "purchase" and r["source"] == "upstack" and r["checkout"] == c}
        s["up_" + c] = days if product == "all" else {}
    for key, step in (("shop_reached", "reached"), ("shop_completed", "completed")):
        s[key] = {r["day"]: float(r["value"]) for r in stored if r["source"] == "shopify" and r["step"] == step} if product == "all" else {}
    # Upstack has no row for a day with no order of that checkout: a zero only inside the days the all-orders pull covers
    for c in ("champ", "shopify"):
        for d in s["up_all"]:
            s["up_" + c].setdefault(d, 0.0)
    return s


def clicks(conn, grain: str, product: str) -> dict:
    """{period start: (unique outbound clicks, last day)}; Meta de-duplicates per period, so the period's own row is read, never a sum of days."""
    if product == "all":
        got = conn.execute("SELECT period_start, period_end, unique_outbound_clicks AS v FROM proj_feed_meta_reach WHERE grain = %s", (grain,)).fetchall()
    else:
        got = conn.execute("SELECT period_start, period_end, unique_outbound_clicks AS v FROM proj_feed_product_reach WHERE grain = %s AND product = %s", (grain, CLICK_PRODUCT[product])).fetchall()
    return {r["period_start"]: (float(r["v"]), r["period_end"]) for r in got}


def _div(a, b):
    return a / b if a is not None and b else None


def column(a: dt.date, b: dt.date, series: dict, stored: dict, uniques: dict) -> dict:
    """{row key: {v, to, pct, cost}} for one period a..b."""
    cells = {}
    for key, *_ in ROWS:
        v, to = None, b
        if key in DAILY:
            data = series[DAILY[key]]
            v = total(data, a, b)
        elif key in STORED:
            got = stored.get((a,) + STORED[key])
            if got and a <= got[1] <= b:
                v, to = got
                if STORED[key][0] == "upstack" and to != b:
                    v, to = None, b                                      # an Upstack count of fewer days than the column: not this column
        elif key == "clicks":
            got = uniques.get(a)
            if got and got[1] == b:
                v = got[0]
        cells[key] = {"v": v, "to": to}
    spec = {r[0]: r for r in ROWS}
    for key, c in cells.items():
        _, _, _, _, _, base, _, costed = spec[key]
        c["pct"] = c["cost"] = None
        if c["v"] is None:
            continue
        if base:
            den = cells[base]["v"]
            if cells[base]["to"] != c["to"]:
                den = total(series[DAILY[base]], a, c["to"]) if base in DAILY else None
            c["pct"] = _div(c["v"], den)
        if costed and c["v"]:
            c["cost"] = _div(total(series["spend"], a, c["to"]), c["v"])
    cells["cpa"]["v"] = _div(cells["spend"]["v"], cells["purchase"]["v"])
    return cells


def coverage(cols: list[dict]) -> list[dict]:
    """Each source's count as a share of actual orders over the same days; flagged when it falls more than COVERAGE_DROP below the middle of the earlier columns shown."""
    out = []
    for label, src, anchor, checkout in COVERAGE:
        cells, earlier = [], []
        for c in cols:
            x = c["cells"][src]
            actual = c["cells"][anchor]["v"] if x["to"].__str__() == c["to"] else c["anchor_to"](anchor, x["to"])
            share = _div(x["v"], actual)
            flag = False
            if share is not None and actual >= COVERAGE_MIN_ORDERS:
                if len(earlier) >= 3:
                    mid = sorted(earlier)[len(earlier) // 2]
                    flag = share < mid - COVERAGE_DROP
                earlier.append(share)
            cells.append({"source": x["v"], "actual": actual, "share": share, "gap": None if x["v"] is None or actual is None else x["v"] - actual, "flag": flag,
                          "to": x["to"] if isinstance(x["to"], str) else x["to"].isoformat()})
        out.append({"label": label, "checkout": checkout, "cells": cells})
    return out


def payload(conn, args, today: dt.date | None = None) -> dict:
    grain, product, checkout = args.get("grain") or "week", args.get("product") or "all", args.get("checkout") or "all"
    if grain not in GRAINS or product not in dict(PRODUCTS) or checkout not in dict(CHECKOUTS):
        raise ApiError(400, "grain is day, week or month; product is all, beef-liver, vita-bull or boneflex; checkout is all, champ or shopify")
    until = (today or dt.datetime.now(PT).date()) - dt.timedelta(days=1)
    series = daily_series(conn, product, until)
    stored = {(r["period_start"], r["source"], r["checkout"], r["step"]): (float(r["value"]), r["data_to"]) for r in conn.execute(
        "SELECT period_start, source, checkout, step, value, data_to FROM nc_funnel_values WHERE grain = %s AND product = %s AND NOT (step = 'purchase' OR source = 'shopify')", (grain, product)).fetchall()}
    uniques = clicks(conn, grain, product)
    cols = []
    for a, b in periods(grain, until):
        full = a + dt.timedelta(days=6) if grain == "week" else (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1) if grain == "month" else a
        cells = column(a, b, series, stored, uniques)
        if product in ("beef-liver", "vita-bull") and a < VB_PATH_SHARED_BEFORE:
            for key, spec in ((r[0], r) for r in ROWS):
                if key in ("reached_champ", "shipping_champ"):
                    cells[key] = {"v": None, "to": b, "pct": None, "cost": None}
                elif spec[5] in ("reached_champ", "shipping_champ"):
                    cells[key]["pct"] = None
        cols.append({"from": a.isoformat(), "to": b.isoformat(), "partial": b < full, "cells": cells,
                     "anchor_to": lambda key, to, a=a: total(series[DAILY[key]], a, to)})
    cov = coverage(cols)
    rows = [{"key": k, "stage": stage, "checkout": ck, "source": src, "label": label, "pct_of": of} for k, stage, ck, src, label, _, of, _ in ROWS if checkout == "all" or ck in ("all", checkout)]
    if checkout != "all":
        rows = [r for r in rows if r["key"] not in ("reached", "purchase", "purchase_upstack", "cpa")]
        cov = [c for c in cov if c["checkout"] == checkout]
    for c in cols:
        del c["anchor_to"]
        for x in c["cells"].values():
            x["to"] = x["to"].isoformat() if isinstance(x["to"], dt.date) else x["to"]
    loaded = {r["source"]: (r["to"].isoformat(), r["at"].isoformat()) for r in conn.execute("SELECT source, max(data_to) AS to, max(loaded_at) AS at FROM nc_funnel_values GROUP BY source").fetchall()}
    return {"grain": grain, "product": product, "checkout": checkout, "products": PRODUCTS, "checkouts": CHECKOUTS, "until": until.isoformat(), "columns": cols, "rows": rows, "coverage": cov,
            "loaded": {k: {"through": v[0], "at": v[1]} for k, v in loaded.items()}}
