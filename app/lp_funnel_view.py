"""Landing pages (/landing-pages): one funnel table for all products and one per product, metrics as rows and days as columns with a window total.

Also the same funnel split by checkout, and one same-day all-traffic table. Reads lp_funnel_daily, lp_funnel_checkout_daily and lp_store_daily only (filled from Upstack by etl/lp_funnel.py); nothing here calls Upstack. A total sums counts and money over the days first and takes every ratio from those sums."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from . import queries as q

PT = ZoneInfo("America/Los_Angeles")
PRODUCTS = (("all", "All products"), ("beef-liver", "Beef Liver"), ("vita-bull", "Vital Bull"), ("boneflex", "Boneflex"))
# key, label, format
METRICS = (("spend", "Spend", "money"), ("sessions", "Sessions", "int"), ("cost_per_session", "Cost per session", "money2"), ("atc", "Add to carts", "int"),
           ("atc_rate", "Add to cart rate", "rate"), ("cost_per_atc", "Cost per add to cart", "money2"), ("checkouts", "Checkout starts", "int"),
           ("session_to_checkout", "Session to checkout", "rate"), ("atc_to_checkout", "Add to cart to checkout", "rate"), ("purchases", "Purchases", "int"),
           ("checkout_to_purchase", "Checkout to purchase", "rate"), ("session_to_purchase", "Session to purchase", "rate"), ("aov", "Average order value", "money2"), ("cpa", "CPA", "money2"), ("roas", "ROAS", "roas"))
CHECKOUT_METRICS = (("spend", "Spend", "money"), ("sessions", "Sessions on its landing pages", "int"), ("cost_per_session", "Cost per session", "money2"),
                    ("atc", "Add to carts", "int"), ("atc_rate", "Add to cart rate", "rate"),
                    ("starts", "Checkout starts", "int"), ("atc_to_start", "Add to cart to checkout start", "rate"), ("session_to_start", "Session to checkout", "rate"), ("cost_per_start", "Cost per checkout start", "money2"),
                    ("purchases", "New customers", "int"), ("session_to_purchase", "Session to new customer", "rate"), ("cpa", "CPA", "money2"),
                    ("nc_revenue", "New-customer revenue", "money"), ("aov", "Average order value", "money2"), ("rpv", "Revenue per session", "money2"), ("roas", "ROAS", "roas"))
CHECKOUT_ROWS = (("all", "All products"), ("beef-liver", "Beef Liver"), ("vita-bull", "Vital Bull"), ("boneflex", "Boneflex"), ("other", "Other, not tied to a product"))
CHECKOUT_NAMES = (("shopify", "Shopify"), ("champ", "Checkout Champ"))
CHECKOUT_CAPTION = ("Each checkout's funnel: sessions that landed on its own landing pages, their checkout starts, and ALL new customers whose order came through it (order source), "
                    "so Shopify plus Checkout Champ equals the store's new customers. Product rows count the sessions that landed on that product's pages and the new customers from those sessions; "
                    "Other is the rest. Spend is the product\u2019s spend of the day shared between the checkouts by their share of its sessions; revenue is the order value of that product\u2019s new-customer orders, from the orders table, which holds roughly 90% of Checkout Champ\u2019s orders, so product revenue and ROAS are a floor; a day with under 85% of its orders loaded (yesterday, today) uses new customers times that checkout\u2019s all-products order value of the day instead. Upstack, Pacific days, from Nov 1.")
SIDES = (("shopify", "Shopify"), ("champ", "Checkout Champ"), ("none", "No checkout identified"))
STORE_METRICS = (("spend", "Spend", "money"),
                 ("sessions_landing", "Sessions, landing pages", "int"), ("sessions_other", "Sessions, other", "int"), ("sessions_all", "Sessions, all", "int"),
                 ("cost_per_landing_session", "Cost per landing page session", "money2"), ("cost_per_session", "Cost per session, all", "money2"),
                 ("new_customers", "New customers", "int"), ("nc_revenue", "New-customer revenue", "money"),
                 ("nc_per_session", "New customers per session", "rate"), ("aov", "Average order value", "money2"), ("cpa", "CPA", "money2"), ("roas", "ROAS", "roas"))
STORE_CAPTION = "All traffic and all new customers of the same day, whenever they first visited. Upstack, Pacific days."
SPLIT_CAPTION = ("In the Shopify and Checkout Champ tables, average order value and ROAS use that checkout’s new-customer order value of the day across all products; elsewhere the store-wide one. "
                 "Each product’s spend is split between the two by their share of sessions. "
                 "Sessions and purchases can count in both.")
CAPTION = ("Upstack, Pacific days. Purchases are new customers. Each product counts only its own landing pages with one determined checkout; "
           "the home page, shared pages and pages using both checkouts are not counted, while spend is counted in full. Spend per product shares Google and mixed-product ad sets by each product’s named Meta spend. "
           "ROAS = purchases x the day’s store-wide new-customer order value / spend. On Checkout Champ, add to cart mostly records the checkout page loading.")


def _div(a, b, nd):
    return None if a is None or not b else round(a / b, nd)


def column(rows: list[dict]) -> dict:
    """The metrics of one day (one row) or of several (summed first). No rows reads blank."""
    if not rows:
        return {k: None for k, _l, _f in METRICS}
    s = {k: sum(float(r[k]) for r in rows) for k in ("spend", "sessions", "atc", "checkouts", "purchases")}
    valued = all(r["aov"] is not None or not r["purchases"] for r in rows)
    revenue = sum(int(r["purchases"]) * float(r["aov"] or 0) for r in rows) if valued else None
    return {"spend": round(s["spend"], 2), "sessions": int(s["sessions"]), "cost_per_session": _div(s["spend"] or None, s["sessions"], 2),
            "atc": int(s["atc"]), "atc_rate": _div(s["atc"], s["sessions"], 4), "cost_per_atc": _div(s["spend"] or None, s["atc"], 2),
            "checkouts": int(s["checkouts"]), "session_to_checkout": _div(s["checkouts"], s["sessions"], 4), "atc_to_checkout": _div(s["checkouts"], s["atc"], 4),
            "purchases": int(s["purchases"]), "checkout_to_purchase": _div(s["purchases"], s["checkouts"], 4), "session_to_purchase": _div(s["purchases"], s["sessions"], 4),
            "aov": _div(revenue or None, s["purchases"], 2), "cpa": _div(s["spend"] or None, s["purchases"], 2), "roas": _div(revenue, s["spend"], 2)}


def store_column(rows: list[dict]) -> dict:
    if not rows:
        return {k: None for k, _l, _f in STORE_METRICS}
    s = {k: sum(float(r[k]) for r in rows) for k in ("sessions_all", "sessions_landing", "new_customers", "nc_revenue", "spend")}
    return {"sessions_landing": int(s["sessions_landing"]), "sessions_other": int(s["sessions_all"] - s["sessions_landing"]), "sessions_all": int(s["sessions_all"]),
            "new_customers": int(s["new_customers"]), "nc_revenue": round(s["nc_revenue"], 2), "spend": round(s["spend"], 2),
            "cost_per_landing_session": _div(s["spend"] or None, s["sessions_landing"], 2), "cost_per_session": _div(s["spend"] or None, s["sessions_all"], 2),
            "nc_per_session": _div(s["new_customers"], s["sessions_all"], 4), "aov": _div(s["nc_revenue"] or None, s["new_customers"], 2),
            "cpa": _div(s["spend"] or None, s["new_customers"], 2), "roas": _div(s["nc_revenue"], s["spend"], 2)}


def checkout_column(rows: list[dict]) -> dict:
    """One checkout row of one day or of several (summed first). Revenue is the real order value (`rev`, from `rev_orders` orders); a day without it is left out of
    revenue, average order value, revenue per visitor and ROAS together with its sessions and spend."""
    if not rows:
        return {k: None for k, _l, _f in CHECKOUT_METRICS + STAT_KEYS}
    s = {k: sum(int(r[k]) for r in rows) for k in ("sessions", "starts")}
    bought = [r for r in rows if r.get("purchases") is not None]                 # a day whose orders are not all loaded has no new-customer count: left out with its sessions and spend
    s["purchases"] = sum(int(r["purchases"]) for r in bought)
    b_sessions = sum(int(r["sessions"]) for r in bought)
    b_spend = sum(float(r["spend"]) for r in bought if r.get("spend") is not None) if bought else None
    carted = [r for r in rows if r.get("atc") is not None]                       # days loaded before the column existed have no add to carts: left out of the add to cart rates with their sessions and starts
    atc, atc_sessions, atc_starts = sum(int(r["atc"]) for r in carted), sum(int(r["sessions"]) for r in carted), sum(int(r["starts"]) for r in carted)
    spent = [float(r["spend"]) for r in rows if r.get("spend") is not None]
    spend = sum(spent) if spent else None
    got = [r for r in rows if r.get("rev") is not None]
    revenue = sum(float(r["rev"]) for r in got) if got else None
    orders = sum(int(r["rev_orders"]) for r in got) if got else 0
    sess = sum(int(r["sessions"]) for r in got)
    gspend = sum(float(r["spend"]) for r in got if r.get("spend") is not None) if got else None
    sq = [r for r in got if r.get("sq") is not None and r.get("sq_n")]
    sq_n, sq_sum, sq_sq = sum(int(r["sq_n"]) for r in sq), sum(float(r["sq_sum"]) for r in sq), sum(float(r["sq"]) for r in sq)
    aov_sd = rpv_sd = None
    if sq_n > 1 and orders and sess:
        mean = sq_sum / sq_n
        aov_sd = max(0.0, sq_sq / sq_n - mean * mean) ** 0.5
        take = sum(int(r["purchases"] or 0) for r in got) / sq_n                      # scale the orders table up to the purchases counted
        rpv_sd = max(0.0, take * sq_sq / sess - (revenue / sess) ** 2) ** 0.5
    return {"spend": None if spend is None else round(spend, 2), "sessions": s["sessions"], "cost_per_session": _div(spend or None, s["sessions"], 2),
            "atc": atc if carted else None, "atc_rate": _div(atc, atc_sessions, 4) if carted else None, "atc_to_start": _div(atc_starts, atc, 4) if carted else None,
            "starts": s["starts"], "session_to_start": _div(s["starts"], s["sessions"], 4), "cost_per_start": _div(spend or None, s["starts"], 2), "purchases": s["purchases"] if bought else None,
            "session_to_purchase": _div(s["purchases"], b_sessions, 4) if bought else None, "cpa": _div(b_spend or None, s["purchases"], 2) if bought else None,
            "nc_revenue": None if revenue is None else round(revenue, 2), "aov": _div(revenue or None, orders, 2), "rpv": _div(revenue, sess, 2),
            "roas": _div(revenue, gspend, 2) if gspend else None,
            "aov_sd": None if aov_sd is None else round(aov_sd, 2), "aov_n": orders or None, "rpv_sd": None if rpv_sd is None else round(rpv_sd, 4), "rpv_n": sess or None}


STAT_KEYS = (("aov_sd", "", ""), ("aov_n", "", ""), ("rpv_sd", "", ""), ("rpv_n", "", ""))   # spread of order value and of revenue per session, for the confidence on AOV and RPV


PRODUCT_OF = {"BeefLiver": "beef-liver", "VitaBull": "vita-bull", "Boneflex": "boneflex"}
SIDE_OF = {"Shopify": "shopify", "CheckoutChamp": "champ"}
COMPLETE = 0.85          # the orders table holds 85-100% of a checkout\u2019s new customers (Checkout Champ about 90%, and yesterday lags): a day with a smaller share is left out of product revenue


def checkout_rows(conn, lo: dt.date, hi: dt.date) -> list[dict]:
    rows = [dict(r) for r in conn.execute("SELECT c.day, c.checkout, c.product, c.sessions, c.starts, c.purchases, c.nc_revenue, c.atc, s.spend FROM lp_checkout_daily c "
                                          "LEFT JOIN lp_funnel_checkout_daily s ON s.day = c.day AND s.checkout = c.checkout AND s.product = c.product WHERE c.day BETWEEN %s AND %s", (lo, hi)).fetchall()]
    orders = {}
    for r in conn.execute("SELECT order_date, checkout, product, count(*) AS n, sum(total_price) AS rev, sum(total_price * total_price) AS sq FROM landing_new_orders WHERE order_date BETWEEN %s AND %s GROUP BY 1, 2, 3", (lo, hi)).fetchall():
        side = SIDE_OF.get(r["checkout"])
        if side:
            orders[(r["order_date"], side, PRODUCT_OF.get(r["product"], "other"))] = (int(r["n"]), float(r["rev"] or 0), float(r["sq"] or 0))
    whole = {(r["day"], r["checkout"]): r for r in rows if r["product"] == "all"}
    for r in rows:
        day, side = r["day"], r["checkout"]
        if r["product"] == "all":
            r["rev"], r["rev_orders"] = (None if r["nc_revenue"] is None else float(r["nc_revenue"])), r["purchases"]
            mine = [o for (d, sd, _p), o in orders.items() if d == day and sd == side]
            r["sq_n"], r["sq_sum"], r["sq"] = (sum(o[0] for o in mine), sum(o[1] for o in mine), sum(o[2] for o in mine)) if mine else (0, 0.0, None)
            continue
        total = sum(o[0] for (d, sd, _p), o in orders.items() if d == day and sd == side)
        full = whole.get((day, side))
        done = bool(full) and full["purchases"] > 0 and total >= COMPLETE * full["purchases"]
        n, v, q = orders.get((day, side, r["product"]), (0, 0.0, 0.0))
        r["purchases"] = n                       # new customers = first orders of this product through this checkout, from the orders table (no visitor link)
        r["rev"], r["rev_orders"] = v, n
        r["sq_n"], r["sq_sum"], r["sq"] = n, v, q
        r["partial"] = not done                  # orders not all loaded yet (yesterday, today): the count is what is loaded so far, and runs low
    return rows


def rows_between(conn, lo: dt.date, hi: dt.date) -> tuple[list[dict], list[dict], list[dict]]:
    got = lambda sql: [dict(r) for r in conn.execute(sql, (lo, hi)).fetchall()]
    return (got("SELECT day, product, spend, sessions, atc, checkouts, purchases, aov, loaded_at FROM lp_funnel_daily WHERE day BETWEEN %s AND %s"),
            got("SELECT day, product, checkout, spend, sessions, atc, checkouts, purchases, aov FROM lp_funnel_checkout_daily WHERE day BETWEEN %s AND %s"),
            got("SELECT day, sessions_all, sessions_landing, new_customers, nc_revenue, spend FROM lp_store_daily WHERE day BETWEEN %s AND %s"))


GROUPS = ("day", "week", "month")


def periods(days: list[dt.date], group: str, held: set) -> list[tuple[dict, list[dt.date]]]:
    """[(column, its days)]: single days, Monday weeks or calendar months. A week or month with days outside the range or not loaded says how many it holds."""
    out: dict[dt.date, list[dt.date]] = {}
    for d in days:
        start = d if group == "day" else d - dt.timedelta(days=d.weekday()) if group == "week" else d.replace(day=1)
        out.setdefault(start, []).append(d)
    cols = []
    for start, mine in out.items():
        col = {"key": start.isoformat(), "partial": False}
        if group != "day":
            full = 7 if group == "week" else ((start + dt.timedelta(days=32)).replace(day=1) - start).days
            n = sum(d in held for d in mine)
            name = f"Wk {start:%b} {start.day}" if group == "week" else f"{start:%b %Y}"
            col["label"] = name if n == full else f"{name} ({n}d)"
        cols.append((col, mine))
    return cols


def payload(rows: list[dict], lo: dt.date, hi: dt.date, today: dt.date, split: list[dict] = (), store: list[dict] = (), group: str = "day", checkout: list[dict] = (), today_in_total: bool = False) -> dict:
    """Columns are the days of [lo, hi] from the first one held, then today so far (`today` given only when the window runs to the latest day; it is not in the total)."""
    by = {(r["day"], r["product"]): r for r in rows}
    sides = {(r["day"], r["product"], r["checkout"]): r for r in split}
    totals = {r["day"]: r for r in store}
    held = sorted({r["day"] for r in rows if lo <= r["day"] <= hi})
    days = [held[0] + dt.timedelta(days=i) for i in range((hi - held[0]).days + 1)] if held else []
    partial = today if today > hi and (today, "all") in by else None
    spans = periods(days, group, set(held))
    short = {r["day"] for r in checkout if r.get("partial")}
    for c, mine in spans:
        c["orders_partial"] = any(d in short for d in mine)             # some of this column's orders were not all loaded yet: new customers and revenue run low
    columns = [c for c, _ in spans]
    if partial:
        columns.append({"key": partial.isoformat(), "partial": True, "orders_partial": partial in short})
    if columns:
        columns.append({"key": "total", "partial": False})
    shown = days + ([partial] if partial else [])

    def values(row_of, make, metrics) -> dict:
        spans_and_today = [mine for _c, mine in spans] + ([[partial]] if partial else [])
        got = [make([row_of(d) for d in mine if row_of(d)]) for mine in spans_and_today]
        if columns:
            counted = held + ([partial] if partial and today_in_total else [])
            got.append(make([row_of(d) for d in counted if row_of(d)]))
        return {k: [v[k] for v in got] for k, _l, _f in metrics}

    cmap = {(r["day"], r["checkout"], r["product"]): dict(r) for r in checkout}
    funnels = [{"checkout": side, "name": label, "rows": [{"product": slug, "name": name, "values": values(lambda d: cmap.get((d, side, slug)), checkout_column, CHECKOUT_METRICS + STAT_KEYS)}
                                                         for slug, name in CHECKOUT_ROWS]} for side, label in CHECKOUT_NAMES]
    tables = [{"product": slug, "name": name, "values": values(lambda d: by.get((d, slug)), column, METRICS),
               "checkouts": [{"checkout": side, "name": label, "values": values(lambda d: sides.get((d, slug, side)), column, METRICS)} for side, label in SIDES
                             if side != "none" or any((d, slug, side) in sides for d in shown)]}
              for slug, name in PRODUCTS]
    stamps = [r["loaded_at"] for r in rows if r["day"] == partial and r.get("loaded_at")]
    as_metrics = lambda m: [{"key": k, "label": l, "format": f} for k, l, f in m]
    loaded = [r["loaded_at"] for r in rows if r.get("loaded_at")]
    return {"view": "landing-pages", "group": group, "range": {"from": lo.isoformat(), "to": hi.isoformat()}, "columns": columns, "metrics": as_metrics(METRICS), "tables": tables,
            "store": {"metrics": as_metrics(STORE_METRICS), "values": values(totals.get, store_column, STORE_METRICS), "caption": STORE_CAPTION},
            "split_caption": SPLIT_CAPTION, "total_includes_today": bool(partial and today_in_total), "funnels": {"metrics": as_metrics(CHECKOUT_METRICS), "checkouts": funnels, "caption": CHECKOUT_CAPTION}, "days_held": len(held), "days_in_range": (hi - lo).days + 1, "loaded_at": max(loaded).isoformat() if loaded else None,
            "today_as_of": max(stamps).isoformat() if stamps else None, "caption": CAPTION}


def build(conn, w: q.WindowSpec, meta: q.DataMeta, today: dt.date | None = None, group: str | None = None, today_in_total: bool = False) -> dict:
    lo, hi = w.span(meta)
    today = today or dt.datetime.now(PT).date()
    latest = hi >= meta.data_through
    top = max(hi, today) if latest else hi
    rows, split, store = rows_between(conn, lo, top)
    out = payload(rows, lo, hi, today if latest else hi, split, store, group if group in GROUPS else "day", checkout_rows(conn, lo, top), today_in_total and latest)
    info = w.info(meta)
    if out["total_includes_today"]:             # the range was asked to end today: say so instead of "clamped to yesterday"
        day = lambda d: f"{d:%b} {d.day}"
        info = {**info, "clamped": False, "note": None, "to": today.isoformat(), "days": (today - lo).days + 1, "label": f"{day(lo)} – {day(today)} · {(today - lo).days + 1} days, today so far"}
    return {**out, "window": info}
