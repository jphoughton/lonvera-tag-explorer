"""Upstack counts for the NC conversion page (/nc-conversion): table nc_funnel_values (migration 301), source 'upstack'. The page reads nothing else.

  visitors      people who viewed any page (all) or one of the product's landing pages;
  reached       people who viewed a checkout page: Checkout Champ (a shop.lonvera.com address containing "checkout"), Shopify (an address containing /checkouts/), either;
  shipping      people with Upstack's add_shipping_info event on that checkout;
  payment       people with add_payment_info on the Shopify checkout only (on Checkout Champ it fires when the page loads, so it is not a step);
  purchase      new-customer orders (orders.new_customers) per Pacific day: all, Checkout Champ (order source 322223865857), Shopify checkout (source web);
  purchase_tied one product only: people who reached that product's Checkout Champ page and then bought as a new customer within 1 day;
  spend_cents, clicks   meta.spend and meta.outbound_clicks per day, all and by product (campaign name).
People counts are asked for each period as it is (day, Monday week, month): they do not add. Orders, spend and clicks add over days. Pacific days. Upstack allows 30 queries a minute.

    python -m etl.nc_funnel [--until YYYY-MM-DD] [--backfill] [--today] [--tied] [--platform] [--check] [--dry-run]

Default: periods that include any of the last 3 days. --backfill: every period the view shows that is not stored. --today: the Pacific day so far (hourly `live` service).
--platform: only spend and clicks since the first day. --tied: only purchase_tied of every period. --check: ask Upstack again for the stored last full week (writes nothing).
"""
from __future__ import annotations

import argparse
import datetime as dt
import time
from zoneinfo import ZoneInfo

from app import landing_view as lv
from app import nc_conversion as nc
from etl.funnel_daily import classify_product

from . import db, upstack_api
from .landing_funnel import NEW, Funnels, _view, rules_from_db

JOB = "nc_funnel"
RECENT_DAYS = 3
SHOP_CHECKOUT = {"field": "events.page_path", "op": "contains", "value": "/checkouts/"}
CHAMP_HOST = {"field": "events.page_host", "op": "equals", "value": "shop.lonvera.com"}
CHAMP_PATHS = {"beef-liver": ("/bl/checkout", "/checkout/bl-"), "vita-bull": ("/vb/checkout", "/checkout/not-getting"), "boneflex": ("/bf/checkout",)}
SOURCES = {"all": None, "champ": "322223865857", "shopify": "web"}
PEOPLE_STEPS = ("visitors", "reached", "shipping", "payment", "purchase_tied")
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


def pull_tied(funnels: Funnels, grain: str, lo: dt.date, hi: dt.date) -> list[tuple]:
    return [(grain, lo, hi, product, "champ", "upstack", "purchase_tied", funnels.counts(lo, hi, {"eventName": "page_view", "where": champ_where(product)}, {"eventName": "purchase"}, [NEW])[1])
            for product, _ in nc.PRODUCTS if product != "all"]


def pull_platform(client, since: dt.date, until: dt.date, pace: float = 2.2) -> list[tuple]:
    """Meta spend and outbound clicks as Upstack delivers them, one day per request, by campaign: all products and each product by campaign name."""
    rows, d = [], since
    while d <= until:
        body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": d.isoformat(), "end": d.isoformat()},
                "dimensions": ["campaign"], "measures": [{"measure": "meta.spend"}, {"measure": "meta.outbound_clicks"}]}
        res = client.post("/api/query", body, f"spend and clicks {d}").get("results") or []
        got = ((res[0].get("data") or {}).get("primary") or []) if res else []
        if not got:
            raise upstack_api.UpstackError(f"spend and clicks {d}: Upstack returned no campaign")
        sums = {product: [0.0, 0.0] for product, _ in nc.PRODUCTS}
        for p in got:
            name = p.get("campaignName") or p.get("campaign") or ""
            for product in {"all", classify_product(name)} & set(sums):
                sums[product][0] += upstack_api.num(p.get("meta.spend"))
                sums[product][1] += upstack_api.num(p.get("meta.outbound_clicks"))
        for product, (spend, clicks) in sums.items():
            rows.append(("day", d, d, product, "all", "upstack", "spend_cents", int(round(spend * 100))))
            rows.append(("day", d, d, product, "all", "upstack", "clicks", int(round(clicks))))
        d += dt.timedelta(days=1)
        time.sleep(pace)
    return rows


