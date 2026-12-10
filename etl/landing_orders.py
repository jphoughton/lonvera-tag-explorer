"""New customers' first orders with what ties each to a landing page: table landing_new_orders (migration 292), for the Landing pages view.

Source: ExpandFi warehouse, merchant 1452, table shopify_orders (READ ONLY, the same server-run SQL transport as etl.shopify_orders). Runs on the `feeds` service after etl.shopify_orders.

One row per FIRST order ever of a customer (the app's new-customer rule, etl.shopify_orders.FIRSTS_SQL) that is a real sale: online store or Checkout Champ, not cancelled, not a test, above $0,
not a free sample, replacement, reshipment or subscription rebill. Returning customers and rebills are not read into this table.
  checkout    'Shopify' (online store) or 'CheckoutChamp' (orders Checkout Champ writes into Shopify);
  landing_path / redirect_tag   the first page of the visit (Shopify landing_site) and its lvr= tag (set by the shop.lonvera.com redirect);
  utm_content / utm_term        the order's note attributes (Checkout Champ orders carry the ad there), kept only for Meta sources or numeric ad ids.
No customer id, email, name or address is read into the app.

Nightly the trailing 14 Pacific days are replaced; the first run pulls 120 days. `--days N` is the backfill; the command is safe to repeat (the window is replaced in one transaction).

    python -m etl.landing_orders [--days N] [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import urllib.parse

from . import db, page_paths
from . import shopify_orders as so
from .feeds import common as fc
from .feeds import expandfi_feeds as ef

JOB = "landing_orders"
BACKFILL_DAYS = 120
TRAILING_DAYS = 14
CHECKOUT_CHAMP_SOURCE = "322223865857"
ONLINE_SOURCES = ("web", "3890849")
META_UTM_SOURCES = {"facebook", "fb", "ig", "instagram", "meta", "th", "msg", "an"}

# One slice of orders (UTC, the column's own zone). Of the note attributes only the three utm names leave the warehouse (they also hold card and customer fields, which are never read).
SQL = """
    SELECT o.id, o.shopify_order_id, o.processed_at, o.total_price,
           o.raw_data->>'source_name', o.raw_data->>'tags', o.raw_data->>'cancelled_at', o.raw_data->>'test', o.raw_data->>'landing_site',
           (SELECT jsonb_object_agg(n->>'name', n->>'value')
              FROM jsonb_array_elements(CASE WHEN jsonb_typeof(o.raw_data->'note_attributes') = 'array' THEN o.raw_data->'note_attributes' ELSE '[]'::jsonb END) n
             WHERE n->>'name' IN ('utm_source', 'utm_content', 'utm_term')) AS utm,
           (SELECT jsonb_agg(jsonb_build_object('sku', li->>'sku', 'p', li->>'price', 'q', li->>'quantity', 'd', li->>'total_discount') ORDER BY ord)
              FROM jsonb_array_elements(COALESCE(o.raw_data->'line_items', '[]'::jsonb)) WITH ORDINALITY AS t(li, ord)) AS lines,
           o.shopify_updated_at
    FROM shopify_orders o
    WHERE o.processed_at >= %(a)s AND o.processed_at < %(b)s
    ORDER BY o.processed_at, o.id
