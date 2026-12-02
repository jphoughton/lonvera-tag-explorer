"""Funnel view data (/funnel): table funnel_daily, one row per day and Meta ad account from 2025-11-01.

  * Meta (read-only Graph GETs, account level, one row per day): spend, impressions, link clicks, landing page views, adds to cart: the Ads Manager columns, and
    meta_purchases (migration 291: Meta's own purchase count, resolver.pick, returning customers included) for the Meta Conv Rate row.
  * Upstack ad platform feed (/api/query-channel-details, campaign grain, Pacific days): channel.new_customer_purchases and channel.new_customer_purchases_value.
    The feed has no account column, so each campaign is placed by the campaign ids Meta lists for each account over the same window.
    This is NOT the any-click 30-day new-customer basis of the other pages (etl/upstack_daily.py).

  * By product (table funnel_product_daily): the same figures per campaign and day (Meta campaign-level daily rows + the feed's campaign rows), each campaign placed
    in a product by its NAME; a campaign naming no single product is 'mixed'. The feed reports by campaign, so a mixed campaign cannot be split further.

  * Upstack pixel steps by ad source (table funnel_pixel_daily, migration 289): sessions, page views, adds to cart, checkouts started and new visitors (first-time visitors, migration 290) for the sessions whose utm_source is
    Meta Ads or Google Ads, from Upstack /api/query. One definition for both platforms: the only add-to-cart figure Google has here (Google reports none of its own). It feeds the
    Google and Meta + Google views of the Story funnel; the Meta view keeps Meta's own numbers. Written in its own transaction after the Meta part, with its own gap check.

Nightly the trailing 35 days are re-pulled and replaced (Meta and Upstack restate recent days); any gap since 2025-11-01 widens the window, so the first run
backfills by itself. Both pulls finish before the one write transaction: a failure leaves the stored days as they were. Env: META_ACCESS_TOKEN, UPSTACK_API_KEY,
UPSTACK_PIXEL_ID.

    python -m etl.funnel_daily [--since 2025-11-01] [--until YYYY-MM-DD] [--days 35] [--dry-run] [--pixel-only]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time

from . import db, meta_api, upstack_api
from .resolver import pick, pick_atc, pick_clicks, pick_lpv

FIRST_DAY = dt.date(2025, 11, 1)
DAYS = 35
ACTIVE_SPEND = 500                     # a day with more account spend than this and no feed row at all is "not covered", not "no purchases"
FIELDS = "spend,impressions,inline_link_clicks,actions"


PRODUCTS = ("vita-bull", "beef-liver", "boneflex", "mixed")
PRODUCT_NAMES = (("vita-bull", re.compile(r"vita[ _]?l?[ _]?bull|^bull", re.I)), ("beef-liver", re.compile(r"beef[ _]?liver|^liver", re.I)), ("boneflex", re.compile(r"bone[ _]?flex|^bone\b", re.I)))


def classify_product(campaign_name: str) -> str:
    """The one product a campaign name names, else 'mixed' (several products in one campaign, or none named)."""
    hits = [k for k, rx in PRODUCT_NAMES if rx.search(campaign_name or "")]
    return hits[0] if len(hits) == 1 else "mixed"


def month_chunks(since: dt.date, until: dt.date) -> list[tuple[dt.date, dt.date]]:
    out, d = [], since
    while d <= until:
        nxt = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        out.append((d, min(until, nxt - dt.timedelta(days=1))))
        d = nxt
    return out


def _paged(url, params, what) -> list[dict]:
    out = []
    while url:
        j = meta_api.graph_get(url, params, what)
        out += j.get("data", [])
        url, params = (j.get("paging") or {}).get("next"), None
        time.sleep(0.4)
    return out


def _five(r: dict) -> list[float]:
    """[spend, impressions, link clicks, landing page views, adds to cart, Meta purchases]: six values, the name is historical. Purchases = resolver.pick, the same
    action priority as meta_ad_daily.meta_purchases (omni_purchase, else purchase, else the pixel purchase); Meta's attribution, returning customers included."""
    return [float(r.get("spend") or 0), float(r.get("impressions") or 0), pick_clicks(r), pick_lpv(r.get("actions")), pick_atc(r.get("actions")), pick(r.get("actions"))]


