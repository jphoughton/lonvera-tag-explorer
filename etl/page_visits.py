"""Visits per page for the Landing pages view: table page_visits_daily (migration 292), one row per Pacific day x page.

Source: Upstack's own site pixel, /api/query, measure tracked.sessions (distinct sessions), dimensions path and event_name, filtered to the page_view and add_to_cart events:
  visits      sessions that viewed the page;
  atc_visits  sessions that added to cart on the page (distinct sessions, not events).
Both lonvera.com and shop.lonvera.com report paths without a host. A session that viewed two pages counts once under each. Checkout, order, account and cart paths are dropped before
anything is stored (etl/page_paths.py).

Nightly the trailing 14 days are re-pulled and replaced. `--days N` is the backfill (120 days is the history the view is meant to show); the command is safe to repeat. Seven days per
request; each request's days are written in their own transaction; a day Upstack returns nothing for is left as it was and fails the job at the end. Env: UPSTACK_API_KEY, UPSTACK_PIXEL_ID.

    python -m etl.page_visits [--days 14] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
from zoneinfo import ZoneInfo

from . import db, page_paths, upstack_api

JOB = "page_visits"
DAYS = 14
CHUNK_DAYS = 7
MEASURE = "tracked.sessions"
VIEW, CART = "page_view", "add_to_cart"


def chunks(since: dt.date, until: dt.date, step: int = CHUNK_DAYS) -> list[tuple[dt.date, dt.date]]:
    out, d = [], since
    while d <= until:
        e = min(until, d + dt.timedelta(days=step - 1))
        out.append((d, e))
        d = e + dt.timedelta(days=1)
    return out


def shape(rows: list[dict]) -> dict[tuple[dt.date, str], list[int]]:
    """Upstack rows {dt, path, event_name, tracked.sessions} -> {(day, page key): [visits, add-to-cart visits]}; addresses that normalise to one key are added together.
    A page with add-to-cart sessions but no view is not a page view and is left out."""
    out: dict[tuple[dt.date, str], list[int]] = {}
    for r in rows:
        key = page_paths.page_key(r.get("path"))
        n = int(upstack_api.num(r.get(MEASURE)))
        if key is None or key == page_paths.PRIVATE_KEY or n <= 0 or r.get("event_name") not in (VIEW, CART):
            continue
        acc = out.setdefault((dt.date.fromisoformat(str(r["dt"])[:10]), key), [0, 0])
        acc[0 if r["event_name"] == VIEW else 1] += n
    return {k: v for k, v in out.items() if v[0]}


def pull(client: upstack_api.Client, since: dt.date, until: dt.date) -> dict[tuple[dt.date, str], list[int]]:
    body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": since.isoformat(), "end": until.isoformat()},
            "measures": [{"measure": MEASURE}], "dimensions": ["path", "event_name"],
            "filters": {"and": [{"field": "events.event_name", "op": "in", "value": [VIEW, CART]}]}}
    res = client.post("/api/query", body, f"page visits {since}..{until}").get("results") or []
    return shape(((res[0].get("data") or {}).get("primary") or []) if res else [])


def run(conn, client, since: dt.date, until: dt.date, dry_run: bool = False) -> dict:
    stats = {"since": since.isoformat(), "until": until.isoformat(), "rows": 0, "days_without_data": []}
    for a, b in chunks(since, until):
        got = pull(client, a, b)
        days = sorted({d for d, _ in got})
        d = a
        while d <= b:
            if d not in days:
                stats["days_without_data"].append(d.isoformat())
            d += dt.timedelta(days=1)
        stats["rows"] += len(got)
        if days and not dry_run:
            with conn.transaction():
                conn.execute("DELETE FROM page_visits_daily WHERE day = ANY(%s)", (days,))
                db.bulk_copy(conn, "page_visits_daily", ["day", "path", "visits", "atc_visits"], [(d, p, v, c) for (d, p), (v, c) in got.items()])
    return stats


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, default=DAYS, help="how many days back to re-pull (backfill: 120)")
    ap.add_argument("--since", type=dt.date.fromisoformat)
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date() - dt.timedelta(days=1)
    since = a.since or until - dt.timedelta(days=a.days - 1)
    with db.JobRun(JOB) as job, db.connect(autocommit=True) as conn:
        stats = run(conn, upstack_api.Client(), since, until, a.dry_run)
        job.stats, job.rows_written, job.data_through = {**stats, "dry_run": a.dry_run}, 0 if a.dry_run else stats["rows"], until
        if stats["days_without_data"]:
            raise db.JobFailed(f"Upstack returned no page visits for {len(stats['days_without_data'])} day(s) ({stats['days_without_data'][:5]}); the other days were written")


if __name__ == "__main__":
    main()
