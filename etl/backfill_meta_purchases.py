"""One-off backfill of meta_purchases (migration 291) on funnel_daily and funnel_product_daily from Graph insights (read-only GETs, the same pull as the nightly job).

  python -m etl.backfill_meta_purchases [--from 2025-11-01] [--to YYYY-MM-DD] [--apply]

Dry run unless --apply (a dry run still reads from Meta, never writes). It only UPDATEs the meta_purchases column of rows that already exist (day + account [+ product]):
no insert, no other column (loaded_at included). Purchases = etl.resolver.pick (omni_purchase, else purchase, else pixel purchase), the priority of meta_ad_daily.meta_purchases.
A row Meta lists no delivery for on that day is a real zero (the nightly job zero-fills the same way); a pull that returns no days at all fails and writes nothing.
Product rows come from campaign-level insights placed by campaign name, as the nightly job does.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

from . import db, meta_api
from .funnel_daily import FIRST_DAY, PRODUCTS, pull_meta


def plan(existing_accounts: set, existing_products: set, meta_days: dict, by_product: dict) -> dict:
    """{'account': {(day, account): value}, 'product': {(day, account, product): value}} for the stored rows. Pure (tested)."""
    return {"account": {k: float(meta_days.get(k, [0.0] * 6)[5]) for k in existing_accounts},
            "product": {k: float(by_product.get(k, [0.0] * 6)[5]) for k in existing_products if k[2] in PRODUCTS}}


def run(conn, token: str, since: dt.date, until: dt.date, apply: bool = False) -> dict:
    meta_days, _campaigns, by_product = pull_meta(token, since, until)
    if not meta_days:
        raise db.JobFailed(f"Meta returned no days for {since}..{until}: nothing written")
    acc = {(r[0], r[1]) for r in conn.execute("SELECT day, account FROM funnel_daily WHERE day BETWEEN %s AND %s", (since, until)).fetchall()}
    prod = {(r[0], r[1], r[2]) for r in conn.execute("SELECT day, account, product FROM funnel_product_daily WHERE day BETWEEN %s AND %s", (since, until)).fetchall()}
    p = plan(acc, prod, meta_days, by_product)
    changed = {"account": 0, "product": 0}
    if apply:
        with conn.transaction():
            for (d, a), v in sorted(p["account"].items()):
                changed["account"] += conn.execute("UPDATE funnel_daily SET meta_purchases = %s WHERE day = %s AND account = %s AND meta_purchases IS DISTINCT FROM %s", (v, d, a, v)).rowcount
            for (d, a, pr), v in sorted(p["product"].items()):
                changed["product"] += conn.execute("UPDATE funnel_product_daily SET meta_purchases = %s WHERE day = %s AND account = %s AND product = %s AND meta_purchases IS DISTINCT FROM %s", (v, d, a, pr, v)).rowcount
    return {"funnel_daily_rows_to_fill": len(p["account"]), "funnel_product_daily_rows_to_fill": len(p["product"]), "rows_changed": changed if apply else None,
            "meta_purchases_total_account_rows": sum(p["account"].values()), "applied": apply}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from", dest="since", type=dt.date.fromisoformat, default=FIRST_DAY)
    ap.add_argument("--to", dest="until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--apply", action="store_true", help="write (default is a dry run that only prints counts)")
    a = ap.parse_args(argv)
    yesterday = dt.datetime.now(meta_api.PT).date() - dt.timedelta(days=1)
    until = min(a.until or yesterday, yesterday)
    try:
        with db.connect(autocommit=True) as conn:
            for k, v in run(conn, meta_api.get_token(), a.since, until, a.apply).items():
                print(f"{k}: {v}")
    except Exception as e:                                                    # noqa: BLE001
        db.log("backfill_meta_purchases FAILED:", db.scrub(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