def pull_meta(token: str, since: dt.date, until: dt.date) -> tuple[dict, dict]:
    """-> ({(day, account): [spend, impressions, link_clicks, lpv, atc, meta_purchases]}, {campaign_id: (account, product)}, {(day, account, product): the same five}).
    Days without delivery get no entry here (build() zero-fills)."""
    days, campaigns, by_product = {}, {}, {}
    for acct, name in meta_api.ACCOUNTS:
        for a, b in month_chunks(since, until):
            rng = json.dumps({"since": a.isoformat(), "until": b.isoformat()})
            url = f"{meta_api.G}/{acct}/insights"
            for r in _paged(url, {"access_token": token, "level": "account", "time_increment": 1, "limit": 100, "fields": FIELDS, "time_range": rng}, f"funnel {name} {a}..{b}"):
                days[(dt.date.fromisoformat(r["date_start"]), name)] = _five(r)
            for r in _paged(url, {"access_token": token, "level": "campaign", "time_increment": 1, "limit": 500, "fields": "campaign_id,campaign_name," + FIELDS, "time_range": rng}, f"funnel campaigns {name} {a}..{b}"):
                product = classify_product(r.get("campaign_name", ""))
                campaigns[str(r["campaign_id"])] = (name, product)
                key = (dt.date.fromisoformat(r["date_start"]), name, product)
                got = by_product.get(key, [0.0] * 6)
                by_product[key] = [x + y for x, y in zip(got, _five(r))]
    return days, campaigns, by_product


def pull_feed(client: upstack_api.Client, since: dt.date, until: dt.date) -> list[tuple]:
    """Upstack channel rows (upstack_api.channel_rows shape) for since..until, a month at a time."""
    rows = []
    for a, b in month_chunks(since, until):
        rows += upstack_api.channel_rows(client.channel_campaigns(a, b))
    return rows


def build(meta_days: dict, campaigns: dict, feed: list[tuple], since: dt.date, until: dt.date) -> tuple[list[tuple], dict]:
    """Rows for every day x account of the window, plus stats. Feed campaigns Meta lists in neither account are counted in the stats and left out."""
    nc: dict[tuple, list[float]] = {}
    covered: set[dt.date] = set()
    unplaced = [0.0, 0.0]                                                     # spend, new-customer purchases
    for day, cid, _name, spend, _p, _pv, ncp, ncv, _lc in feed:
        covered.add(day)
        acct = (campaigns.get(cid) or (None,))[0]
        if acct is None:
            unplaced = [unplaced[0] + spend, unplaced[1] + ncp]
            continue
        got = nc.setdefault((day, acct), [0.0, 0.0])
        nc[(day, acct)] = [got[0] + ncp, got[1] + ncv]
    rows, uncovered = [], []
    d = since
    while d <= until:
        total_spend = sum(meta_days.get((d, n), [0])[0] for _a, n in meta_api.ACCOUNTS)
        known = d in covered or total_spend <= ACTIVE_SPEND
        if not known:
            uncovered.append(d.isoformat())
        for _acct, name in meta_api.ACCOUNTS:
            m = meta_days.get((d, name), [0.0] * 6)
            v = nc.get((d, name), [0.0, 0.0]) if known else [None, None]
            rows.append((d, name, round(m[0], 2), m[1], m[2], m[3], m[4], v[0], None if v[1] is None else round(v[1], 2), m[5]))
        d += dt.timedelta(days=1)
    return rows, {"unplaced_feed_spend": round(unplaced[0], 2), "unplaced_nc_purchases": unplaced[1], "days_without_feed": uncovered}


