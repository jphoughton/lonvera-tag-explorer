"""Upstack counts for the new-customer conversion view (/nc-conversion): table nc_funnel_values (migration 301), source 'upstack'.

  visitors   people who viewed any page (all) or one of the product's landing pages;
  reached    people who viewed a checkout page: Checkout Champ (a shop.lonvera.com address containing "checkout"), Shopify (an address containing /checkouts/), either;
  shipping   people with Upstack's add_shipping_info event on that checkout;
  payment    people with add_payment_info on the Shopify checkout only (on Checkout Champ it fires when the page loads, so it is not a step);
  purchase   new-customer orders (orders.new_customers) per Pacific day: all, Checkout Champ (Shopify source 322223865857), Shopify checkout (source web). Additive over days.
People counts are asked for each period as it is (day, Monday week, month): they do not add. Shopify checkout addresses do not say the product, so Shopify steps exist for all products only.
Pacific days. Upstack allows 30 queries a minute.

    python -m etl.nc_funnel [--until YYYY-MM-DD] [--backfill] [--check] [--dry-run]

Default: periods that include any of the last 3 days. --backfill: every period the view shows. --check: ask Upstack again for the stored last full week and print stored against fresh (writes nothing).
"""
from __future__ import annotations

import argparse
import datetime as dt
from zoneinfo import ZoneInfo

from app import landing_view as lv
from app import nc_conversion as nc

from . import db, upstack_api
from .landing_funnel import Funnels, _view, rules_from_db

JOB = "nc_funnel"
RECENT_DAYS = 3
SHOP_CHECKOUT = {"field": "events.page_path", "op": "contains", "value": "/checkouts/"}
CHAMP_HOST = {"field": "events.page_host", "op": "equals", "value": "shop.lonvera.com"}
CHAMP_PATHS = {"beef-liver": ("/bl/checkout", "/checkout/bl-"), "vita-bull": ("/vb/checkout", "/checkout/not-getting"), "boneflex": ("/bf/checkout",)}
SOURCES = {"all": None, "champ": "322223865857", "shopify": "web"}
PURCHASE_COLS = ("grain", "period_start", "data_to", "product", "checkout", "source", "step", "value")


def champ_where(product: str) -> dict:
    if product == "all":
        return {"and": [CHAMP_HOST, {"field": "events.page_path", "op": "contains", "value": "checkout"}]}
    return {"and": [CHAMP_HOST, {"or": [{"field": "events.page_path", "op": "starts_with", "value": p} for p in CHAMP_PATHS[product]]}]}


def steps(product: str, landing_paths: list[str]) -> list[tuple[str, str, dict]]:
    """[(checkout, step, funnel step)] to ask for one product."""
    out = []
    if product == "all":
        out.append(("all", "visitors", {"eventName": "page_view"}))
    elif landing_paths:
        out.append(("all", "visitors", _view(landing_paths)))
    champ = {"eventName": "page_view", "where": champ_where(product)}
    out.append(("champ", "reached", champ))
    out.append(("champ", "shipping", {"eventName": "add_shipping_info", "where": champ_where(product)}))
    if product == "all":
        shop = {"and": [SHOP_CHECKOUT]}
        out.append(("shopify", "reached", {"eventName": "page_view", "where": shop}))
        out.append(("shopify", "shipping", {"eventName": "add_shipping_info", "where": shop}))
        out.append(("shopify", "payment", {"eventName": "add_payment_info", "where": shop}))
        out.append(("all", "reached", {"eventName": "page_view", "where": {"or": [champ_where("all"), shop]}}))
    return out


def landing_paths(conn, rules, lo: dt.date, hi: dt.date) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for (path,) in conn.execute("SELECT path FROM page_visits_daily WHERE day BETWEEN %s AND %s GROUP BY path HAVING sum(visits) >= 20 ORDER BY path", (lo, hi)).fetchall():
        if path.startswith("/") and rules.is_landing(path) and lv.checkout_slug(path) is None:
            out.setdefault(rules.product(path), []).append(path)
    return out


def people(funnels: Funnels, lo, hi, step: dict) -> int:
    return funnels.counts(lo, hi, step, step)[0]


def pull_period(conn, funnels: Funnels, rules, grain: str, lo: dt.date, hi: dt.date) -> list[tuple]:
    paths = landing_paths(conn, rules, lo, hi)
    rows = []
    for product, _ in nc.PRODUCTS:
        for checkout, step, spec in steps(product, paths.get(product, [])):
            rows.append((grain, lo, hi, product, checkout, "upstack", step, people(funnels, lo, hi, spec)))
    if not any(r[7] for r in rows):
        raise upstack_api.UpstackError(f"funnel {lo}..{hi}: Upstack returned no people at all")
    return rows


def pull_purchases(client, since: dt.date, until: dt.date) -> list[tuple]:
    rows = []
    for checkout, source in SOURCES.items():
        d = since
        while d <= until:
            e = min(d + dt.timedelta(days=59), until)
            body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": d.isoformat(), "end": e.isoformat()},
                    "measures": [{"measure": "orders.new_customers"}]}
            if source:
                body["filters"] = {"and": [{"field": "orders.source_name", "op": "equals", "value": source}]}
            res = client.post("/api/query", body, f"new customers {checkout} {d}..{e}").get("results") or []
            for p in ((res[0].get("data") or {}).get("primary") or []) if res else []:
                day = dt.date.fromisoformat(str(p["dt"])[:10])
                rows.append(("day", day, day, "all", checkout, "upstack", "purchase", int(upstack_api.num(p.get("orders.new_customers")))))
            d = e + dt.timedelta(days=1)
    return rows


