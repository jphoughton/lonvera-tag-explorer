"""Funnel view (/api/funnel): the Meta funnel from spend to new-customer return, one column per month of the year, then month to date, last 7 and last 3 days.

Spend, impressions, link clicks, landing page views and adds to cart are Meta's account-level numbers; purchases and revenue are Upstack's ad platform feed
(new-customer purchases), see etl/funnel_daily.py. Every ratio is a ratio of the column's sums. Purchases / adds to cart and spend / purchases cross the two bases.
Platform views (platform=google|both, paid_payload below): the same card on Upstack's basis, because Google reports no link clicks, landing page views or adds to cart of its own.
Spend and impressions are the ad platforms'; sessions and adds to cart are Upstack's site pixel (one definition for both platforms); new customers and revenue are Upstack's any-click
30-day attribution to Google Ads (google) or ALL new customers of the shop (both: the Total NC ROAS basis of the story, actual orders over Meta + Google spend).
All windows end on the last loaded day (yesterday, Pacific, once the nightly job has run); month to date is that day's month."""
from __future__ import annotations

import datetime as dt

from etl.daily_story_math import log_decompose

from .trends import MONTHS, pacific_today

FIRST_DAY = dt.date(2025, 11, 1)             # funnel_daily starts here (2026-01-01 until the two months before it were added)

ACCOUNTS = {"all": ("Lonvera Main", "Lonvera BackUp"), "main": ("Lonvera Main",)}
SUMS = ("spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts", "nc_purchases", "nc_revenue")
NC = ("nc_purchases", "nc_revenue")
# NC Sessions: Upstack first-time visitors (tracked.new_visitors) of the sessions whose utm_source is the platform; a column needs it on every day (NULL is not zero).
# Account-level (the pixel has no ad account or product), so the rows are hidden on a Main-only or product view.
META_SUMS = SUMS + ("new_visitors", "meta_purchases")
META_NC = NC + ("new_visitors", "meta_purchases")      # meta_purchases: Meta-reported (returning customers included); Meta Conv Rate = meta_purchases / link_clicks
NC_SESSIONS_ROWS = ("new_visitors", "nc_conv_rate")
NEW_VISITORS_SQL = "SELECT day, source, new_visitors FROM funnel_pixel_daily WHERE source = ANY(%(sources)s) AND day BETWEEN %(a)s AND %(b)s"
SQL = """SELECT day, count(*) AS n, count(nc_purchases) AS n_nc, sum(spend) AS spend, sum(impressions) AS impressions, sum(link_clicks) AS link_clicks,
                sum(landing_page_views) AS landing_page_views, sum(add_to_carts) AS add_to_carts, sum(nc_purchases) AS nc_purchases, sum(nc_revenue) AS nc_revenue,
                count(meta_purchases) AS n_mp, sum(meta_purchases) AS meta_purchases
         FROM funnel_daily WHERE account = ANY(%(accounts)s) AND day BETWEEN %(a)s AND %(b)s GROUP BY day"""
# the same, by product (campaign name); 'mixed' = campaigns naming no single product
PRODUCT_SQL = """SELECT product, day, count(*) AS n, count(nc_purchases) AS n_nc, sum(spend) AS spend, sum(impressions) AS impressions, sum(link_clicks) AS link_clicks,
                        sum(landing_page_views) AS landing_page_views, sum(add_to_carts) AS add_to_carts, sum(nc_purchases) AS nc_purchases, sum(nc_revenue) AS nc_revenue,
                        count(meta_purchases) AS n_mp, sum(meta_purchases) AS meta_purchases
                 FROM funnel_product_daily WHERE account = ANY(%(accounts)s) AND day BETWEEN %(a)s AND %(b)s GROUP BY product, day"""
PRODUCTS = (("vita-bull", "Vita Bull"), ("beef-liver", "Beef Liver"), ("boneflex", "Boneflex"), ("mixed", "Mixed and other"))
NAMED = ("vita-bull", "beef-liver", "boneflex")


def _div(a, b):
    return a / b if a is not None and b else None


class Spec:
    """One funnel basis: the sums a column carries, which of them need the new-customer feed, the ratios built from them, and the exact product the drivers split NC-ROAS into."""
    def __init__(self, sums, nc, ratios, drivers):
        self.sums, self.nc, self.ratios, self.drivers = sums, nc, ratios, drivers


