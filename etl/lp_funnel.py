"""The tables of /landing-pages, from Upstack only: lp_funnel_daily (migration 303, per day and product, both checkouts combined), and (migration 304) lp_funnel_checkout_daily (the same
funnel split by the checkout each page used) and lp_store_daily (all traffic against new customers of the same day, not linked to each other).

A product counts only its OWN landing pages (Josh 2026-12-04): the address names the product, and one checkout is determined for it. The home page, pages assigned only by the ads
that link to them, pages whose visitors used both checkouts and pages whose checkout cannot be determined are left out of every funnel (not of spend or the store table).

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

from app import landing_test
from app import landing_view as lv

from . import db, page_paths, upstack_api
from . import landing_funnel as lf

JOB = "lp_funnel"
RECENT_DAYS = 3
PATH_DAYS = 7                       # a day with no page visits loaded yet (today) takes the landing paths of the days before it
TOTAL = "all"
PRODUCTS = ("beef-liver", "vita-bull", "boneflex")
NAMES = (("vita-belle", r"vital?[ _-]*belle"), ("vita-bull", r"vital?[ _-]*bull"), ("boneflex", r"bone[ _-]*flex"), ("beef-liver", r"liver"))
COLUMNS = ["day", "product", "spend", "sessions", "atc", "checkouts", "purchases", "aov"]
SPLIT_COLUMNS = ["day", "product", "checkout", "spend", "sessions", "atc", "checkouts", "purchases", "aov"]
CHECKOUT_COLUMNS = ["day", "checkout", "product", "sessions", "starts", "purchases", "nc_revenue", "atc"]
STORE_COLUMNS = ["day", "sessions_all", "sessions_landing", "new_customers", "nc_revenue", "spend", "aov"]
SPEND_PRODUCTS = (*PRODUCTS, "vita-belle")          # every product that can be named by spend: their splits add to channel.spend
SIDES = ("shopify", "champ")
SIDE_OF = {"Shopify": "shopify", "CheckoutChamp": "champ"}
HISTORY_SHARE = 0.9                                  # of all checkout starts ever seen from a page, this share on one side names it
SESSION_DAYS, SESSION_MIN = 7, 3                    # the session-linked second look at pages still unnamed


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
    for slug in SPEND_PRODUCTS:
        out[slug] = channel_spend * named.get(slug, 0.0) / total if total else 0.0
    return out


def _query(client, day: dt.date, measures: list[str], dimensions: list[str] | None = None) -> list[dict]:
    body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": day.isoformat(), "end": day.isoformat()},
            "measures": [{"measure": m} for m in measures]}
    if dimensions:
        body["dimensions"] = dimensions
    res = client.post("/api/query", body, f"{day} {measures[0]}").get("results") or []
    return ((res[0].get("data") or {}).get("primary") or []) if res else []


SOURCE_OF = {"shopify": "equals", "champ": "not_equals"}    # Shopify checkout orders have order source "web"; Checkout Champ's arrive under another


def checkout_aov(client, day: dt.date) -> dict[str, float]:
    """{shopify | champ: that day's new-customer order value of orders through that checkout, all products}; a checkout with no orders is left out."""
    out = {}
    for side, op in SOURCE_OF.items():
        body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": day.isoformat(), "end": day.isoformat()},
                "measures": [{"measure": "orders.new_customer_total_aov"}], "filters": {"and": [{"field": "orders.source_name", "op": op, "value": "web"}]}}
        res = client.post("/api/query", body, f"{day} aov {side}").get("results") or []
        rows = ((res[0].get("data") or {}).get("primary") or []) if res else []
        got = upstack_api.num(rows[0].get("orders.new_customer_total_aov")) if rows else 0
        if got:
            out[side] = round(got, 4)
    return out


def money(client, day: dt.date) -> tuple[dict[str, float], dict]:
    """({product: spend}, the day's store figures: tracked sessions, new customers, their revenue and order value)."""
    got = _query(client, day, ["channel.spend", "tracked.sessions", "orders.new_customers", "orders.new_customer_total_revenue", "orders.new_customer_total_aov"])
    rows = _query(client, day, ["meta.spend"], ["campaign", "adset"])
    tot = got[0] if got else {}
    spend = upstack_api.num(tot.get("channel.spend"))
    if not spend or not rows:
        raise upstack_api.UpstackError(f"{day}: Upstack returned no spend")
    store = {"spend": spend, "sessions_all": int(upstack_api.num(tot.get("tracked.sessions"))), "new_customers": int(upstack_api.num(tot.get("orders.new_customers"))),
             "nc_revenue": round(upstack_api.num(tot.get("orders.new_customer_total_revenue")), 2), "aov": upstack_api.num(tot.get("orders.new_customer_total_aov")) or None}
    return allocate(spend, rows), store


