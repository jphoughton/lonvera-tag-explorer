"""One-off backfill of funnel_pixel_daily.new_visitors (migration 290) from Upstack's tracked.new_visitors by utm_source.

  python -m etl.backfill_new_visitors --from 2025-01-01 [--to YYYY-MM-DD] [--apply]

Dry run unless --apply. It only UPDATEs the new_visitors column of rows that already exist (matched on day + source): it never inserts a row, never touches another column
(loaded_at included) and never writes a value for a day before Upstack's history starts (2025-05-08; those rows stay NULL, "not loaded", not 0). From 2025-05-08 on, a source
Upstack returns no row for on a day that has other Upstack rows is a real zero, the same rule as the nightly job (etl/funnel_daily.build_pixel); a day Upstack returns nothing at
all for is left NULL (an outage must not become zeros). Read-only against Upstack. Today (partial) is never written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

from . import db, meta_api, upstack_api
from .funnel_daily import PIXEL_SOURCES, month_chunks

HISTORY_FROM = dt.date(2025, 5, 8)           # Upstack's pixel history starts here (2025-05-07 and earlier return nothing)
MEASURE = "tracked.new_visitors"


def pull(client: upstack_api.Client, since: dt.date, until: dt.date) -> tuple[dict, set]:
    """-> ({(day, source): new visitors} for Meta Ads / Google Ads, {days Upstack returned any row for}); a month at a time."""
    got, seen = {}, set()
    for a, b in month_chunks(since, until):
        body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": a.isoformat(), "end": b.isoformat()},
                "measures": [{"measure": MEASURE}], "dimensions": ["utm_source"]}
        res = client.post("/api/query", body, f"new visitors {a}..{b}").get("results") or []
        for p in ((res[0].get("data") or {}).get("primary") or []) if res else []:
            day = dt.date.fromisoformat(str(p["dt"])[:10])
            seen.add(day)
            if p.get("utm_source") in PIXEL_SOURCES:
                got[(day, p["utm_source"])] = upstack_api.num(p.get(MEASURE))
    return got, seen


def plan(existing: set, got: dict, seen: set, since: dt.date, until: dt.date) -> dict:
    """What to write. existing = {(day, source)} of the stored rows in the range. Pure (tested)."""
    updates, unmatched, left_null = {}, [], 0
    for key, v in got.items():
        if key[0] < HISTORY_FROM or not since <= key[0] <= until:
            continue
        if key in existing:
            updates[key] = v
        else:
            unmatched.append(key)
    for key in sorted(existing):
        day = key[0]
        if key in updates or day < HISTORY_FROM or not since <= day <= until:
            continue
        if day in seen:
            updates[key] = 0.0                                                # a quiet source on a day Upstack has data for
        else:
            left_null += 1
    return {"updates": updates, "unmatched": sorted(unmatched), "left_null": left_null,
            "before_history": sum(1 for k in existing if k[0] < HISTORY_FROM and since <= k[0] <= until)}


def run(conn, client: upstack_api.Client, since: dt.date, until: dt.date, apply: bool = False) -> dict:
    got, seen = pull(client, max(since, HISTORY_FROM), until)
    existing = {(r[0], r[1]) for r in conn.execute("SELECT day, source FROM funnel_pixel_daily WHERE day BETWEEN %s AND %s", (since, until)).fetchall()}
    p = plan(existing, got, seen, since, until)
    changed = 0
    if apply:
        with conn.transaction():
            for (day, src), v in sorted(p["updates"].items()):
                changed += conn.execute("UPDATE funnel_pixel_daily SET new_visitors = %s WHERE day = %s AND source = %s AND new_visitors IS DISTINCT FROM %s", (v, day, src, v)).rowcount
    first = min((d for d, _ in existing), default=None)
    return {"existing_rows": len(existing), "first_existing_day": first, "would_update": len(p["updates"]), "rows_changed": changed if apply else None,
            "upstack_rows_without_existing_row": len(p["unmatched"]), "unmatched_first": p["unmatched"][:1], "unmatched_last": p["unmatched"][-1:],
            "existing_rows_before_2025-05-08_left_null": p["before_history"], "existing_rows_left_null_no_upstack_data": p["left_null"], "applied": apply}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from", dest="since", required=True, type=dt.date.fromisoformat)
    ap.add_argument("--to", dest="until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--apply", action="store_true", help="write (default is a dry run that only prints counts)")
    a = ap.parse_args(argv)
    until = min(a.until or dt.datetime.now(meta_api.PT).date() - dt.timedelta(days=1), dt.datetime.now(meta_api.PT).date() - dt.timedelta(days=1))
    try:
        with db.connect(autocommit=True) as conn:
            for k, v in run(conn, upstack_api.Client(), a.since, until, a.apply).items():
                print(f"{k}: {v}")
    except Exception as e:                                                    # noqa: BLE001
        db.log("backfill_new_visitors FAILED:", db.scrub(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