def _meta_ratios(m: dict) -> dict:
    spend, imp, clicks, lpv, atc, ncp, ncv = (m[k] for k in SUMS)
    nv = m.get("new_visitors")
    return dict(nc_conv_rate=_div(ncp, nv), meta_conv_rate=_div(m.get("meta_purchases"), clicks), cpm=None if _div(spend, imp) is None else _div(spend, imp) * 1000, ctr=_div(clicks, imp), click_to_page_view=_div(lpv, clicks),
                cost_per_page_view=_div(spend, lpv), atc_rate=_div(atc, lpv), cost_per_atc=_div(spend, atc), atc_to_purchase=_div(ncp, atc),
                cpa=_div(spend, ncp), aov=_div(ncv, ncp), nc_roas=_div(ncv, spend), cplc=_div(spend, clicks), conv_rate=_div(ncp, clicks), link_to_atc=_div(atc, clicks))


def _days(a: dt.date, b: dt.date):
    return [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]


def _range_label(a: dt.date, b: dt.date) -> str:
    start = f"{MONTHS[a.month - 1]} {a.day}"
    if a == b:
        return start
    return f"{start}-{b.day}" if a.month == b.month else f"{start} - {MONTHS[b.month - 1]} {b.day}"


def column(frame: dict, key: str, kind: str, label: str, a: dt.date, b: dt.date, spec: Spec | None = None) -> dict:
    """Sums and ratios of a..b. A column missing any day shows nothing; new-customer figures also need the feed on every day. NULL is not zero."""
    spec = spec or META
    rows = [frame.get(d) for d in _days(a, b)]
    full = all(r is not None for r in rows)
    m = {k: (sum(float(r[k]) for r in rows) if full and (k not in spec.nc or all(r.get(k) is not None for r in rows)) else None) for k in spec.sums}
    m.update(spec.ratios(m))
    return {"key": key, "kind": kind, "label": label, "from": a.isoformat(), "to": b.isoformat(), "range": _range_label(a, b), "complete": full, "m": m}


# NC-ROAS = (1000 / CPM) x CTR x click to page view x ATC rate x ATC to purchase x AOV, exactly (every other count cancels), so a move splits into these six steps.
DRIVERS = (("cpm", "CPM", -1), ("ctr", "CTRs", 1), ("click_to_page_view", "Clicks To Page View", 1), ("atc_rate", "ATC Rate", 1), ("atc_to_purchase", "ATC / Purchase", 1), ("aov", "AOV", 1))
META = Spec(META_SUMS, META_NC, _meta_ratios, DRIVERS)
GRAINS = ("day", "week", "month")
PERIODS = {"day": 14, "week": 12}


def drivers(cur: dict, prev: dict, label: str, spec: Spec | None = None) -> dict:
    """The move in NC-ROAS from prev to cur, in ROAS points per step (log shares of the exact product, so the six add up to the move). Which step moved, not why."""
    spec = spec or META
    r1, r0 = cur["m"]["nc_roas"], prev["m"]["nc_roas"]
    res = None
    if r1 is not None and r0 is not None:
        res = log_decompose([(k, cur["m"][k], prev["m"][k], sign) for k, _, sign in spec.drivers])
    terms = None
    if res is not None:
        total = res["total_log"]
        terms = {t["name"]: ((r1 - r0) * t["log"] / total if total else 0.0) for t in res["terms"]}
    return {"vs": label, "vs_from": prev["from"], "vs_to": prev["to"], "from_roas": r0, "to_roas": r1, "change": None if terms is None else r1 - r0, "terms": terms,
            "biggest": None if not terms else max(terms, key=lambda k: abs(terms[k]))}