def landing_paths(visits: dict[str, int], rules, names) -> dict[str, list[str]]:
    """{all: every landing path (for the store table), each product: its own landing paths, the ones whose address names it}, checkout addresses excluded."""
    out: dict[str, list[str]] = {}
    for t in lf.plan(visits, rules, names, lambda p: None):
        if t["level"] == "total":
            out[TOTAL] = t["paths"]
        elif t["level"] == "product" and t["product"] in SPEND_PRODUCTS:
            mine = [p for p in t["paths"] if lv.page_product(p, {}) == t["product"]]
            if mine:
                out[t["product"]] = mine
    return out


def configured(routes: list[dict]) -> dict[str, str]:
    """{path: shopify | champ} of the redirect's destination pages."""
    return {page_paths.page_key(d["url"]): SIDE_OF[d["checkout"]] for e in routes for d in e["destinations"] if d["url"]}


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


def session_side(starts: tuple[int, int]) -> str:
    """shopify | champ | none from (Checkout Champ, Shopify) sessions that went from the page to a checkout."""
    champ, shopify = starts
    n = champ + shopify
    if n < SESSION_MIN or max(champ, shopify) / n < lv.SIDE_SHARE:
        return "none"
    return "champ" if champ > shopify else "shopify"


def session_starts(funnels: lf.Funnels, day: dt.date, path: str) -> tuple[int, int]:
    """The page's checkout starts within the same session over the SESSION_DAYS ending `day`: for pages the visitor-linked observation cannot name."""
    lo, view = day - dt.timedelta(days=SESSION_DAYS - 1), lf._view([path])
    return tuple(funnels.counts(lo, day, view, step, link="session")[1] for step in (lf.champ_checkout_step(None), lf.SHOP_START))


def by_side(paths: list[str], checkouts: lv.Checkouts, day: dt.date, fallback=None) -> dict[str, list[str]]:
    """{shopify | champ: the paths whose visitors were seen to use that checkout that day}. A path seen on both is left out; one not seen at all goes by `fallback`, else is left out."""
    out: dict[str, list[str]] = {}
    for p in paths:
        seen = checkouts.over(p, day, day)
        side = SIDE_OF.get(seen) if seen else (fallback(p) if fallback else None)
        if side in SIDES:
            out.setdefault(side, []).append(p)
    return out


def history_sides(conn) -> dict[str, str]:
    """{path: shopify | champ} for pages whose checkout starts, over every day held, went almost all one way."""
    out = {}
    for path, champ, shop in conn.execute("SELECT path, sum(champ), sum(shopify) FROM page_checkout_daily GROUP BY path").fetchall():
        n = int(champ) + int(shop)
        if n >= lv.MIN_STARTERS and max(champ, shop) / n >= HISTORY_SHARE:
            out[path] = "champ" if champ > shop else "shopify"
    return out


def own_sides(funnels: lf.Funnels, day: dt.date, paths: dict, checkouts: lv.Checkouts, routes: dict[str, str], history: dict[str, str] | None = None) -> dict[str, dict[str, list[str]]]:
    """{product: {shopify | champ: its own pages of that checkout}}. A page not seen that day: its checkout starts of the last 7 days, else the redirect's setting,
    else its whole checkout history."""
    def fallback(path: str) -> str | None:
        side = session_side(session_starts(funnels, day, path))
        return side if side in SIDES else routes.get(path) or (history or {}).get(path)

    # since the redirect has run, a page it sends to takes its configured checkout: its visitors also reach the other one by moving between pages
    fixed = routes if day >= lv.REDIRECT_SINCE else {}
    out = {}
    for product in SPEND_PRODUCTS:
        mine = paths.get(product, [])
        sides = by_side([p for p in mine if p not in fixed], checkouts, day, fallback)
        for p in mine:
            if p in fixed:
                sides.setdefault(fixed[p], []).append(p)
        out[product] = sides
    return out


def included(sides: dict[str, list[str]]) -> list[str]:
    return sorted(p for mine in sides.values() for p in mine)