def check_purchases(rows: list[tuple]) -> None:
    """The source filter must have been applied: a checkout can never exceed all orders of the day."""
    by = {(r[1], r[4]): r[7] for r in rows}
    bad = [d for (d, c), v in by.items() if c != "all" and v > by.get((d, "all"), 0)]
    both = [d for d in {k[0] for k in by} if by.get((d, "champ"), 0) and by.get((d, "champ")) == by.get((d, "all")) == by.get((d, "shopify"))]
    if bad or len(both) > 2:
        raise upstack_api.UpstackError(f"new-customer orders by checkout look unfiltered ({len(bad)} days above the total, {len(both)} days with all three equal)")


def write(conn, rows: list[tuple]) -> None:
    keys = {(r[0], r[1], r[5], r[6] == "purchase") for r in rows}
    with conn.transaction():
        for grain, start, source, purchase in keys:
            conn.execute(f"DELETE FROM nc_funnel_values WHERE grain = %s AND period_start = %s AND source = %s AND step {'=' if purchase else '<>'} 'purchase'", (grain, start, source))
        db.bulk_copy(conn, "nc_funnel_values", list(PURCHASE_COLS), rows)


def wanted(until: dt.date, backfill: bool, stored: dict) -> list[tuple[str, dt.date, dt.date]]:
    """Periods to ask for: all not yet stored to their end when backfilling, else those that touch the last RECENT_DAYS days."""
    out = []
    for grain in nc.GRAINS:
        for lo, hi in nc.periods(grain, until):
            if stored.get((grain, lo)) == hi and (backfill or hi < until - dt.timedelta(days=RECENT_DAYS - 1)):
                continue
            if backfill or hi >= until - dt.timedelta(days=RECENT_DAYS - 1):
                out.append((grain, lo, hi))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date() - dt.timedelta(days=1)
    if a.check:
        with db.connect(autocommit=True) as conn:
            rules, _ = rules_from_db(conn)
            lo, hi = [p for p in nc.periods("week", until) if p[1] == p[0] + dt.timedelta(days=6)][-1]
            funnels = Funnels(upstack_api.Client())
            stored = {(r[0], r[1], r[2]): r[3] for r in conn.execute("SELECT product, checkout, step, value FROM nc_funnel_values WHERE grain = 'week' AND period_start = %s AND source = 'upstack'", (lo,)).fetchall()}
            for r in pull_period(conn, funnels, rules, "week", lo, hi):
                db.log(f"[{JOB}] check week {lo} {r[3]:<10} {r[4]:<7} {r[6]:<9} stored={stored.get((r[3], r[4], r[6]))} fresh={r[7]}")
            fresh = pull_purchases(funnels.client, lo, hi)
            for checkout in SOURCES:
                s = conn.execute("SELECT sum(value) FROM nc_funnel_values WHERE source = 'upstack' AND step = 'purchase' AND checkout = %s AND period_start BETWEEN %s AND %s", (checkout, lo, hi)).fetchone()[0]
                db.log(f"[{JOB}] check week {lo} all        {checkout:<7} purchase  stored={s} fresh={sum(r[7] for r in fresh if r[4] == checkout)}")
        return
    with db.JobRun(JOB) as job, db.connect(autocommit=True) as conn:
        rules, _ = rules_from_db(conn)
        funnels = Funnels(upstack_api.Client())
        stored = {(r[0], r[1]): r[2] for r in conn.execute("SELECT grain, period_start, max(data_to) FROM nc_funnel_values WHERE source = 'upstack' AND step <> 'purchase' GROUP BY 1, 2").fetchall()}
        failed, total = [], 0
        try:
            first = nc.FIRST_DAY if a.backfill else until - dt.timedelta(days=13)
            rows = pull_purchases(funnels.client, first, until)
            check_purchases(rows)
            if not a.dry_run:
                write(conn, rows)
            total += len(rows)
        except upstack_api.UpstackError as e:
            failed.append(f"purchases: {e}"[:200])
        todo = wanted(until, a.backfill, stored)
        for grain, lo, hi in todo:
            try:
                rows = pull_period(conn, funnels, rules, grain, lo, hi)
            except upstack_api.UpstackError as e:
                failed.append(f"{grain} {lo}: {e}"[:200])
                continue
            if not a.dry_run:
                write(conn, rows)
            total += len(rows)
            db.log(f"[{JOB}] {grain} {lo}..{hi}: {len(rows)} rows, {funnels.client.calls} calls so far")
        job.stats = {"until": until.isoformat(), "periods": len(todo), "calls": funnels.client.calls, "failed": failed[:5], "dry_run": a.dry_run}
        job.rows_written, job.data_through = 0 if a.dry_run else total, until
        if failed:
            raise db.JobFailed(f"{len(failed)} pull(s) failed ({failed[:2]}); the others were written")


if __name__ == "__main__":
    main()