def bridge(cur: dict, goal: dict) -> dict | None:
    """The gap in NC-ROAS from the target to a period, split by product. cur / goal = {product: column} for all four products. Exact:
      spend between products  the period's split of spend across the three products, each at its TARGET return, against the target's return on the three
      each product            what its own return changed, weighted by its share of the period's spend on the three (then split over the six funnel metrics)
      mixed campaigns         how much further the mixed campaigns move the total from the three products' return, now against then
    A product with no spend in the target keeps its own return there (it has no change of its own). None when a figure is missing."""
    def tot(cols, keys, k):
        vals = [cols[p]["m"][k] for p in keys]
        return None if any(v is None for v in vals) else sum(vals)
    every = [p for p, _ in PRODUCTS]
    s1, s0, v1, v0 = (tot(cur, every, "spend"), tot(goal, every, "spend"), tot(cur, every, "nc_revenue"), tot(goal, every, "nc_revenue"))
    n1, n0, w1, w0 = (tot(cur, NAMED, "spend"), tot(goal, NAMED, "spend"), tot(cur, NAMED, "nc_revenue"), tot(goal, NAMED, "nc_revenue"))
    if not all((s1, s0, n1, n0)) or any(v is None for v in (v1, v0, w1, w0)):
        return None
    r1, r0, rn1, rn0 = v1 / s1, v0 / s0, w1 / n1, w0 / n0
    at_target, within = 0.0, []
    for p in NAMED:
        share = cur[p]["m"]["spend"] / n1
        now, then = cur[p]["m"]["nc_roas"], goal[p]["m"]["nc_roas"]
        then = now if then is None else then
        points = 0.0 if now is None else share * (now - then)
        at_target += 0.0 if now is None else share * then
        parts = None
        d = drivers(cur[p], goal[p], "target")
        if d["terms"] is not None and d["change"]:
            parts = {k: points * v / d["change"] for k, v in d["terms"].items()}
        elif d["terms"] is not None:
            parts = {k: share * v for k, v in d["terms"].items()}                  # return unchanged: the metrics offset each other
        within.append({"product": p, "share": share, "points": points, "metrics": parts})
    return {"from": r0, "to": r1, "mix": at_target - rn0, "within": within, "mixed": (r1 - rn1) - (r0 - rn0)}


NO_DRIVERS = {"vs": None, "vs_from": None, "vs_to": None, "from_roas": None, "to_roas": None, "change": None, "terms": None, "biggest": None}