def build_products(by_product: dict, campaigns: dict, feed: list[tuple], rows: list[tuple]) -> tuple[list[tuple], dict]:
    """Product rows for every day x account x product of the window (rows = build()'s account rows, which say which days the feed covers), and how far the products'
    spend is from the account totals."""
    nc: dict[tuple, list[float]] = {}
    for day, cid, _name, _spend, _p, _pv, ncp, ncv, _lc in feed:
        if cid in campaigns:
            key = (day, *campaigns[cid])
            got = nc.get(key, [0.0, 0.0])
            nc[key] = [got[0] + ncp, got[1] + ncv]
    out, total, parts = [], 0.0, 0.0
    for r in rows:
        day, account, spend, covered = r[0], r[1], r[2], r[7] is not None
        total += spend
        for product in PRODUCTS:
            m = by_product.get((day, account, product), [0.0] * 6)
            v = nc.get((day, account, product), [0.0, 0.0]) if covered else [None, None]
            parts += m[0]
            out.append((day, account, product, round(m[0], 2), m[1], m[2], m[3], m[4], v[0], None if v[1] is None else round(v[1], 2), m[5]))
    return out, {"product_spend_gap": round(parts - total, 2), "account_spend": round(total, 2)}


def window_start(conn, until: dt.date, days: int) -> dt.date:
    """Trailing `days`, widened back to the first day since FIRST_DAY that is missing or has no feed numbers."""
    since = max(FIRST_DAY, until - dt.timedelta(days=days - 1))
    have = {r[0] for r in conn.execute("SELECT day FROM funnel_daily WHERE day BETWEEN %s AND %s GROUP BY day HAVING count(*) = %s AND count(nc_purchases) = %s",
                                       (FIRST_DAY, until, len(meta_api.ACCOUNTS), len(meta_api.ACCOUNTS))).fetchall()}
    by_product = {r[0] for r in conn.execute("SELECT day FROM funnel_product_daily WHERE day BETWEEN %s AND %s GROUP BY day HAVING count(*) = %s",
                                             (FIRST_DAY, until, len(meta_api.ACCOUNTS) * len(PRODUCTS))).fetchall()}
    d = FIRST_DAY
    while d < since:
        if d not in have or d not in by_product:
            return d
        d += dt.timedelta(days=1)
    return since


def write(conn, rows: list[tuple], since: dt.date, until: dt.date, product_rows: list[tuple] | None = None) -> None:
    conn.execute("DELETE FROM funnel_daily WHERE day BETWEEN %s AND %s", (since, until))
    db.bulk_copy(conn, "funnel_daily", ["day", "account", "spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts", "nc_purchases", "nc_revenue", "meta_purchases"], rows)
    conn.execute("DELETE FROM funnel_product_daily WHERE day BETWEEN %s AND %s", (since, until))
    db.bulk_copy(conn, "funnel_product_daily", ["day", "account", "product", "spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts", "nc_purchases", "nc_revenue", "meta_purchases"], product_rows or [])


def run(conn, token: str, client: upstack_api.Client, since: dt.date, until: dt.date, dry_run: bool = False) -> tuple[list[tuple], dict]:
    meta_days, campaigns, by_product = pull_meta(token, since, until)
    if not meta_days:
        raise db.JobFailed(f"Meta returned no days for {since}..{until}: refusing to replace the stored days with zeros")
    feed = pull_feed(client, since, until)
    rows, stats = build(meta_days, campaigns, feed, since, until)
    product_rows, gap = build_products(by_product, campaigns, feed, rows)
    stats.update(gap)
    if abs(gap["product_spend_gap"]) > max(50.0, 0.005 * gap["account_spend"]):
        raise db.JobFailed(f"campaign rows differ from the account totals by ${gap['product_spend_gap']:,.2f} of ${gap['account_spend']:,.2f}: nothing written")
    if len(stats["days_without_feed"]) > 3:
        raise db.JobFailed(f"Upstack feed is missing {len(stats['days_without_feed'])} days with Meta spend ({stats['days_without_feed'][:5]} ...): nothing written")
    if not dry_run:
        with conn.transaction():
            write(conn, rows, since, until, product_rows)
    return rows, stats


PIXEL_SOURCES = ("Meta Ads", "Google Ads")
PIXEL_MEASURES = ("tracked.sessions", "tracked.page_views", "tracked.add_to_carts", "tracked.initiate_checkouts", "tracked.new_visitors")