"""
TABLE = "landing_new_orders"
COLS = ("order_id", "processed_at", "order_date", "checkout", "product", "total_price", "landing_path", "redirect_tag", "utm_content", "utm_term")


def main_product(lines: list[dict] | None) -> str | None:
    """The product of the largest line (net of its discount) that is one of ours; None when there is none."""
    best, best_net = None, None
    for li in lines or []:
        p = so.product_of(li.get("sku"))
        if p == "Other":
            continue
        net = so.money(li.get("p")) * int(float(li.get("q") or 0)) - so.money(li.get("d"))
        if best_net is None or net > best_net:
            best, best_net = p, net
    return best


def order_row(r: tuple, first_ids: set) -> tuple | None:
    """One SQL row -> COLS; None unless it is a new customer's first order and a real sale."""
    xid, sid, processed, total, source, tags, cancelled, test, landing, utm, lines, _upd = r
    if xid not in first_ids or processed is None:
        return None
    try:
        oid = int(str(sid).strip())
    except (TypeError, ValueError):
        return None
    tag_set = {t.strip().lower() for t in (tags or "").split(",") if t.strip()}
    if source == CHECKOUT_CHAMP_SOURCE:
        checkout = "CheckoutChamp"
        if "new sale" not in tag_set:
            return None
    elif source in ONLINE_SOURCES:
        checkout = "Shopify"
    else:
        return None
    total_d = so.money(total)
    if ("recurring" in tag_set or "trybe" in tag_set or cancelled or str(test).lower() == "true" or total_d <= 0
            or any(t.startswith(("replacement", "reshipment")) for t in tag_set)):
        return None
    pts = processed.replace(tzinfo=dt.timezone.utc) if processed.tzinfo is None else processed
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(str(landing or "")).query)
    tag = (query.get("lvr") or [""])[0].strip().lower()
    utm = utm or {}
    src = str(utm.get("utm_source") or "").strip().lower()[:60]

    def keep(name):
        v = str(utm.get(name) or "").strip()[:300]
        return v if v and (re.fullmatch(r"\d{12,25}", v) or src in META_UTM_SOURCES) else None
    return (oid, pts, pts.astimezone(so.PT).date(), checkout, main_product(lines), total_d, page_paths.page_key(landing),
            tag if re.fullmatch(r"[a-z]", tag) else None, keep("utm_content"), keep("utm_term"))


def pull(wh, today: dt.date, days: int) -> list[tuple]:
    """Orders of the last `days` Pacific days up to now. Duplicates of one Shopify order id keep the most recently updated warehouse row."""
    since = today - dt.timedelta(days=days - 1)
    first_ids = {r[0] for r in wh.query(so.FIRSTS_SQL, {"since": so.pt_midnight_utc(since)})}
    by_id: dict[int, tuple] = {}
    for a, b in so.slices(since, today + dt.timedelta(days=1)):
        for r in wh.query(SQL, {"a": a, "b": b}):
            row = order_row(r, first_ids)
            if row is None:
                continue
            upd = r[-1] or dt.datetime.min
            if row[0] not in by_id or upd >= by_id[row[0]][0]:
                by_id[row[0]] = (upd, row)
    return [v[1] for v in by_id.values()]


def write(conn, rows: list[tuple], since: dt.date) -> int:
    """Replace the window in one transaction (the caller commits)."""
    conn.execute("DELETE FROM landing_new_orders WHERE order_date >= %s OR order_id = ANY(%s)", (since, [r[0] for r in rows]))
    db.bulk_copy(conn, TABLE, list(COLS), rows)
    return len(rows)


def run(conn, wh, today: dt.date, days: int | None = None, dry_run: bool = False) -> dict:
    if days is None:
        days = TRAILING_DAYS if conn.execute("SELECT EXISTS (SELECT 1 FROM landing_new_orders)").fetchone()[0] else BACKFILL_DAYS
        conn.rollback()
    rows = pull(wh, today, days)
    if not rows:
        raise db.JobFailed("the warehouse returned no new-customer order for the window: nothing written")
    stats = {"days": days, "since": (today - dt.timedelta(days=days - 1)).isoformat(), "orders": len(rows), "with_page": sum(1 for r in rows if r[6]),
             "with_redirect_tag": sum(1 for r in rows if r[7])}
    if dry_run:
        return {**stats, "dry_run": True}
    write(conn, rows, today - dt.timedelta(days=days - 1))
    conn.commit()
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, help="how many Pacific days to replace (backfill: 120; default 14, or 120 on an empty table)")
    ap.add_argument("--dry-run", action="store_true", help="pull and count, write nothing and record no etl_runs row")
    a = ap.parse_args(argv)
    ctx = fc.make_ctx()
    try:
        if a.dry_run:
            with db.connect() as conn:
                print(db.scrub(run(conn, ef.get_warehouse(ctx), ctx.today, a.days, True)))
            return 0
        with db.JobRun(JOB) as jr, db.connect() as conn:
            st = run(conn, ef.get_warehouse(ctx), ctx.today, a.days)
            jr.stats, jr.rows_written, jr.data_through = st, st["orders"], ctx.today
        return 0
    except Exception as e:                                                  # noqa: BLE001  (no stack trace: it could carry a connection string; JobRun already logged and recorded it)
        print(f"[{JOB}] FAILED: {fc.scrub(f'{type(e).__name__}: {e}')}", file=sys.stderr)
        return 1
    finally:
        ef.log_budget(ctx)


if __name__ == "__main__":
    sys.exit(main())
