"""Funnel view data (/funnel): table funnel_daily, one row per day and Meta ad account from 2026-01-01.

  * Meta (read-only Graph GETs, account level, one row per day): spend, impressions, link clicks, landing page views, adds to cart: the Ads Manager columns.
  * Upstack ad platform feed (/api/query-channel-details, campaign grain, Pacific days): channel.new_customer_purchases and channel.new_customer_purchases_value.
    The feed has no account column, so each campaign is placed by the campaign ids Meta lists for each account over the same window.
    This is NOT the any-click 30-day new-customer basis of the other pages (etl/upstack_daily.py).

Nightly the trailing 35 days are re-pulled and replaced (Meta and Upstack restate recent days); any gap since 2026-01-01 widens the window, so the first run
backfills by itself. Both pulls finish before the one write transaction: a failure leaves the stored days as they were. Env: META_ACCESS_TOKEN, UPSTACK_API_KEY,
UPSTACK_PIXEL_ID.

    python -m etl.funnel_daily [--since 2026-01-01] [--until YYYY-MM-DD] [--days 35] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time

from . import db, meta_api, upstack_api
from .resolver import pick_atc, pick_clicks, pick_lpv

FIRST_DAY = dt.date(2026, 1, 1)
DAYS = 35
ACTIVE_SPEND = 500                     # a day with more account spend than this and no feed row at all is "not covered", not "no purchases"
FIELDS = "spend,impressions,inline_link_clicks,actions"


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


def pull_meta(token: str, since: dt.date, until: dt.date) -> tuple[dict, dict]:
    """-> ({(day, account): [spend, impressions, link_clicks, lpv, atc]}, {campaign_id: account}). Days without delivery get no entry here (build() zero-fills)."""
    days, campaigns = {}, {}
    for acct, name in meta_api.ACCOUNTS:
        for a, b in month_chunks(since, until):
            rng = json.dumps({"since": a.isoformat(), "until": b.isoformat()})
            url = f"{meta_api.G}/{acct}/insights"
            for r in _paged(url, {"access_token": token, "level": "account", "time_increment": 1, "limit": 100, "fields": FIELDS, "time_range": rng}, f"funnel {name} {a}..{b}"):
                days[(dt.date.fromisoformat(r["date_start"]), name)] = [float(r.get("spend") or 0), float(r.get("impressions") or 0),
                                                                         pick_clicks(r), pick_lpv(r.get("actions")), pick_atc(r.get("actions"))]
            for r in _paged(url, {"access_token": token, "level": "campaign", "limit": 500, "fields": "campaign_id,spend", "time_range": rng}, f"funnel campaigns {name} {a}..{b}"):
                campaigns[str(r["campaign_id"])] = name
    return days, campaigns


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
        acct = campaigns.get(cid)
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
            m = meta_days.get((d, name), [0.0] * 5)
            v = nc.get((d, name), [0.0, 0.0]) if known else [None, None]
            rows.append((d, name, round(m[0], 2), m[1], m[2], m[3], m[4], v[0], None if v[1] is None else round(v[1], 2)))
        d += dt.timedelta(days=1)
    return rows, {"unplaced_feed_spend": round(unplaced[0], 2), "unplaced_nc_purchases": unplaced[1], "days_without_feed": uncovered}


def window_start(conn, until: dt.date, days: int) -> dt.date:
    """Trailing `days`, widened back to the first day since FIRST_DAY that is missing or has no feed numbers."""
    since = max(FIRST_DAY, until - dt.timedelta(days=days - 1))
    have = {r[0] for r in conn.execute("SELECT day FROM funnel_daily WHERE day BETWEEN %s AND %s GROUP BY day HAVING count(*) = %s AND count(nc_purchases) = %s",
                                       (FIRST_DAY, until, len(meta_api.ACCOUNTS), len(meta_api.ACCOUNTS))).fetchall()}
    d = FIRST_DAY
    while d < since:
        if d not in have:
            return d
        d += dt.timedelta(days=1)
    return since


def write(conn, rows: list[tuple], since: dt.date, until: dt.date) -> None:
    conn.execute("DELETE FROM funnel_daily WHERE day BETWEEN %s AND %s", (since, until))
    db.bulk_copy(conn, "funnel_daily", ["day", "account", "spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts", "nc_purchases", "nc_revenue"], rows)


def run(conn, token: str, client: upstack_api.Client, since: dt.date, until: dt.date, dry_run: bool = False) -> tuple[list[tuple], dict]:
    meta_days, campaigns = pull_meta(token, since, until)
    if not meta_days:
        raise db.JobFailed(f"Meta returned no days for {since}..{until}: refusing to replace the stored days with zeros")
    rows, stats = build(meta_days, campaigns, pull_feed(client, since, until), since, until)
    if len(stats["days_without_feed"]) > 3:
        raise db.JobFailed(f"Upstack feed is missing {len(stats['days_without_feed'])} days with Meta spend ({stats['days_without_feed'][:5]} ...): nothing written")
    if not dry_run:
        with conn.transaction():
            write(conn, rows, since, until)
    return rows, stats


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--days", type=int, default=DAYS)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(meta_api.PT).date() - dt.timedelta(days=1)
    try:
        with db.JobRun("funnel_daily") as job, db.connect(autocommit=True) as conn:
            since = a.since or window_start(conn, until, a.days)
            rows, stats = run(conn, meta_api.get_token(), upstack_api.Client(), since, until, a.dry_run)
            job.stats = {**stats, "since": since.isoformat(), "until": until.isoformat(), "dry_run": a.dry_run}
            job.rows_written, job.data_through = (0 if a.dry_run else len(rows)), until
    except Exception as e:                                                    # noqa: BLE001
        db.log("funnel_daily FAILED:", db.scrub(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
