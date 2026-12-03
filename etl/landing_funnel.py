"""Page results for the Landing pages view: table landing_funnel (migration 294), from Upstack /api/query-funnel.

Every number is a count of PEOPLE Upstack linked across steps (same visitor, 1 day window), the same way for Shopify and Checkout Champ pages:
  visitors          viewed the page;
  atc               then added to cart (Shopify pages only);
  checkout_started  then started checkout (Shopify pages: initiate_checkout on lonvera.com) or viewed the product's checkout address (Checkout Champ pages, which send no checkout event);
  purchases         then bought as a NEW customer (orders.customer_type). A third step is never chained: a purchase counts even when the checkout step was not seen.
Which checkout a page used on a day is observed the same way (table page_checkout_daily): it drives these rows, the Breakdown card and the projection card.
Person counts do not add across days or pages, so nothing is stored per day: each date range the view offers is asked for as it is, and the unique count of a group of pages
(product, product x checkout, all pages) is asked for as one funnel over those pages. Upstack limits person-linked funnels to 90 days and 30 queries a minute.

    python -m etl.landing_funnel [--until YYYY-MM-DD] [--backfill] [--since YYYY-MM-DD] [--dry-run]

Needs page_visits_daily (which pages were visited), DATABASE_URL, UPSTACK_API_KEY, UPSTACK_PIXEL_ID.
"""
from __future__ import annotations

import argparse
import datetime as dt
import time
from zoneinfo import ZoneInfo

from app import landing_view as lv

from . import db, upstack_api

JOB = "landing_funnel"
PATH = "/api/query-funnel"
TRAILING = (1, 7, 14, 30, 60, 90)
MAX_DAYS = 90
BACKFILL_DAYS = 120
MIN_PAGE_VISITS = 50                # sessions in the range; a quieter page gets no row of its own (it still counts in its group)
PACE_SECONDS = 2.4                  # 25 queries a minute, under Upstack's 30
NEW = {"field": "orders.customer_type", "op": "in", "value": ["new_customer"]}
WEB = {"field": "orders.source_name", "op": "equals", "value": "web"}
NOT_WEB = {"field": "orders.source_name", "op": "not_equals", "value": "web"}
SHOP_START = {"eventName": "initiate_checkout", "where": {"and": [{"field": "events.page_host", "op": "equals", "value": "lonvera.com"}]}}      # Checkout Champ fires the event too, on its own host
CHECKOUT_DAYS = 14                  # days of checkout starts re-pulled nightly
PAGE_CHECKOUT_DAYS = 3              # days of per-page checkouts re-pulled nightly (two queries a page per day)
MIN_PAGE_DAY_VISITS = 5             # a page with fewer sessions that day is not asked
SINGLE_DAY_KEY = "page_checkout_single_day_from"
CHAMP_PREFIX = {v: k for k, v in lv.CHECKOUT_PRODUCT.items()}
COLUMNS = ["date_from", "date_to", "level", "product", "checkout", "path", "visitors", "atc", "checkout_started", "purchases"]


def windows(until: dt.date) -> list[tuple[dt.date, dt.date]]:
    """The ranges refreshed every night: trailing presets, month to date, the last whole Monday-Sunday week and the last whole month."""
    out = [(until - dt.timedelta(days=n - 1), until) for n in TRAILING]
    out.append((until.replace(day=1), until))
    sunday = until - dt.timedelta(days=(until.weekday() + 1) % 7)
    out.append((sunday - dt.timedelta(days=6), sunday))
    month_end = until if (until + dt.timedelta(days=1)).day == 1 else until.replace(day=1) - dt.timedelta(days=1)
    out.append((month_end.replace(day=1), month_end))
    return list(dict.fromkeys(out))


