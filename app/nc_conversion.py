"""NC conversion (/nc-conversion, GET /api/nc-conversion): new-customer conversion by checkout, from Upstack ONLY (owner's instruction, 2026-12-03).

Every number is read from nc_funnel_values rows with source 'upstack' (written by etl.nc_funnel). No Shopify, Checkout Champ or Meta API data is read here.
Conversion rate = Upstack new customers / Upstack people who reached that checkout. CPA = Upstack's Meta spend / Upstack new customers. A missing count is a dash. See docs/NC_CONVERSION.md.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from .queries import ApiError

PT = ZoneInfo("America/Los_Angeles")
GRAINS = ("day", "week", "month")
FIRST_DAY = dt.date(2026, 9, 1)
FIRST_WEEK = dt.date(2026, 10, 5)
PRODUCTS = (("all", "All products"), ("beef-liver", "Beef Liver"), ("vita-bull", "Vital Bull"), ("boneflex", "Boneflex"))
CHECKOUTS = (("all", "Both checkouts"), ("champ", "Checkout Champ"), ("shopify", "Shopify checkout"))
CK = (("all", "Both checkouts"), ("champ", "Checkout Champ"), ("shopify", "Shopify checkout"))

# key, stage, checkout the row belongs to, label, note under the label
ROWS = tuple([("rate_" + c, "Conversion rate", c, name, "New customers / people who reached checkout") for c, name in CK]
             + [("spend", "Ad spend and traffic", "all", "Meta ad spend", ""),
                ("clicks", "Ad spend and traffic", "all", "Meta outbound clicks", "Clicks, not unique people"),
                ("visitors", "Ad spend and traffic", "all", "Visitors", "People who viewed a page")]
             + [("reached_" + c, "Checkout reached", c, name, "People who viewed a checkout page") for c, name in CK]
             + [("shipping_champ", "Shipping event", "champ", "Checkout Champ", "People"),
                ("shipping_shopify", "Shipping event", "shopify", "Shopify checkout", "People. Undercounts"),
                ("payment_shopify", "Payment event", "shopify", "Shopify checkout", "People. Undercounts")]
             + [("purchase_" + c, "New customers", c, name, "Upstack new customers") for c, name in CK]
             + [("cpa", "CPA", "all", "CPA", "Meta ad spend / new customers")])
KIND = {"spend": "money", "cpa": "money", "rate_all": "rate", "rate_champ": "rate", "rate_shopify": "rate"}
# a product view: Upstack cannot split orders by product, and Shopify checkout addresses do not name it
PRODUCT_ROWS = ("rate_champ", "spend", "clicks", "visitors", "reached_champ", "shipping_champ", "purchase_champ")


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


def _div(a, b):
    return a / b if a is not None and b else None


def daily_series(conn, product: str) -> dict:
    """The additive day series: spend (dollars), clicks and, for all products, new customers by checkout."""
    got = conn.execute("SELECT period_start AS day, product, checkout, step, value FROM nc_funnel_values WHERE source = 'upstack' AND grain = 'day' AND step IN ('spend_cents', 'clicks', 'purchase')").fetchall()
    s = {k: {} for k in ("spend", "clicks", "purchase_all", "purchase_champ", "purchase_shopify")}
    for r in got:
        if r["step"] == "purchase":
            if r["product"] == "all":
                s["purchase_" + r["checkout"]][r["day"]] = r["value"]
        elif r["product"] == product:
            s["spend" if r["step"] == "spend_cents" else "clicks"][r["day"]] = r["value"] / 100 if r["step"] == "spend_cents" else r["value"]
    for c in ("champ", "shopify"):                       # Upstack has no row for a day with no order of that checkout: zero only inside the days the all-orders pull covers
        for d in s["purchase_all"]:
            s["purchase_" + c].setdefault(d, 0)
    return s


def column(a: dt.date, b: dt.date, product: str, series: dict, stored: dict) -> dict:
    """{row key: value or None} for the days a..b. `stored`: {(period start, checkout, step): (value, last day)}; a count of other days is not this column."""
    def people(checkout: str, step: str):
        got = stored.get((a, checkout, step))
        return got[0] if got and got[1] == b else None

    v = {"spend": total(series["spend"], a, b), "clicks": total(series["clicks"], a, b), "visitors": people("all", "visitors")}
    for c, _ in CK:
        v["reached_" + c] = people(c, "reached")
        v["shipping_" + c] = people(c, "shipping")
        v["payment_" + c] = people(c, "payment")
        v["purchase_" + c] = total(series["purchase_" + c], a, b) if product == "all" else people(c, "purchase_tied")
        v["rate_" + c] = _div(v["purchase_" + c], v["reached_" + c])
    v["cpa"] = _div(v["spend"], v["purchase_all"]) if product == "all" else None
    return v


def payload(conn, args, today: dt.date | None = None) -> dict:
    grain, product, checkout = args.get("grain") or "week", args.get("product") or "all", args.get("checkout") or "all"
    if grain not in GRAINS or product not in dict(PRODUCTS) or checkout not in dict(CHECKOUTS):
        raise ApiError(400, "grain is day, week or month; product is all, beef-liver, vita-bull or boneflex; checkout is all, champ or shopify")
    today = today or dt.datetime.now(PT).date()
    got = conn.execute("SELECT max(data_to) AS to FROM nc_funnel_values WHERE source = 'upstack' AND grain = %s AND step = 'reached'", (grain,)).fetchone()["to"]
    until = min(got, today) if got else today - dt.timedelta(days=1)
    series = daily_series(conn, product)
    stored = {(r["period_start"], r["checkout"], r["step"]): (r["value"], r["data_to"]) for r in conn.execute(
        "SELECT period_start, checkout, step, value, data_to FROM nc_funnel_values WHERE source = 'upstack' AND grain = %s AND product = %s AND step IN ('visitors', 'reached', 'shipping', 'payment', 'purchase_tied')",
        (grain, product)).fetchall()}
    cols = []
    for a, b in periods(grain, until):
        full = a + dt.timedelta(days=6) if grain == "week" else (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1) if grain == "month" else a
        cols.append({"from": a.isoformat(), "to": b.isoformat(), "partial": b < full or b >= today, "today": b >= today, "cells": column(a, b, product, series, stored)})
    rows = [{"key": k, "stage": stage, "checkout": ck, "label": label, "note": note, "kind": KIND.get(k, "count")} for k, stage, ck, label, note in ROWS
            if (product == "all" or k in PRODUCT_ROWS) and (checkout == "all" or ck == checkout or k in ("spend", "clicks", "visitors"))]
    at = conn.execute("SELECT max(loaded_at) AS at FROM nc_funnel_values WHERE source = 'upstack' AND grain = %s AND step = 'reached' AND data_to = %s", (grain, until)).fetchone()["at"]
    return {"grain": grain, "product": product, "checkout": checkout, "products": PRODUCTS, "checkouts": CHECKOUTS, "until": until.isoformat(),
            "loaded_at": at.astimezone(PT).strftime("%b %-d %-I:%M %p Pacific") if at else None, "columns": cols, "rows": rows}