def share(spend: float, sessions: dict[str, int]) -> dict[str, float]:
    """One product's spend over its page groups by their share of sessions; with no sessions it stays in 'none'."""
    total = sum(sessions.values())
    return {s: spend * n / total for s, n in sessions.items()} if total else {"none": spend}


def split_day(funnels: lf.Funnels, day: dt.date, spend: dict, own: dict, aov, by_checkout: dict | None = None) -> list[tuple]:
    """The funnel by checkout: per product, and all products over the union of paths (a session counts once) with the products' spend added up."""
    rows, every = [], dict.fromkeys(SIDES, 0.0)
    value = lambda side: (by_checkout or {}).get(side, aov)          # the checkout's own order value; a checkout without orders: store-wide
    for product in SPEND_PRODUCTS:
        got = {}
        for side, mine in own[product].items():
            if product in PRODUCTS:
                got[side] = counts(funnels, day, product, mine)
            else:                                   # Vita Belle has no table: only its sessions, to place its spend
                view = lf._view(mine)
                got[side] = (funnels.counts(day, day, view, view, link="session")[0], 0, 0, 0)
        placed = share(spend.get(product, 0.0), {s: c[0] for s, c in got.items()})
        for side in SIDES:
            every[side] += placed.get(side, 0.0)
            if product in PRODUCTS:
                rows.append((day, product, side, round(placed.get(side, 0.0), 2), *got.get(side, (0, 0, 0, 0)), value(side)))
    for side in SIDES:
        union = sorted(p for sides in own.values() for p in sides.get(side, []))
        got = counts(funnels, day, TOTAL, union) if union else (0, 0, 0, 0)
        rows.append((day, TOTAL, side, round(every[side], 2), *got, value(side)))
    return rows


def order_totals(client, day: dt.date) -> dict[str, tuple[int, float]]:
    """{shopify | champ: (new customers, new-customer revenue) of orders through that checkout, all traffic}."""
    out = {}
    for side, op in SOURCE_OF.items():
        body = {"pixelId": client.pixel, "granularity": "day", "timezone": upstack_api.TIMEZONE, "dateRange": {"start": day.isoformat(), "end": day.isoformat()},
                "measures": [{"measure": "orders.new_customers"}, {"measure": "orders.new_customer_total_revenue"}],
                "filters": {"and": [{"field": "orders.source_name", "op": op, "value": "web"}]}}
        res = client.post("/api/query", body, f"{day} orders {side}").get("results") or []
        rows = ((res[0].get("data") or {}).get("primary") or []) if res else []
        r = rows[0] if rows else {}
        out[side] = (int(upstack_api.num(r.get("orders.new_customers"))), round(upstack_api.num(r.get("orders.new_customer_total_revenue")), 2))
    return out


def checkout_day(funnels: lf.Funnels, day: dt.date, own: dict) -> list[tuple]:
    """One funnel per checkout: sessions on its own landing pages, their starts of that checkout, and every new customer through it; products inside, 'other' = the rest."""
    totals = order_totals(funnels.client, day)
    rows = []
    for side in SIDES:
        step = lambda product: lf.SHOP_START if side == "shopify" else lf.champ_checkout_step(product)
        def funnel(paths, product):
            view = lf._view(paths)
            sessions = funnels.counts(day, day, view, view, link="session")[0]
            started = funnels.counts(day, day, view, step(product), link="session")[1]
            bought = funnels.counts(day, day, view, {"eventName": "purchase"}, [lf.NEW])[1]
            carted = funnels.counts(day, day, view, {"eventName": "add_to_cart"}, link="session")[1]
            return sessions, started, bought, carted
        union = sorted(p for sides in own.values() for p in sides.get(side, []))
        sessions, started, _, carted = funnel(union, None) if union else (0, 0, 0, 0)
        bought_total, revenue = totals[side]
        rows.append((day, side, TOTAL, sessions, started, bought_total, revenue, carted))
        attributed = 0
        for product in PRODUCTS:
            mine = own[product].get(side, [])
            s, st, b, c = funnel(mine, product) if mine else (0, 0, 0, 0)
            attributed += b
            rows.append((day, side, product, s, st, b, None, c))
        rows.append((day, side, "other", 0, 0, max(0, bought_total - attributed), None, 0))
    return rows


def checkouts_for(conn, day: dt.date) -> lv.Checkouts:
    rows = conn.execute("SELECT day, path, champ, shopify FROM page_checkout_daily WHERE day BETWEEN %s AND %s", (day - dt.timedelta(days=lv.FILL_DAYS), day + dt.timedelta(days=lv.FILL_DAYS))).fetchall()
    return lv.Checkouts([dict(zip(("day", "path", "champ", "shopify"), r)) for r in rows])