def pull_pixel(client: upstack_api.Client, since: dt.date, until: dt.date) -> dict[tuple, list[float]]:
    """{(day, source): [sessions, page_views, add_to_carts, initiate_checkouts, new_visitors]} for Meta Ads and Google Ads, a month at a time (Upstack /api/query, dimension utm_source)."""
    out: dict[tuple, list[float]] = {}
    for a, b in month_chunks(since, until):
        body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": a.isoformat(), "end": b.isoformat()},
                "measures": [{"measure": m} for m in PIXEL_MEASURES], "dimensions": ["utm_source"]}
        res = client.post("/api/query", body, f"pixel funnel {a}..{b}").get("results") or []
        for p in ((res[0].get("data") or {}).get("primary") or []) if res else []:
            if p.get("utm_source") in PIXEL_SOURCES:
                out[(dt.date.fromisoformat(str(p["dt"])[:10]), p["utm_source"])] = [upstack_api.num(p.get(m)) for m in PIXEL_MEASURES]
    return out


def build_pixel(got: dict, since: dt.date, until: dt.date) -> list[tuple]:
    """A row for every day x source of the window. A day a source has nothing is a real zero only when the source has other days in the window: a source with no days at
    all, or a Meta Ads source with fewer than 90% of the window's days, means the pull is broken and fails the job (nothing is written)."""
    days = (until - since).days + 1
    for src in PIXEL_SOURCES:
        have = sum(1 for (_d, s) in got if s == src)
        if not have or (src == "Meta Ads" and have < 0.9 * days):
            raise db.JobFailed(f"Upstack pixel returned {have} of {days} days for {src} ({since}..{until}): nothing written")
    rows, d = [], since
    while d <= until:
        for src in PIXEL_SOURCES:
            rows.append((d, src, *got.get((d, src), [0.0] * len(PIXEL_MEASURES))))
        d += dt.timedelta(days=1)
    return rows


def pixel_window_start(conn, until: dt.date, days: int) -> dt.date:
    """Trailing `days`, widened back to the first day since FIRST_DAY that is missing a source."""
    since = max(FIRST_DAY, until - dt.timedelta(days=days - 1))
    have = {r[0] for r in conn.execute("SELECT day FROM funnel_pixel_daily WHERE day BETWEEN %s AND %s GROUP BY day HAVING count(*) = %s", (FIRST_DAY, until, len(PIXEL_SOURCES))).fetchall()}
    d = FIRST_DAY
    while d < since:
        if d not in have:
            return d
        d += dt.timedelta(days=1)
    return since


def run_pixel(conn, client: upstack_api.Client, since: dt.date, until: dt.date, dry_run: bool = False) -> list[tuple]:
    rows = build_pixel(pull_pixel(client, since, until), since, until)
    if not dry_run:
        with conn.transaction():
            conn.execute("DELETE FROM funnel_pixel_daily WHERE day BETWEEN %s AND %s", (since, until))
            db.bulk_copy(conn, "funnel_pixel_daily", ["day", "source", "sessions", "page_views", "add_to_carts", "initiate_checkouts", "new_visitors"], rows)
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--days", type=int, default=DAYS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pixel-only", action="store_true", help="only the Upstack pixel steps (backfill from --since)")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(meta_api.PT).date() - dt.timedelta(days=1)
    try:
        with db.JobRun("funnel_daily") as job, db.connect(autocommit=True) as conn:
            client = upstack_api.Client()
            if a.pixel_only:
                since = a.since or pixel_window_start(conn, until, a.days)
                prows = run_pixel(conn, client, since, until, a.dry_run)
                job.stats = {"pixel_only": True, "since": since.isoformat(), "until": until.isoformat(), "dry_run": a.dry_run}
                job.rows_written, job.data_through = (0 if a.dry_run else len(prows)), until
            else:
                since = a.since or window_start(conn, until, a.days)
                rows, stats = run(conn, meta_api.get_token(), client, since, until, a.dry_run)
                psince = a.since or pixel_window_start(conn, until, a.days)
                prows = run_pixel(conn, client, psince, until, a.dry_run)
                job.stats = {**stats, "since": since.isoformat(), "until": until.isoformat(), "pixel_since": psince.isoformat(), "pixel_rows": len(prows), "dry_run": a.dry_run}
                job.rows_written, job.data_through = (0 if a.dry_run else len(rows) + len(prows)), until
    except Exception as e:                                                    # noqa: BLE001
        db.log("funnel_daily FAILED:", db.scrub(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