def _month_end(a: dt.date) -> dt.date:
    return (a.replace(day=1) + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


def _periods(grain: str, end: dt.date, latest: dt.date) -> list[tuple]:
    """[(key, label, from, to, full_to)] of the history columns. Month keys: m01..m12 for the latest year, m<year><month> (m202511) for an earlier one."""
    out = []
    if grain == "month":
        for a in _months(latest):
            out.append((f"m{a.month:02d}" if a.year == latest.year else f"m{a.year}{a.month:02d}", f"{MONTHS[a.month - 1]} {a.year}", a, min(latest, _month_end(a)), _month_end(a)))
    elif grain == "week":
        last = end - dt.timedelta(days=end.weekday())
        for i in range(PERIODS["week"] - 1, -1, -1):
            a = last - dt.timedelta(days=7 * i)
            out.append((f"w{a.isoformat()}", f"Week of {MONTHS[a.month - 1]} {a.day}", a, min(latest, a + dt.timedelta(days=6)), a + dt.timedelta(days=6)))
    else:
        for i in range(PERIODS["day"] - 1, -1, -1):
            a = end - dt.timedelta(days=i)
            out.append((f"d{a.isoformat()}", ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[a.weekday()], a, a, a))
    return out


def _months(latest: dt.date) -> list[dt.date]:
    """First days of every month from FIRST_DAY's month to the latest day's month."""
    out, a = [], FIRST_DAY.replace(day=1)
    while a <= latest:
        out.append(a)
        a = (a + dt.timedelta(days=32)).replace(day=1)
    return out


def month_targets(frame: dict, latest: dt.date, spec: Spec | None = None) -> list[dict]:
    """The whole, finished months with an NC-ROAS (from FIRST_DAY): what a period can be measured against."""
    out = []
    for a in _months(latest):
        if _month_end(a) > latest:
            continue
        c = column(frame, a.isoformat()[:7], "target", f"{MONTHS[a.month - 1]} {a.year}", a, _month_end(a), spec)
        if c["m"]["nc_roas"] is not None:
            out.append(c)
    return out


# ---------------------------------------------------------------------------------------------------------------- Google and Meta + Google (Upstack basis)
PAID_SUMS = ("spend", "impressions", "sessions", "add_to_carts", "nc_customers", "nc_revenue", "new_visitors")
PAID_NC = ("nc_customers", "nc_revenue", "new_visitors")
PLATFORMS = ("meta", "google", "both")


def _paid_ratios(m: dict) -> dict:
    spend, imp, sess, atc, nc, rev = (m[k] for k in PAID_SUMS[:6])
    return dict(cpm=None if _div(spend, imp) is None else _div(spend, imp) * 1000, visit_rate=_div(sess, imp), cost_per_session=_div(spend, sess), atc_rate=_div(atc, sess),
                cost_per_atc=_div(spend, atc), atc_to_customer=_div(nc, atc), cpa=_div(spend, nc), aov=_div(rev, nc), nc_roas=_div(rev, spend))


# NC-ROAS = (1000 / CPM) x (sessions / impressions) x (adds to cart / sessions) x (new customers / adds to cart) x AOV, exactly (every other count cancels).
PAID_DRIVERS = (("cpm", "CPM", -1), ("visit_rate", "Impressions To Sessions", 1), ("atc_rate", "ATC Rate", 1), ("atc_to_customer", "New Customers / ATC", 1), ("aov", "AOV", 1))
PAID = Spec(PAID_SUMS, PAID_NC, _paid_ratios, PAID_DRIVERS)
# the table rows of a platform view: [key, label, format, better (1 higher / -1 lower / 0 not judged), is a count]; formats are named, the page owns them
PAID_ROWS = [["spend", "Spend", "dollars", 0, True], ["cpm", "CPM", "money", -1, False], ["impressions", "Impressions", "count", 1, True], ["visit_rate", "Impressions To Sessions", "pct", 1, False],
             ["sessions", "Sessions", "count", 1, True], ["cost_per_session", "Cost Per Session", "money", -1, False], ["atc_rate", "ATC Rate", "pct", 1, False],
             ["add_to_carts", "ATC Total", "count", 1, True], ["cost_per_atc", "CP ATC", "money", -1, False], ["atc_to_customer", "New Customers / ATC", "pct0", 1, False],
             ["new_visitors", "NC Sessions", "count", 1, True], ["nc_customers", "New Customers", "count", 1, True], ["cpa", "NC CPA", "money", -1, False], ["aov", "AOV", "money", 1, False], ["nc_roas", "NC-ROAS", "roas", 1, False]]
PLATFORM_INFO = {
    "google": {"title": "Google funnel", "return_name": "NC-ROAS",
               "basis": "Google: spend and impressions are Google's own (through Upstack). Sessions and adds to cart (ATC) are Upstack's site pixel for sessions whose source is Google Ads. "
                        "New customers and revenue are Upstack's any-click 30-day attribution to Google Ads. Google reports no link clicks, landing page views or adds to cart of its own, so those steps are not shown. "
                        "Nothing here is Meta's number: the Meta view uses Meta's own funnel and a different attribution, so its figures do not match this one."},
    "both": {"title": "Meta + Google funnel", "return_name": "Total NC ROAS",
             "basis": "Meta + Google: spend and impressions add across the two platforms (Meta's account-level numbers plus Google's). Sessions and adds to cart (ATC) are Upstack's site pixel for sessions whose source is Meta Ads or "
                      "Google Ads, one definition for both. New customers and revenue are ALL new customers of the shop (Upstack orders), the same basis as the total NC ROAS in the story above, so each ad platform "
                      "keeps the credit it shares with the other and the organic new customers stay in. Neither platform reports link clicks, landing page views and adds to cart on the same definition, so those steps are not shown."},
}
PAID_SQL = {
    "google": "SELECT day, sum(spend) AS spend, sum(impressions) AS impressions, sum(nc) AS nc_customers, sum(nc_rev) AS nc_revenue FROM google_daily WHERE day BETWEEN %(a)s AND %(b)s GROUP BY day",
    "meta": "SELECT day, count(*) AS n, sum(spend) AS spend, sum(impressions) AS impressions FROM funnel_daily WHERE day BETWEEN %(a)s AND %(b)s GROUP BY day",
    "orders": "SELECT day, nc_orders AS nc_customers, nc_rev AS nc_revenue FROM upstack_orders_daily WHERE day BETWEEN %(a)s AND %(b)s",
    "pixel": "SELECT day, source, sessions, add_to_carts, new_visitors, loaded_at FROM funnel_pixel_daily WHERE day BETWEEN %(a)s AND %(b)s",
}


def paid_frame(conn, platform: str, a: dt.date, b: dt.date) -> tuple[dict, dt.datetime | None]:
    """{day: row of PAID_SUMS} for the days every part of the platform's basis has; the load time of the pixel rows. Parts that miss a day drop the day (never a zero)."""
    def rows(name, n=None):
        got = {r["day"]: r for r in conn.execute(PAID_SQL[name], {"a": a, "b": b}).fetchall()}
        return {d: r for d, r in got.items() if n is None or r["n"] == n}
    google, pixel, loaded = rows("google"), {}, None
    for r in conn.execute(PAID_SQL["pixel"], {"a": a, "b": b}).fetchall():
        pixel.setdefault(r["day"], {})[r["source"]] = r
        loaded = max(loaded, r["loaded_at"]) if loaded else r["loaded_at"]
    meta, orders = (rows("meta", len(ACCOUNTS["all"])), rows("orders")) if platform == "both" else ({}, {})
    sources = ("Google Ads",) if platform == "google" else ("Meta Ads", "Google Ads")
    frame = {}
    for day, g in google.items():
        px = pixel.get(day) or {}
        if any(src not in px for src in sources):
            continue
        row = {"sessions": sum(float(px[src]["sessions"]) for src in sources), "add_to_carts": sum(float(px[src]["add_to_carts"]) for src in sources),
               "new_visitors": None if any(px[src]["new_visitors"] is None for src in sources) else sum(float(px[src]["new_visitors"]) for src in sources)}
        if platform == "google":
            row.update(spend=float(g["spend"]), impressions=float(g["impressions"]), nc_customers=float(g["nc_customers"]), nc_revenue=float(g["nc_revenue"]))
        elif day in meta and day in orders:
            row.update(spend=float(g["spend"] + meta[day]["spend"]), impressions=float(g["impressions"] + meta[day]["impressions"]),
                       nc_customers=float(orders[day]["nc_customers"]), nc_revenue=float(orders[day]["nc_revenue"]))
        else:
            continue
        frame[day] = row
    return frame, loaded


def paid_payload(conn, platform: str, today: dt.date | None = None, grain: str = "month", end: dt.date | None = None, target: str | None = None) -> dict:
    """The funnel card for platform = google | both: the same columns, impact and waterfall as the Meta card, on the basis in PLATFORM_INFO. No product or ad account split."""
    info = PLATFORM_INFO[platform]
    yesterday = (today or pacific_today()) - dt.timedelta(days=1)
    lo = FIRST_DAY
    frame, loaded = paid_frame(conn, platform, lo, yesterday)
    base = {"platform": platform, "account": "all", "grain": grain, "title": info["title"], "basis": info["basis"], "return_name": info["return_name"], "rows": PAID_ROWS, "product": None, "product_rows": [], "target_products": None, "driver_rows": [{"key": k, "label": label} for k, label, _ in PAID_DRIVERS]}
    if not frame:
        return {**base, "loaded": False, "columns": [], "message": "This view has not loaded yet. It fills every night."}
    latest = max(frame)
    end = min(end or latest, latest)
    months = month_targets(frame, latest, PAID)
    best = max(months, key=lambda c: c["m"]["nc_roas"]) if months else None
    goal = next((c for c in months if c["key"] == target), best)
    cols = []

    def add(key, kind, label, a, b, full_to):
        c = column(frame, key, kind, label, a, b, PAID)
        c["closed"] = c["complete"] and b == full_to
        c["is_target"] = bool(goal) and c["from"] == goal["from"] and c["to"] == goal["to"]
        c["drivers"] = drivers(c, goal, goal["label"], PAID) if goal else dict(NO_DRIVERS)
        cols.append(c)

    for key, label, a, b, full_to in _periods(grain, end, latest):
        if a >= FIRST_DAY:
            add(key, "history", label, a, b, full_to)
    add("mtd", "recent", "MTD", latest.replace(day=1), latest, latest)
    for n in (7, 3):
        add(f"last{n}", "recent", f"Last {n} Days", latest - dt.timedelta(days=n - 1), latest, latest)
    brief = lambda c: {"key": c["key"], "label": c["label"], "range": c["range"], "from": c["from"], "to": c["to"], "nc_roas": c["m"]["nc_roas"]}
    return {**base, "loaded": True, "columns": cols, "through": latest.isoformat(), "behind": latest < yesterday, "loaded_at": loaded,
            "target": {**brief(goal), "sums": {k: goal["m"][k] for k in PAID_SUMS}} if goal else None, "best": best["key"] if best else None, "targets": [brief(c) for c in months]}


def payload(conn, account: str, today: dt.date | None = None, grain: str = "month", end: dt.date | None = None, target: str | None = None, product: str | None = None) -> dict:
    """product = None: every product (the account totals), with each column split by product and the bridge; else that product's own funnel. The target MONTH is the
    same either way (the best month of all products, or the picked one); a product is measured against its own figures in that month."""
    accounts = list(ACCOUNTS[account])
    yesterday = (today or pacific_today()) - dt.timedelta(days=1)
    last = conn.execute("SELECT max(day) AS d, max(loaded_at) AS at FROM funnel_daily WHERE day <= %s", (yesterday,)).fetchone()
    if not last["d"]:
        return {"loaded": False, "columns": [], "account": account, "grain": grain, "message": "The funnel has not loaded yet. It fills every night."}
    latest = last["d"]
    end = min(end or latest, latest)
    lo = FIRST_DAY                                                             # the table starts here
    frame = {r["day"]: r for r in conn.execute(SQL, {"accounts": accounts, "a": lo, "b": latest}).fetchall() if r["n"] == len(accounts)}
    for r in frame.values():
        if r["n_nc"] != len(accounts):
            r["nc_purchases"] = r["nc_revenue"] = None
        if r["n_mp"] != len(accounts):                                           # an account not loaded that day: a dash, not a partial sum
            r["meta_purchases"] = None
    visitors = {r["day"]: r["new_visitors"] for r in conn.execute(NEW_VISITORS_SQL, {"sources": ["Meta Ads"], "a": lo, "b": latest}).fetchall()}
    show_sessions = account == "all" and not product                             # the pixel has neither ad account nor product
    for d, r in frame.items():
        r["new_visitors"] = visitors.get(d) if show_sessions else None
    months = month_targets(frame, latest)
    best = max(months, key=lambda c: c["m"]["nc_roas"]) if months else None
    goal = next((c for c in months if c["key"] == target), best)                # every column is measured against this one period: the best month unless another is picked
    by_product: dict[str, dict] = {key: {} for key, _ in PRODUCTS}
    for r in conn.execute(PRODUCT_SQL, {"accounts": accounts, "a": lo, "b": latest}).fetchall():
        if r["n"] == len(accounts) and r["day"] in frame:
            row = dict(r)
            if row["n_nc"] != len(accounts):
                row["nc_purchases"] = row["nc_revenue"] = None
            if row["n_mp"] != len(accounts):
                row["meta_purchases"] = None
            by_product[row["product"]][row["day"]] = row

    def split(a, b):
        return {key: column(by_product[key], key, "product", label, a, b) for key, label in PRODUCTS}

    goal_split = split(dt.date.fromisoformat(goal["from"]), dt.date.fromisoformat(goal["to"])) if goal and not product else None
    if product:                                                              # same months, this product's own figures
        frame = by_product[product]
        recompute = lambda c: column(frame, c["key"], "target", c["label"], dt.date.fromisoformat(c["from"]), dt.date.fromisoformat(c["to"]))
        months = [recompute(c) for c in months]
        goal = next((c for c in months if c["key"] == goal["key"]), None) if goal else None
        best_key = best["key"] if best else None
    else:
        best_key = best["key"] if best else None
    cols = []

    def add(key, kind, label, a, b, full_to):
        c = column(frame, key, kind, label, a, b)
        c["closed"] = c["complete"] and b == full_to
        c["is_target"] = bool(goal) and c["from"] == goal["from"] and c["to"] == goal["to"]
        c["drivers"] = drivers(c, goal, goal["label"]) if goal else dict(NO_DRIVERS)
        if not product:
            parts = split(a, b)
            c["products"] = {k: v["m"] for k, v in parts.items()}
            c["bridge"] = bridge(parts, goal_split) if goal_split else None
        cols.append(c)

    for key, label, a, b, full_to in _periods(grain, end, latest):
        if a < FIRST_DAY:
            continue
        add(key, "history", label, a, b, full_to)
    mstart = latest.replace(day=1)
    add("mtd", "recent", "MTD", mstart, latest, latest)
    for n in (7, 3):
        add(f"last{n}", "recent", f"Last {n} Days", latest - dt.timedelta(days=n - 1), latest, latest)
    brief = lambda c: {"key": c["key"], "label": c["label"], "range": c["range"], "from": c["from"], "to": c["to"], "nc_roas": c["m"]["nc_roas"]}
    return {"loaded": True, "account": account, "grain": grain, "columns": cols, "through": latest.isoformat(), "behind": latest < yesterday, "loaded_at": last["at"],
            "hide_rows": [] if show_sessions else list(NC_SESSIONS_ROWS),
            "driver_rows": [{"key": k, "label": label} for k, label, _ in DRIVERS], "target": {**brief(goal), "sums": {k: goal["m"][k] for k in SUMS}} if goal else None, "best": best_key,
            "targets": [brief(c) for c in months], "product": product, "product_rows": [{"key": k, "label": label} for k, label in PRODUCTS],
            "target_products": {k: v["m"] for k, v in goal_split.items()} if goal_split else None}