def pull_day(conn, funnels: lf.Funnels, rules, names, day: dt.date, routes: dict[str, str] | None = None) -> dict[str, list[tuple]]:
    """{table: rows} of one day."""
    paths = paths_for(conn, rules, names, day)
    if TOTAL not in paths:
        raise upstack_api.UpstackError(f"{day}: no landing paths (page_visits_daily is empty for these days)")
    spend, store = money(funnels.client, day)           # right before the all-pages funnel, so "sessions, other" compares counts of the same moment
    aov = None if store["aov"] is None else round(store["aov"], 4)
    own = own_sides(funnels, day, paths, checkouts_for(conn, day), routes or {}, history_sides(conn))
    union = sorted(p for sides in own.values() for p in included(sides))
    rows = []
    for product in (TOTAL, *PRODUCTS):
        mine = union if product == TOTAL else included(own[product])
        got = counts(funnels, day, product, mine) if mine else (0, 0, 0, 0)
        rows.append((day, product, round(spend[product], 2), *got, aov))
    every = lf._view(paths[TOTAL])
    landing = funnels.counts(day, day, every, every, link="session")[0]          # the store table: all landing pages, own or not
    if not landing:
        raise upstack_api.UpstackError(f"{day}: Upstack returned no sessions at all")
    log_left_out(conn, day, paths[TOTAL], set(union), rules)
    return {"lp_funnel_daily": rows,
            "lp_funnel_checkout_daily": split_day(funnels, day, spend, own, aov, checkout_aov(funnels.client, day)),
            "lp_checkout_daily": checkout_day(funnels, day, own),
            "lp_store_daily": [(day, store["sessions_all"], landing, store["new_customers"], store["nc_revenue"], round(store["spend"], 2), aov)]}


def log_left_out(conn, day: dt.date, paths: list[str], kept: set, rules) -> None:
    """One line per landing page with sessions that no product counts: the product it was assigned to by its ads, and its sessions."""
    visits = dict(conn.execute("SELECT path, sum(visits) FROM page_visits_daily WHERE day = %s GROUP BY path", (day,)).fetchall())
    for p in paths:
        if p not in kept and visits.get(p):
            db.log(f"[{JOB}] left_out {day} {rules.product(p) or 'other'} {p} {int(visits[p])}")


def write(conn, day: dt.date, tables: dict[str, list[tuple]]) -> None:
    columns = {"lp_funnel_daily": COLUMNS, "lp_funnel_checkout_daily": SPLIT_COLUMNS, "lp_store_daily": STORE_COLUMNS, "lp_checkout_daily": CHECKOUT_COLUMNS}
    with conn.transaction():
        for table, rows in tables.items():
            conn.execute(f"DELETE FROM {table} WHERE day = %s", (day,))
            db.bulk_copy(conn, table, columns[table], rows)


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
        routes = configured(landing_test.routing().get("entries") or [])
        failed, total, day = [], 0, until
        while day >= since:
            try:
                # which checkout each page used: observed for the last days every run, for older days only when missing; today takes the days before it
                recent = day >= today - dt.timedelta(days=RECENT_DAYS)
                if not a.today and not a.dry_run and (recent or not conn.execute("SELECT 1 FROM page_checkout_daily WHERE day = %s LIMIT 1", (day,)).fetchone()):
                    lf.pull_checkouts(conn, funnels, rules, day, day)
                got = pull_day(conn, funnels, rules, names, day, routes)
            except upstack_api.UpstackError as e:
                failed.append(f"{day}: {e}"[:200])
            else:
                if not a.dry_run:
                    write(conn, day, got)
                total += sum(len(v) for v in got.values())
                for r in got["lp_funnel_daily"]:
                    db.log(f"[{JOB}] {r[0]} {r[1]:<10} spend={r[2]:.0f} sessions={r[3]} atc={r[4]} checkouts={r[5]} purchases={r[6]} aov={r[7]}")
            day -= dt.timedelta(days=1)
        job.stats = {"since": since.isoformat(), "until": until.isoformat(), "calls": funnels.client.calls, "failed": failed[:5], "dry_run": a.dry_run}
        job.rows_written, job.data_through = 0 if a.dry_run else total, until
        if failed:
            raise db.JobFailed(f"{len(failed)} day(s) failed ({failed[:2]}); the others were written")


if __name__ == "__main__":
    main()