def calendar_windows(since: dt.date, until: dt.date) -> list[tuple[dt.date, dt.date]]:
    """Every whole week and whole month inside [since, until], newest first."""
    out = []
    monday = since + dt.timedelta(days=(7 - since.weekday()) % 7)
    while monday + dt.timedelta(days=6) <= until:
        out.append((monday, monday + dt.timedelta(days=6)))
        monday += dt.timedelta(days=7)
    first = since if since.day == 1 else (since.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    while (end := (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)) <= until:
        out.append((first, end))
        first = end + dt.timedelta(days=1)
    return sorted(out, key=lambda w: (w[1], w[0]), reverse=True)


def _view(paths) -> dict:
    values = sorted({v for p in paths for v in ((p,) if p == "/" else (p, p + "/"))})
    return {"eventName": "page_view", "where": {"and": [{"field": "events.page_path", "op": "in", "value": values}]}}


def champ_checkout_step(product: str) -> dict:
    prefixes = [CHAMP_PREFIX[product]] if product in CHAMP_PREFIX else sorted(CHAMP_PREFIX.values())
    return _view([f"/{p}/checkout{s}" for p in prefixes for s in ("", "-a", "-b")])


class Funnels:
    def __init__(self, client, pace: float = PACE_SECONDS):
        self.client, self.pace, self._last = client, pace, 0.0

    def counts(self, lo, hi, first_step: dict, then: dict, order_filters: list | None = None, link: str = "visitor") -> tuple[int, int]:
        """(people at step 1, of them people who reached the second step)."""
        rows = self._ask(lo, hi, first_step, then, order_filters, link)
        got = rows[0]["stepCounts"] if rows else [0, 0]
        return int(got[0]), int(got[1])

    def _ask(self, lo, hi, first_step, then, order_filters, link: str = "visitor") -> list[dict]:
        wait = self._last + self.pace - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        body = {"pixelId": self.client.pixel, "steps": [first_step, then], "dateRange": {"start": lo.isoformat(), "end": hi.isoformat()},
                "timezone": upstack_api.TIMEZONE, "link": link, "windowDays": 1}
        if order_filters:
            body["orderFilters"] = {"and": order_filters}
        self._last = time.monotonic()
        j = self.client.post(PATH, body, f"funnel {lo}..{hi}")
        rows = j.get("rows")
        if rows is None or (order_filters and not j.get("orderFiltersApplied")):
            raise upstack_api.UpstackError(f"funnel {lo}..{hi}: no rows, or the order filter was not applied")
        return rows


def pull_checkouts(conn, funnels: Funnels, rules, since: dt.date, until: dt.date, dry_run: bool = False, resume: bool = False) -> int:
    """page_checkout_daily: per landing page and day, people who went on to a Checkout Champ checkout address and to a Shopify checkout. Two queries a page per day, newest day first:
    Upstack's day-by-day "trend" view counts a person only on their first day of the range, so it undercounts every later day. With `resume`, days already asked this way are skipped
    (app_meta key SINGLE_DAY_KEY holds the earliest one)."""
    total = 0
    done = conn.execute("SELECT value FROM app_meta WHERE key = %s", (SINGLE_DAY_KEY,)).fetchone()
    done = dt.date.fromisoformat(done[0]) if done and done[0] else None
    day = until
    if resume and done:
        day = min(until, done - dt.timedelta(days=1))
    while day >= since:
        got = conn.execute("SELECT path FROM page_visits_daily WHERE day = %s GROUP BY path HAVING sum(visits) >= %s ORDER BY path", (day, MIN_PAGE_DAY_VISITS)).fetchall()
        rows = []
        for (path,) in got:
            if not path.startswith("/") or not rules.is_landing(path) or lv.checkout_slug(path):
                continue
            first = _view([path])
            champ = funnels.counts(day, day, first, champ_checkout_step(rules.product(path)))[1]
            shop = funnels.counts(day, day, first, SHOP_START)[1]
            if champ or shop:
                rows.append((day, path, champ, shop))
        if got and not dry_run:
            with conn.transaction():
                conn.execute("DELETE FROM page_checkout_daily WHERE day = %s", (day,))
                db.bulk_copy(conn, "page_checkout_daily", ["day", "path", "champ", "shopify"], rows)
                if done is None or day < done:          # the marker only moves back, and only over an unbroken run of days
                    if done is None or day >= done - dt.timedelta(days=1):
                        conn.execute("INSERT INTO app_meta (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (SINGLE_DAY_KEY, day.isoformat()))
                        done = day
        total += len(rows)
        day -= dt.timedelta(days=1)
    return total


def pull_starts(conn, funnels: Funnels, since: dt.date, until: dt.date, dry_run: bool = False) -> int:
    """checkout_starts_daily: per day, people who started a Shopify checkout and people who viewed a Checkout Champ checkout address (any product, any variant). One day per request, since person
    counts of a longer range would count each person on their first day only."""
    n, day = 0, since
    while day <= until:
        champ_step = champ_checkout_step(None)
        shop = funnels.counts(day, day, SHOP_START, SHOP_START)[0]
        champ = funnels.counts(day, day, champ_step, champ_step)[0]
        if (shop or champ) and not dry_run:
            with conn.transaction():
                conn.execute("DELETE FROM checkout_starts_daily WHERE day = %s", (day,))
                db.bulk_copy(conn, "checkout_starts_daily", ["day", "shopify", "champ"], [(day, shop, champ)])
        n += bool(shop or champ)
        day += dt.timedelta(days=1)
    return n


def plan(visits: dict[str, int], rules: "lv.PageRules", names: dict, checkout_of) -> list[dict]:
    """The rows to ask for, from {page path: sessions in the range}: {level, product, checkout, path, paths}."""
    products: dict[str, list] = {}
    for path in sorted(visits):
        if visits[path] > 0 and path.startswith("/") and rules.is_landing(path) and lv.checkout_slug(path) is None:
            slug = rules.product(path)
            products.setdefault(slug if slug in names else "other", []).append(path)
    row = lambda level, product, checkout, path, paths: {"level": level, "product": product, "checkout": checkout, "path": path, "paths": paths}
    out = []
    for slug, paths in sorted(products.items()):
        out.append(row("product", slug, "", "", paths))
        for code in lv.CHECKOUTS:
            mine = [p for p in paths if checkout_of(p) == code]
            if mine:
                out.append(row("checkout", slug, code, "", mine))
        out += [row("page", slug, checkout_of(p) if checkout_of(p) in lv.CHECKOUTS else "", p, [p]) for p in paths if visits[p] >= MIN_PAGE_VISITS]
    everything = [p for paths in products.values() for p in paths]
    if everything:
        out.append(row("total", "", "", "", everything))
        out += [row("paid", "", code, "", everything) for code in lv.CHECKOUTS]
    return out


def measure(funnels: Funnels, lo, hi, target: dict) -> tuple:
    first = _view(target["paths"])
    filters = [NEW]
    if target["level"] == "paid":
        filters.append(WEB if target["checkout"] == "Shopify" else NOT_WEB)
    visitors, purchases = funnels.counts(lo, hi, first, {"eventName": "purchase"}, filters)
    atc = started = None
    if visitors and target["level"] in ("page", "checkout"):
        if target["checkout"] == "CheckoutChamp":
            started = funnels.counts(lo, hi, first, champ_checkout_step(target["product"]))[1]
        elif target["checkout"] == "Shopify":
            atc = funnels.counts(lo, hi, first, {"eventName": "add_to_cart"})[1]
            started = funnels.counts(lo, hi, first, SHOP_START)[1]
    return (lo, hi, target["level"], target["product"], target["checkout"], target["path"], visitors, atc, started, purchases)


def pull_window(conn, funnels: Funnels, rules, names, lo, hi) -> list[tuple]:
    have = conn.execute("SELECT min(day), max(day) FROM page_visits_daily").fetchone()
    if have[0] is None or have[0] > lo or have[1] < hi:
        return []
    visits = {r[0]: int(r[1]) for r in conn.execute("SELECT path, sum(visits) FROM page_visits_daily WHERE day BETWEEN %s AND %s GROUP BY path", (lo, hi)).fetchall()}
    seen = conn.execute("SELECT day, path, champ, shopify FROM page_checkout_daily WHERE day BETWEEN %s AND %s",
                        (lo - dt.timedelta(days=lv.FILL_DAYS), hi + dt.timedelta(days=lv.FILL_DAYS))).fetchall()
    checkouts = lv.Checkouts([dict(zip(("day", "path", "champ", "shopify"), r)) for r in seen])
    rows = [measure(funnels, lo, hi, t) for t in plan(visits, rules, names, lambda p: checkouts.over(p, lo, hi))]
    if any(r[2] == "total" and not r[6] for r in rows):
        raise upstack_api.UpstackError(f"funnel {lo}..{hi}: Upstack returned no visitors at all")
    return rows


def write(conn, lo, hi, rows) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM landing_funnel WHERE date_from = %s AND date_to = %s", (lo, hi))
        db.bulk_copy(conn, "landing_funnel", COLUMNS, rows)


def rules_from_db(conn):
    from psycopg.rows import dict_row
    from psycopg import Connection
    with Connection.connect(conn.info.dsn, password=conn.info.password, row_factory=dict_row) as c:
        src = lv.DbSource(c)
        names = src.product_names()
        return lv.PageRules(src.ad_links(), names), names


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--until", type=dt.date.fromisoformat, help="default: yesterday, Pacific")
    ap.add_argument("--since", type=dt.date.fromisoformat, help="first day of the backfill (default: 120 days)")
    ap.add_argument("--backfill", action="store_true", help="also every whole week and month not stored yet")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--checkouts-only", action="store_true", help="only re-pull page_checkout_daily (resumes where it stopped)")
    a = ap.parse_args(argv)
    until = a.until or dt.datetime.now(ZoneInfo(upstack_api.TIMEZONE)).date() - dt.timedelta(days=1)
    with db.JobRun(JOB) as job, db.connect(autocommit=True) as conn:
        rules, names = rules_from_db(conn)
        funnels = Funnels(upstack_api.Client())
        todo = windows(until)
        since = a.since or until - dt.timedelta(days=BACKFILL_DAYS - 1)
        if a.checkouts_only:
            n = pull_checkouts(conn, funnels, rules, since, until, a.dry_run, resume=True)
            job.stats = {"until": until.isoformat(), "since": since.isoformat(), "calls": funnels.client.calls, "checkout_day_rows": n, "dry_run": a.dry_run}
            job.rows_written, job.data_through = 0 if a.dry_run else n, until
            return
        seen_since = since if a.backfill else until - dt.timedelta(days=CHECKOUT_DAYS - 1)
        checkout_rows, failed_checkouts = 0, None
        try:                                    # first: the rows below are grouped by the checkout seen
            page_since = since if a.backfill else until - dt.timedelta(days=PAGE_CHECKOUT_DAYS - 1)
            checkout_rows = pull_checkouts(conn, funnels, rules, page_since, until, a.dry_run)
        except upstack_api.UpstackError as e:
            failed_checkouts = f"observed checkouts: {e}"[:200]
        try:
            pull_starts(conn, funnels, seen_since, until, a.dry_run)
        except upstack_api.UpstackError as e:
            failed_checkouts = f"checkout starts: {e}"[:200]
        if a.backfill:
            done = {(r[0], r[1]) for r in conn.execute("SELECT DISTINCT date_from, date_to FROM landing_funnel").fetchall()}
            todo += [w for w in calendar_windows(since, until) if w not in done and w not in todo]
        total, failed, skipped = 0, [failed_checkouts] if failed_checkouts else [], []
        for lo, hi in todo:
            try:
                rows = pull_window(conn, funnels, rules, names, lo, hi)
            except upstack_api.UpstackError as e:
                failed.append(f"{lo}..{hi}: {e}"[:200])
                continue
            if not rows:
                skipped.append(f"{lo}..{hi}")
                continue
            if not a.dry_run:
                write(conn, lo, hi, rows)
            total += len(rows)
            db.log(f"[{JOB}] {lo}..{hi}: {len(rows)} rows, {funnels.client.calls} calls so far")
        job.stats = {"until": until.isoformat(), "windows": len(todo), "calls": funnels.client.calls, "checkout_day_rows": checkout_rows, "skipped": skipped[:20], "failed": failed[:5], "dry_run": a.dry_run}
        job.rows_written, job.data_through = 0 if a.dry_run else total, until
        if failed:
            raise db.JobFailed(f"{len(failed)} date range(s) failed ({failed[:2]}); the others were written")


if __name__ == "__main__":
    main()
