"""The funnel on /landing-pages: table lp_funnel_daily (migration 303), one row per (Pacific day, product), from Upstack only. Both checkouts are combined.

  spend      all products: channel.spend. A product: channel.spend x its named Meta spend / all named Meta spend, where Meta spend is named by ad set name, then campaign name
             (so Google and mixed-product ad sets are shared out in proportion);
  sessions   sessions that viewed one of the product's landing paths (all paths in one query, so a session counts once);
  atc        of those sessions, the ones that then added to cart (on Checkout Champ this mostly records the checkout page loading);
  checkouts  of those sessions, Shopify checkout starts plus Checkout Champ checkout page views;
  purchases  new customers who bought within 1 day of viewing a path (visitor link);
  aov        the day's store-wide new-customer order value (orders.new_customer_total_aov).
Session counts do not add across longer Upstack ranges, so every day is asked by itself. Upstack allows 30 funnel queries a minute.

    python -m etl.lp_funnel [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--today] [--dry-run]

Default: the last 3 full days (they still restate). --today: the Pacific day so far (hourly `live` service). Needs page_visits_daily, DATABASE_URL, UPSTACK_API_KEY, UPSTACK_PIXEL_ID.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from zoneinfo import ZoneInfo

from app import landing_view as lv

from . import db, upstack_api
from . import landing_funnel as lf

JOB = "lp_funnel"
RECENT_DAYS = 3
PATH_DAYS = 7                       # a day with no page visits loaded yet (today) takes the landing paths of the days before it
TOTAL = "all"
PRODUCTS = ("beef-liver", "vita-bull", "boneflex")
NAMES = (("vita-belle", r"vital?[ _-]*belle"), ("vita-bull", r"vital?[ _-]*bull"), ("boneflex", r"bone[ _-]*flex"), ("beef-liver", r"liver"))
COLUMNS = ["day", "product", "spend", "sessions", "atc", "checkouts", "purchases", "aov"]


def named_product(adset: str, campaign: str) -> str | None:
    """The product an ad set's name says, else its campaign's. A mixed-product ad set (All_...) in a mixed campaign names none."""
    for name in (adset, campaign):
        for slug, rx in NAMES:
            if re.search(rx, name or "", re.I):
                return slug
    return None


def allocate(channel_spend: float, rows: list[dict]) -> dict[str, float]:
    """{all and each product: spend} for one day from the campaign x ad set Meta rows."""
    named: dict[str, float] = {}
    for r in rows:
        slug = named_product(r.get("adsetName") or "", r.get("campaignName") or "")
        if slug:
            named[slug] = named.get(slug, 0.0) + upstack_api.num(r.get("meta.spend"))
    total = sum(named.values())
    out = {TOTAL: channel_spend}
    for slug in PRODUCTS:
        out[slug] = channel_spend * named.get(slug, 0.0) / total if total else 0.0
    return out


def _query(client, day: dt.date, measures: list[str], dimensions: list[str] | None = None) -> list[dict]:
    body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": day.isoformat(), "end": day.isoformat()},
            "measures": [{"measure": m} for m in measures]}
    if dimensions:
        body["dimensions"] = dimensions
    res = client.post("/api/query", body, f"{day} {measures[0]}").get("results") or []
    return ((res[0].get("data") or {}).get("primary") or []) if res else []


def money(client, day: dt.date) -> tuple[dict[str, float], float | None]:
    """({product: spend}, store-wide new-customer order value) of one day."""
    tot = _query(client, day, ["channel.spend", "orders.new_customer_total_aov"])
    rows = _query(client, day, ["meta.spend"], ["campaign", "adset"])
    spend = upstack_api.num(tot[0].get("channel.spend")) if tot else 0.0
    if not spend or not rows:
        raise upstack_api.UpstackError(f"{day}: Upstack returned no spend")
    return allocate(spend, rows), upstack_api.num(tot[0].get("orders.new_customer_total_aov")) or None


def landing_paths(visits: dict[str, int], rules, names) -> dict[str, list[str]]:
    """{all and each product: its landing paths}, checkout addresses excluded (lf.plan's total and product rows)."""
    out: dict[str, list[str]] = {}
    for t in lf.plan(visits, rules, names, lambda p: None):
        if t["level"] == "total":
            out[TOTAL] = t["paths"]
        elif t["level"] == "product" and t["product"] in PRODUCTS:
            out[t["product"]] = t["paths"]
    return out


def counts(funnels: lf.Funnels, day: dt.date, product: str, paths: list[str]) -> tuple[int, int, int, int]:
    """(sessions, add to carts, checkout starts, new-customer purchases) of one product and day."""
    view = lf._view(paths)
    ask = lambda then: funnels.counts(day, day, view, then, link="session")
    sessions, atc = ask({"eventName": "add_to_cart"})
    started = ask(lf.SHOP_START)[1] + ask(lf.champ_checkout_step(None if product == TOTAL else product))[1]
    bought = funnels.counts(day, day, view, {"eventName": "purchase"}, [lf.NEW])[1]
    return sessions, atc, started, bought


def paths_for(conn, rules, names, day: dt.date) -> dict[str, list[str]]:
    sql = "SELECT path, sum(visits) FROM page_visits_daily WHERE day BETWEEN %s AND %s GROUP BY path"
    got = conn.execute(sql, (day, day)).fetchall() or conn.execute(sql, (day - dt.timedelta(days=PATH_DAYS), day)).fetchall()
    return landing_paths({r[0]: int(r[1]) for r in got}, rules, names)


def pull_day(conn, funnels: lf.Funnels, rules, names, day: dt.date) -> list[tuple]:
    spend, aov = money(funnels.client, day)
    paths = paths_for(conn, rules, names, day)
    if TOTAL not in paths:
        raise upstack_api.UpstackError(f"{day}: no landing paths (page_visits_daily is empty for these days)")
    rows = []
    for product in (TOTAL, *PRODUCTS):
        got = counts(funnels, day, product, paths[product]) if paths.get(product) else (0, 0, 0, 0)
        rows.append((day, product, round(spend[product], 2), *got, None if aov is None else round(aov, 4)))
    if not rows[0][3]:
        raise upstack_api.UpstackError(f"{day}: Upstack returned no sessions at all")
    return rows


def write(conn, day: dt.date, rows: list[tuple]) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM lp_funnel_daily WHERE day = %s", (day,))
        db.bulk_copy(conn, "lp_funnel_daily", COLUMNS, rows)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--today", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    today = dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date()
    until = today if a.today else a.until or today - dt.timedelta(days=1)
    since = today if a.today else a.since or until - dt.timedelta(days=RECENT_DAYS - 1)
    with db.JobRun(JOB + ("_today" if a.today else "")) as job, db.connect(autocommit=True) as conn:
        rules, names = lf.rules_from_db(conn)
        funnels = lf.Funnels(upstack_api.Client())
        failed, total, day = [], 0, until
        while day >= since:
            try:
                rows = pull_day(conn, funnels, rules, names, day)
            except upstack_api.UpstackError as e:
                failed.append(f"{day}: {e}"[:200])
            else:
                if not a.dry_run:
                    write(conn, day, rows)
                total += len(rows)
                for r in rows:
                    db.log(f"[{JOB}] {r[0]} {r[1]:<10} spend={r[2]:.0f} sessions={r[3]} atc={r[4]} checkouts={r[5]} purchases={r[6]} aov={r[7]}")
            day -= dt.timedelta(days=1)
        job.stats = {"since": since.isoformat(), "until": until.isoformat(), "calls": funnels.client.calls, "failed": failed[:5], "dry_run": a.dry_run}
        job.rows_written, job.data_through = 0 if a.dry_run else total, until
        if failed:
            raise db.JobFailed(f"{len(failed)} day(s) failed ({failed[:2]}); the others were written")


if __name__ == "__main__":
    main()
