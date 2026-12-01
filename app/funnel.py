"""Funnel view (/api/funnel): the Meta funnel from spend to new-customer return, one column per month of the year, then month to date, last 7 and last 3 days.

Spend, impressions, link clicks, landing page views and adds to cart are Meta's account-level numbers; purchases and revenue are Upstack's ad platform feed
(new-customer purchases), see etl/funnel_daily.py. Every ratio is a ratio of the column's sums. Purchases / adds to cart and spend / purchases cross the two bases.
All windows end on the last loaded day (yesterday, Pacific, once the nightly job has run); month to date is that day's month."""
from __future__ import annotations

import datetime as dt

from .trends import MONTHS, pacific_today

ACCOUNTS = {"all": ("Lonvera Main", "Lonvera BackUp"), "main": ("Lonvera Main",)}
SUMS = ("spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts", "nc_purchases", "nc_revenue")
NC = ("nc_purchases", "nc_revenue")
SQL = """SELECT day, count(*) AS n, count(nc_purchases) AS n_nc, sum(spend) AS spend, sum(impressions) AS impressions, sum(link_clicks) AS link_clicks,
                sum(landing_page_views) AS landing_page_views, sum(add_to_carts) AS add_to_carts, sum(nc_purchases) AS nc_purchases, sum(nc_revenue) AS nc_revenue
         FROM funnel_daily WHERE account = ANY(%(accounts)s) AND day BETWEEN %(a)s AND %(b)s GROUP BY day"""


def _div(a, b):
    return a / b if a is not None and b else None


def _days(a: dt.date, b: dt.date):
    return [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]


def _range_label(a: dt.date, b: dt.date) -> str:
    start = f"{MONTHS[a.month - 1]} {a.day}"
    if a == b:
        return start
    return f"{start}-{b.day}" if a.month == b.month else f"{start} - {MONTHS[b.month - 1]} {b.day}"


def column(frame: dict, key: str, kind: str, label: str, a: dt.date, b: dt.date) -> dict:
    """Sums and ratios of a..b. A column missing any day shows nothing; new-customer figures also need the feed on every day. NULL is not zero."""
    rows = [frame.get(d) for d in _days(a, b)]
    full = all(r is not None for r in rows)
    m = {k: (sum(float(r[k]) for r in rows) if full and (k not in NC or all(r[k] is not None for r in rows)) else None) for k in SUMS}
    spend, imp, clicks, lpv, atc, ncp, ncv = (m[k] for k in SUMS)
    m.update(cpm=None if _div(spend, imp) is None else _div(spend, imp) * 1000, ctr=_div(clicks, imp), click_to_page_view=_div(lpv, clicks),
             cost_per_page_view=_div(spend, lpv), atc_rate=_div(atc, lpv), cost_per_atc=_div(spend, atc), atc_to_purchase=_div(ncp, atc),
             cpa=_div(spend, ncp), aov=_div(ncv, ncp), nc_roas=_div(ncv, spend))
    return {"key": key, "kind": kind, "label": label, "from": a.isoformat(), "to": b.isoformat(), "range": _range_label(a, b), "complete": full, "m": m}


def payload(conn, account: str, today: dt.date | None = None) -> dict:
    accounts = list(ACCOUNTS[account])
    yesterday = (today or pacific_today()) - dt.timedelta(days=1)
    last = conn.execute("SELECT max(day) AS d, max(loaded_at) AS at FROM funnel_daily WHERE day <= %s", (yesterday,)).fetchone()
    if not last["d"]:
        return {"loaded": False, "columns": [], "account": account, "message": "The funnel has not loaded yet. It fills every night."}
    end = last["d"]
    first = dt.date(end.year, 1, 1)
    lo = min(first, end - dt.timedelta(days=6))                               # the first week of January reaches into December
    frame = {r["day"]: r for r in conn.execute(SQL, {"accounts": accounts, "a": lo, "b": end}).fetchall() if r["n"] == len(accounts)}
    for r in frame.values():
        if r["n_nc"] != len(accounts):
            r["nc_purchases"] = r["nc_revenue"] = None
    cols = []
    for mon in range(1, end.month + 1):
        a = dt.date(end.year, mon, 1)
        b = min(end, (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1))
        cols.append(column(frame, f"m{mon:02d}", "month", f"{MONTHS[mon - 1]} {end.year}", a, b))
    cols.append(column(frame, "mtd", "recent", "MTD", end.replace(day=1), end))
    for n in (7, 3):
        cols.append(column(frame, f"last{n}", "recent", f"Last {n} Days", end - dt.timedelta(days=n - 1), end))
    return {"loaded": True, "account": account, "columns": cols, "through": end.isoformat(), "behind": end < yesterday, "loaded_at": last["at"]}