def pull_period(conn, funnels: Funnels, rules, grain: str, lo: dt.date, hi: dt.date) -> list[tuple]:
    paths = landing_paths(conn, rules, lo, hi) or landing_paths(conn, rules, hi - dt.timedelta(days=7), hi)   # today has no page visits yet
    rows = []
    for product, _ in nc.PRODUCTS:
        for checkout, step, spec in steps(product, paths.get(product, [])):
            rows.append((grain, lo, hi, product, checkout, "upstack", step, people(funnels, lo, hi, spec)))
    if not any(r[7] for r in rows):
        raise upstack_api.UpstackError(f"funnel {lo}..{hi}: Upstack returned no people at all")
    return rows + pull_tied(funnels, grain, lo, hi)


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
    """Replace exactly what was pulled: per (grain, period start), the steps present in `rows`."""
    keys: dict[tuple, set] = {}
    for r in rows:
        keys.setdefault((r[0], r[1]), set()).add(r[6])
    with conn.transaction():
        for (grain, start), steps_ in keys.items():
            conn.execute("DELETE FROM nc_funnel_values WHERE grain = %s AND period_start = %s AND source = 'upstack' AND step = ANY(%s)", (grain, start, sorted(steps_)))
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
    ap.add_argument("--today", action="store_true")
    ap.add_argument("--tied", action="store_true")
    ap.add_argument("--platform", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date() - dt.timedelta(days=1)
    if a.check:
        with db.connect(autocommit=True) as conn:
            rules, _ = rules_from_db(conn)
            lo, hi = [p for p in nc.periods("week", until) if p[1] == p[0] + dt.timedelta(days=6)][-1]
            funnels = Funnels(upstack_api.Client())
            stored = {(r[0], r[1], r[2]): r[3] for r in conn.execute("SELECT product, checkout, step, value FROM nc_funnel_values WHERE grain = 'week' AND period_start = %s AND source = 'upstack' AND step IN ('visitors', 'reached', 'shipping', 'payment', 'purchase_tied')", (lo,)).fetchall()}
            for r in pull_period(conn, funnels, rules, "week", lo, hi):
                db.log(f"[{JOB}] check week {lo} {r[3]:<10} {r[4]:<7} {r[6]:<9} stored={stored.get((r[3], r[4], r[6]))} fresh={r[7]}")
            fresh = pull_purchases(funnels.client, lo, hi)
            for checkout in SOURCES:
                s = conn.execute("SELECT sum(value) FROM nc_funnel_values WHERE source = 'upstack' AND step = 'purchase' AND checkout = %s AND period_start BETWEEN %s AND %s", (checkout, lo, hi)).fetchone()[0]
                db.log(f"[{JOB}] check week {lo} all        {checkout:<7} purchase  stored={s} fresh={sum(r[7] for r in fresh if r[4] == checkout)}")
        return
    today = dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date()
    if a.today:
        until = today
    with db.JobRun(JOB + ("_today" if a.today else "")) as job, db.connect(autocommit=True) as conn:
        rules, _ = rules_from_db(conn)
        funnels = Funnels(upstack_api.Client())
        failed, total = [], 0

        def run(label, pull):
            nonlocal total
            try:
                rows = pull()
            except upstack_api.UpstackError as e:
                failed.append(f"{label}: {e}"[:200])
                return
            if rows and not a.dry_run:
                write(conn, rows)
            total += len(rows)
            db.log(f"[{JOB}] {label}: {len(rows)} rows, {funnels.client.calls} calls so far")

        def purchases(since):
            rows = pull_purchases(funnels.client, since, until)
            check_purchases(rows)
            return rows

        if a.tied:
            todo = [(g, lo, hi) for g in nc.GRAINS for lo, hi in nc.periods(g, until)]
            for grain, lo, hi in todo:
                run(f"tied {grain} {lo}", lambda: pull_tied(funnels, grain, lo, hi))
        elif a.platform:
            todo = []
            run("spend and clicks", lambda: pull_platform(funnels.client, nc.FIRST_DAY, until))
        else:
            first = until if a.today else nc.FIRST_DAY if a.backfill else until - dt.timedelta(days=13)
            run("new customers", lambda: purchases(first))
            run("spend and clicks", lambda: pull_platform(funnels.client, until if a.today else until - dt.timedelta(days=13), until))
            if a.today:
                todo = [("day", today, today)]
            else:
                stored = {(r[0], r[1]): r[2] for r in conn.execute("SELECT grain, period_start, max(data_to) FROM nc_funnel_values WHERE source = 'upstack' AND step = 'reached' GROUP BY 1, 2").fetchall()}
                todo = wanted(until, a.backfill, stored)
            for grain, lo, hi in todo:
                run(f"{grain} {lo}..{hi}", lambda: pull_period(conn, funnels, rules, grain, lo, hi))
        job.stats = {"until": until.isoformat(), "periods": len(todo), "calls": funnels.client.calls, "failed": failed[:5], "dry_run": a.dry_run}
        job.rows_written, job.data_through = 0 if a.dry_run else total, until
        if failed:
            raise db.JobFailed(f"{len(failed)} pull(s) failed ({failed[:2]}); the others were written")


if __name__ == "__main__":
    main()
