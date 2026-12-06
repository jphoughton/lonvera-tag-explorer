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
                    ("starts", "Checkout starts", "int"), ("session_to_start", "Session to checkout", "rate"), ("cost_per_start", "Cost per checkout start", "money2"),
                    ("purchases", "New customers", "int"), ("session_to_purchase", "Session to new customer", "rate"), ("cpa", "CPA", "money2"),
                    ("nc_revenue", "New-customer revenue", "money"), ("aov", "Average order value", "money2"), ("roas", "ROAS", "roas"))
CHECKOUT_ROWS = (("all", "All products"), ("beef-liver", "Beef Liver"), ("vita-bull", "Vital Bull"), ("boneflex", "Boneflex"), ("other", "Other, not tied to a product"))
CHECKOUT_NAMES = (("shopify", "Shopify"), ("champ", "Checkout Champ"))
CHECKOUT_CAPTION = ("Each checkout's funnel: sessions that landed on its own landing pages, their checkout starts, and ALL new customers whose order came through it (order source), "
                    "so Shopify plus Checkout Champ equals the store's new customers. Product rows count the sessions that landed on that product's pages and the new customers from those sessions; "
                    "Other is the rest. Spend is the product\u2019s spend of the day shared between the checkouts by their share of its sessions; a product row\u2019s ROAS uses its checkout\u2019s average order value. Upstack, Pacific days, from Nov 1.")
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
    """One checkout row of one day or of several (summed first). Revenue of a product row is estimated at its checkout's order value of each day (`est`)."""
    if not rows:
        return {k: None for k, _l, _f in CHECKOUT_METRICS}
    s = {k: sum(int(r[k]) for r in rows) for k in ("sessions", "starts", "purchases")}
    spent = [float(r["spend"]) for r in rows if r.get("spend") is not None]
    spend = sum(spent) if spent else None
    revs = [r["nc_revenue"] for r in rows if r["nc_revenue"] is not None]
    revenue = sum(float(x) for x in revs) if revs else None
    ests = [r["est"] for r in rows if r.get("est") is not None]
    est = sum(ests) if ests else None
    return {"spend": None if spend is None else round(spend, 2), "sessions": s["sessions"], "cost_per_session": _div(spend or None, s["sessions"], 2),
            "starts": s["starts"], "session_to_start": _div(s["starts"], s["sessions"], 4), "cost_per_start": _div(spend or None, s["starts"], 2), "purchases": s["purchases"],
            "session_to_purchase": _div(s["purchases"], s["sessions"], 4), "cpa": _div(spend or None, s["purchases"], 2),
            "nc_revenue": None if revenue is None else round(revenue, 2), "aov": _div(revenue or None, s["purchases"], 2) if revs else None,
            "roas": _div(est, spend, 2) if spend else None}


def checkout_rows(conn, lo: dt.date, hi: dt.date) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT c.day, c.checkout, c.product, c.sessions, c.starts, c.purchases, c.nc_revenue, s.spend FROM lp_checkout_daily c "
                                          "LEFT JOIN lp_funnel_checkout_daily s ON s.day = c.day AND s.checkout = c.checkout AND s.product = c.product WHERE c.day BETWEEN %s AND %s", (lo, hi)).fetchall()]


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
    columns = [c for c, _ in spans]
    if partial:
        columns.append({"key": partial.isoformat(), "partial": True})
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

    cmap = {}
    for r in checkout:
        cmap[(r["day"], r["checkout"], r["product"])] = dict(r)
    for (day, side, slug), r in cmap.items():
        whole = cmap.get((day, side, "all"))
        per = float(whole["nc_revenue"]) / whole["purchases"] if whole and whole["nc_revenue"] is not None and whole["purchases"] else None
        r["est"] = float(r["nc_revenue"]) if slug == "all" and r["nc_revenue"] is not None else (r["purchases"] * per if per is not None and slug != "other" else None)
    funnels = [{"checkout": side, "name": label, "rows": [{"product": slug, "name": name, "values": values(lambda d: cmap.get((d, side, slug)), checkout_column, CHECKOUT_METRICS)}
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
