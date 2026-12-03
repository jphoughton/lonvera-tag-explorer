"""Landing pages (/landing-pages): one funnel table for all products and one per product, metrics as rows and days as columns with a window total.

Reads lp_funnel_daily only (filled from Upstack by etl/lp_funnel.py); nothing here calls Upstack. A total sums counts and money over the days first and takes every ratio from those sums."""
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
           ("checkout_to_purchase", "Checkout to purchase", "rate"), ("session_to_purchase", "Session to purchase", "rate"), ("cpa", "CPA", "money2"), ("roas", "ROAS", "roas"))
CAPTION = ("Upstack, Pacific days. Purchases are new customers. Spend per product shares Google and mixed-product ad sets by each product’s named Meta spend. "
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
            "cpa": _div(s["spend"] or None, s["purchases"], 2), "roas": _div(revenue, s["spend"], 2)}


def rows_between(conn, lo: dt.date, hi: dt.date) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT day, product, spend, sessions, atc, checkouts, purchases, aov, loaded_at FROM lp_funnel_daily WHERE day BETWEEN %s AND %s", (lo, hi)).fetchall()]


def payload(rows: list[dict], lo: dt.date, hi: dt.date, today: dt.date) -> dict:
    """Columns are the days of [lo, hi] from the first one held, then today so far (`today` given only when the window runs to the latest day; it is not in the total)."""
    by = {(r["day"], r["product"]): r for r in rows}
    held = sorted({r["day"] for r in rows if lo <= r["day"] <= hi})
    days = [held[0] + dt.timedelta(days=i) for i in range((hi - held[0]).days + 1)] if held else []
    partial = today if today > hi and (today, "all") in by else None
    columns = [{"key": d.isoformat(), "partial": False} for d in days]
    if partial:
        columns.append({"key": partial.isoformat(), "partial": True})
    if columns:
        columns.append({"key": "total", "partial": False})
    tables = []
    for slug, name in PRODUCTS:
        values = [column([by[(d, slug)]] if (d, slug) in by else []) for d in days]
        if partial:
            values.append(column([by[(partial, slug)]] if (partial, slug) in by else []))
        if columns:
            values.append(column([by[(d, slug)] for d in held if (d, slug) in by]))
        tables.append({"product": slug, "name": name, "values": {k: [v[k] for v in values] for k, _l, _f in METRICS}})
    loaded = [r["loaded_at"] for r in rows if r.get("loaded_at")]
    return {"view": "landing-pages", "range": {"from": lo.isoformat(), "to": hi.isoformat()}, "columns": columns, "metrics": [{"key": k, "label": l, "format": f} for k, l, f in METRICS],
            "tables": tables, "days_held": len(held), "days_in_range": (hi - lo).days + 1, "loaded_at": max(loaded).isoformat() if loaded else None, "caption": CAPTION}


def build(conn, w: q.WindowSpec, meta: q.DataMeta, today: dt.date | None = None) -> dict:
    lo, hi = w.span(meta)
    today = today or dt.datetime.now(PT).date()
    latest = hi >= meta.data_through
    rows = rows_between(conn, lo, max(hi, today) if latest else hi)
    return {**payload(rows, lo, hi, today if latest else hi), "window": w.info(meta)}
