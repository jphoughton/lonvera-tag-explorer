"""The Live page (/live): today so far, in Pacific days, aggregates only.

How the sources are rationed (docs/LIVE.md):
  * Nothing runs on a timer. A refresh starts only when /api/live is requested, so with nobody watching there are no outside calls at all.
  * One cache for every viewer and worker (table live_cache). A refresh is claimed with a single UPSERT, so two workers cannot both run it.
  * Upstack: at most one refresh per 5 minutes and at most 4 queries in it, no retries. The two cheap "now" queries run every time; the other two are
    whichever of the slower sections are the most overdue. On an error or a rate limit the cycle stops, the next one waits longer (5, 10, 20, 30 minutes,
    or Retry-After when longer) and the last good values stay on screen with their own "as of" time.
  * Checkout redirect visitor counts: at most one call per 60 seconds.
  * Product sales: read from the app's own Shopify order tables (loaded nightly), no outside call.
A browser request never waits for a source: the refresh runs in a background thread.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
from zoneinfo import ZoneInfo

import psycopg
import requests
from psycopg.types.json import Jsonb

log = logging.getLogger("tagexp.live")
PT = ZoneInfo("America/Los_Angeles")
UPSTACK_URL = "https://api.upstackdata.com/db-mgmt/api/query"
CLI_VERSION = "1.0.7"

UPSTACK_EVERY = 300                  # seconds between Upstack refreshes, never shorter
UPSTACK_MAX_CALLS = 4                # queries per refresh
UPSTACK_MAX_BACKOFF = 1800
VISITORS_EVERY = 60
NOW_WINDOW_MIN = 10
CC_SOURCE_NAME = "322223865857"      # Shopify source_name of the CheckoutChamp app
TOP_CITIES = 10

TOTAL_MEASURES = ("tracked.visitors", "tracked.sessions", "orders.count", "orders.total_revenue", "orders.refund_amount", "orders.new_customers",
                  "orders.returning_customers", "orders.new_customer_total_revenue", "orders.returning_customer_total_revenue", "tracked.add_to_carts",
                  "tracked.initiate_checkouts", "tracked.purchases", "meta.spend", "google.spend")
NOW_MEASURES = ("tracked.visitors", "tracked.add_to_carts", "tracked.initiate_checkouts", "tracked.purchases")
SERIES_MEASURES = ("tracked.sessions", "orders.count", "orders.total_revenue", "meta.spend", "google.spend")
SOURCE_MEASURES = ("orders.count", "orders.total_revenue", "orders.new_customers")
# the slower sections, in first-fill order: section -> minutes it may age before it is due again
SLOW = (("series", 10), ("checkout_cc", 10), ("checkout_web", 10), ("cities", 20), ("order_types", 20))
EVERY_CYCLE = ("totals", "now")
INTERVAL_MIN = dict({k: 5 for k in EVERY_CYCLE}, **dict(SLOW))

PRODUCTS = (("BeefLiver", "Beef Liver"), ("VitaBull", "Vita Bull"), ("Boneflex", "Boneflex"))


class SourceError(Exception):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _measures(row: dict | None, measures) -> dict:
    """A row of an Upstack answer. A missing measure is 0 only when the answer has a row at all (Upstack sends null for 'nothing happened')."""
    return {m: (_num((row or {}).get(m)) or 0.0) for m in measures}


# ---------------------------------------------------------------------------------------------------------------- Upstack queries

def wall_clock(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """(now, midnight) as naive Pacific wall-clock times, which is what the query's dateRange takes."""
    local = now.astimezone(PT).replace(tzinfo=None, microsecond=0)
    return local, local.replace(hour=0, minute=0, second=0)


def _range(a: dt.datetime, b: dt.datetime) -> dict:
    return {"start": a.isoformat(), "end": b.isoformat()}


def query_body(section: str, pixel: str, now: dt.datetime) -> dict:
    local, midnight = wall_clock(now)
    day = dt.timedelta(days=1)
    today = {"dateRange": _range(midnight, local), "compareDateRange": _range(midnight - day, local - day)}      # yesterday up to the same time
    body: dict = {"pixelId": pixel, "timezone": "America/Los_Angeles", "granularity": "none"}
    measures: tuple = ()
    if section == "totals":
        body.update(today)
        measures = TOTAL_MEASURES
    elif section == "now":
        body["dateRange"] = _range(local - dt.timedelta(minutes=NOW_WINDOW_MIN), local)
        measures = NOW_MEASURES
    elif section == "series":
        body.update(granularity="hour", dateRange=_range(midnight - day, local))
        measures = SERIES_MEASURES
    elif section in ("checkout_cc", "checkout_web"):
        body.update(today)
        body["filters"] = {"and": [{"field": "orders.source_name", "op": "equals", "value": CC_SOURCE_NAME if section == "checkout_cc" else "web"}]}
        measures = SOURCE_MEASURES
    elif section == "cities":
        body.update(dateRange=today["dateRange"], dimensions=["city"])
        measures = ("tracked.sessions",)
    elif section == "order_types":
        body.update(dateRange=today["dateRange"], dimensions=["order_type"])
        measures = ("orders.count", "orders.total_revenue")
    else:
        raise ValueError(section)
    body["measures"] = [{"measure": m} for m in measures]
    return body


def shape(section: str, answer: dict) -> dict:
    """The part of an Upstack answer the page keeps (aggregates only). Raises SourceError when the answer has no data block."""
    try:
        data = answer["results"][0]["data"]
        primary, compare = data.get("primary") or [], data.get("compare") or []
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise SourceError("Upstack answered without a data block") from e
    first = lambda rows: rows[0] if rows else None
    if section == "totals":
        return {"today": _measures(first(primary), TOTAL_MEASURES), "yesterday": _measures(first(compare), TOTAL_MEASURES)}
    if section == "now":
        return {"window_min": NOW_WINDOW_MIN, "values": _measures(first(primary), NOW_MEASURES)}
    if section == "series":
        return {"hours": [{"at": str(r.get("dt") or "")[:13].replace(" ", "T"), **_measures(r, SERIES_MEASURES)} for r in primary if r.get("dt")]}
    if section in ("checkout_cc", "checkout_web"):
        return {"today": _measures(first(primary), SOURCE_MEASURES), "yesterday": _measures(first(compare), SOURCE_MEASURES)}
    if section == "cities":
        rows = [(str(r.get("city") or "").strip(), _num(r.get("tracked.sessions")) or 0.0) for r in primary]
        named = sorted((x for x in rows if x[0] and x[0].lower() not in ("null", "(not set)", "unknown")), key=lambda x: (-x[1], x[0]))
        total = sum(n for _, n in rows)
        return {"top": [{"city": c, "sessions": n} for c, n in named[:TOP_CITIES]], "total": total, "unknown": total - sum(n for _, n in named)}
    if section == "order_types":
        return {"rows": [{"type": str(r.get("order_type") or "unknown"), "orders": _num(r.get("orders.count")) or 0.0,
                          "revenue": _num(r.get("orders.total_revenue")) or 0.0} for r in primary]}
    raise ValueError(section)


def plan(sections: dict, now: dt.datetime) -> list[str]:
    """Which sections this refresh pulls: the two "now" ones, then the most overdue slow ones, never more than UPSTACK_MAX_CALLS in all."""
    today = now.astimezone(PT).date().isoformat()

    def score(item):
        index, (name, minutes) = item
        have = sections.get(name)
        if not have or have.get("day") != today:
            return (float("inf"), -index)
        return ((now - dt.datetime.fromisoformat(have["as_of"])).total_seconds() / (minutes * 60), -index)

    slow = [name for _, (name, m) in sorted(enumerate(SLOW), key=score, reverse=True) if score((0, (name, m)))[0] >= 0.8]
    return list(EVERY_CYCLE) + slow[: UPSTACK_MAX_CALLS - len(EVERY_CYCLE)]


def upstack_post(key: str, pixel: str, body: dict) -> dict:
    """One call, no retry (a retry is another call). Error texts never include headers or keys."""
    try:
        r = requests.post(UPSTACK_URL, json=body, timeout=30,
                          headers={"x-api-key": key, "x-pixel-id": pixel, "x-upstack-cli-version": CLI_VERSION, "Content-Type": "application/json"})
    except requests.RequestException as e:
        raise SourceError(f"Upstack could not be reached ({type(e).__name__})") from None
    if r.status_code != 200:
        wait = _num(r.headers.get("Retry-After"))
        raise SourceError("Upstack rate limit reached" if r.status_code == 429 else f"Upstack answered HTTP {r.status_code}", wait)
    try:
        return r.json()
    except ValueError:
        raise SourceError("Upstack sent an unreadable answer") from None


def visitors_get(url: str) -> dict:
    try:
        r = requests.get(url, timeout=10)
        if r.status_code != 200:
            raise SourceError(f"checkout visitor counts answered HTTP {r.status_code}", _num(r.headers.get("Retry-After")))
        j = r.json()
        return {"timezone": str(j.get("timezone") or ""),
                "rows": [{"date": str(x["date"]), "path": str(x["path"]), "source": str(x["source"]), "variant": str(x["variant"]), "n": int(x["n"])} for x in j["rows"]]}
    except requests.RequestException as e:
        raise SourceError(f"checkout visitor counts could not be reached ({type(e).__name__})") from None
    except (ValueError, KeyError, TypeError):
        raise SourceError("checkout visitor counts sent an unreadable answer") from None


# ---------------------------------------------------------------------------------------------------------------- the shared cache

def claim(conn, key: str, every: int, now: dt.datetime) -> dict | None:
    """Take the next refresh of `key` if it is due. Atomic across processes. Returns the cached row, or None when somebody else has it / not due."""
    row = conn.execute(
        "INSERT INTO live_cache (key, attempted_at, next_after) VALUES (%s, %s, %s) "
        "ON CONFLICT (key) DO UPDATE SET attempted_at = EXCLUDED.attempted_at, next_after = EXCLUDED.next_after WHERE live_cache.next_after <= %s "
        "RETURNING data, fails", (key, now, now + dt.timedelta(seconds=every), now)).fetchone()
    return None if row is None else {"data": row[0] or {}, "fails": row[1]}


def _count(conn, source: str, now: dt.datetime, error: bool) -> None:
    conn.execute("INSERT INTO live_calls (hour, source, calls, errors) VALUES (%s, %s, 1, %s) "
                 "ON CONFLICT (hour, source) DO UPDATE SET calls = live_calls.calls + 1, errors = live_calls.errors + EXCLUDED.errors",
                 (now.replace(minute=0, second=0, microsecond=0), source, int(error)))
    conn.execute("DELETE FROM live_calls WHERE hour < %s", (now - dt.timedelta(days=7),))


def _finish(conn, key: str, data: dict, fails: int, error: str | None, next_after: dt.datetime) -> None:
    conn.execute("UPDATE live_cache SET data = %s, fails = %s, error = %s, next_after = %s WHERE key = %s", (Jsonb(data), fails, error, next_after, key))


def backoff(every: int, fails: int, retry_after: float | None) -> float:
    return max(min(every * 2 ** max(fails - 1, 0), UPSTACK_MAX_BACKOFF), retry_after or 0, every)


def refresh_upstack(conn, key: str, pixel: str, held: dict, now: dt.datetime, post=upstack_post) -> None:
    sections = dict(held["data"].get("sections") or {})
    day = now.astimezone(PT).date().isoformat()
    for name in plan(sections, now):
        try:
            value = shape(name, post(key, pixel, query_body(name, pixel, now)))
        except SourceError as e:
            _count(conn, "upstack", now, True)
            fails = held["fails"] + 1
            _finish(conn, "upstack", {"sections": sections}, fails, str(e), now + dt.timedelta(seconds=backoff(UPSTACK_EVERY, fails, e.retry_after)))
            log.warning("live: %s", e)
            return
        _count(conn, "upstack", now, False)
        sections[name] = {"as_of": now.isoformat(), "day": day, "value": value}
    _finish(conn, "upstack", {"sections": sections}, 0, None, now + dt.timedelta(seconds=UPSTACK_EVERY))


def refresh_visitors(conn, url: str, held: dict, now: dt.datetime, get=visitors_get) -> None:
    try:
        value = get(url)
    except SourceError as e:
        _count(conn, "checkout_visitors", now, True)
        fails = held["fails"] + 1
        _finish(conn, "visitors", held["data"], fails, str(e), now + dt.timedelta(seconds=backoff(VISITORS_EVERY, fails, e.retry_after)))
        log.warning("live: %s", e)
        return
    _count(conn, "checkout_visitors", now, False)
    _finish(conn, "visitors", {"as_of": now.isoformat(), "value": value}, 0, None, now + dt.timedelta(seconds=VISITORS_EVERY))


def refresh_due(url: str, key: str, pixel: str, visitors_url: str, now: dt.datetime | None = None) -> None:
    """Refresh whatever is due, on its own writable connection (the request's connection is read-only)."""
    now = now or utcnow()
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=10) as conn:
            if visitors_url:
                held = claim(conn, "visitors", VISITORS_EVERY, now)
                if held:
                    refresh_visitors(conn, visitors_url, held, now)
            if key and pixel:
                held = claim(conn, "upstack", UPSTACK_EVERY, now)
                if held:
                    refresh_upstack(conn, key, pixel, held, now)
    except Exception:                                                  # noqa: BLE001  (a refresh must never take the page down)
        log.exception("live refresh failed")


# ---------------------------------------------------------------------------------------------------------------- the page payload

def visitor_split(value: dict, day: str) -> dict:
    """New visitors per page and checkout today (the redirect's own counts). 'k' = CheckoutChamp arm, 's' = Shopify arm."""
    pages: dict[str, dict] = {}
    for r in value.get("rows") or []:
        if r["date"] != day or r["source"] != "ccnew":
            continue
        p = pages.setdefault(r["path"], {"path": r["path"], "checkoutchamp": 0, "shopify": 0})
        if r["variant"] == "k":
            p["checkoutchamp"] += r["n"]
        elif r["variant"] == "s":
            p["shopify"] += r["n"]
    android = sum(r["n"] for r in value.get("rows") or [] if r["date"] == day and r["source"] == "android")
    return {"pages": sorted(pages.values(), key=lambda p: -(p["checkoutchamp"] + p["shopify"])), "android": android, "counted_in": value.get("timezone") or None}


def product_sales(conn, day: dt.date) -> dict:
    """Sales by product from the app's own Shopify order tables (line net: before tax and shipping). Not live: loaded once a day."""
    fresh = conn.execute("SELECT max(processed_at) AS newest, max(loaded_at) AS loaded FROM shopify_orders").fetchone()
    if not fresh or fresh["newest"] is None:
        return {"available": False}
    last = fresh["newest"].astimezone(PT).date()
    days = [min(last, day), min(last, day) - dt.timedelta(days=1)]
    rows = conn.execute(
        "SELECT o.order_date AS day, l.product, count(DISTINCT o.order_id) AS orders, sum(l.quantity) AS units, sum(l.line_net) AS sales "
        "FROM shopify_order_lines l JOIN shopify_orders o USING (order_id) WHERE o.order_date = ANY(%s) AND NOT o.is_test AND NOT o.is_cancelled "
        "GROUP BY 1, 2", (days,)).fetchall()
    names = dict(PRODUCTS)
    out = []
    for d in days:
        acc = {label: {"product": label, "orders": 0, "units": 0, "sales": 0.0} for _, label in PRODUCTS}
        other = {"product": "Other products", "orders": None, "units": 0, "sales": 0.0}
        for r in rows:
            if r["day"] != d:
                continue
            slot = acc.get(names.get(r["product"], ""), other)
            if slot is not other:
                slot["orders"] += r["orders"]
            slot["units"] += int(r["units"] or 0)
            slot["sales"] += float(r["sales"] or 0)
        out.append({"day": d.isoformat(), "complete": d < last, "rows": list(acc.values()) + ([other] if other["units"] or other["sales"] else [])})
    return {"available": True, "newest_order": fresh["newest"].isoformat(), "loaded_at": fresh["loaded"].isoformat(), "days": out}


def _hourly_fallback(conn, day: dt.date) -> dict | None:
    """The hourly snapshot the `live` cron job already writes (Meta spend, new-customer revenue): shown when this server has nothing of its own."""
    r = conn.execute("SELECT pulled_at, meta_spend, google_spend, nc_rev, nc_orders FROM proj_live_today_snapshots WHERE day = %s ORDER BY pulled_at DESC LIMIT 1", (day,)).fetchone()
    if not r:
        return None
    return {"as_of": r["pulled_at"].isoformat(), "meta_spend": float(r["meta_spend"]), "google_spend": float(r["google_spend"]),
            "nc_revenue": float(r["nc_rev"]), "nc_orders": int(r["nc_orders"])}


def payload(conn, now: dt.datetime, configured: bool) -> dict:
    day = now.astimezone(PT).date()
    cached = {r["key"]: r for r in conn.execute("SELECT key, data, error, next_after FROM live_cache").fetchall()}
    up, vis = cached.get("upstack"), cached.get("visitors")
    sections = {}
    for name, s in ((up or {}).get("data") or {}).get("sections", {}).items():
        if s.get("day") != day.isoformat():                      # yesterday's numbers are never shown as today's
            continue
        age = (now - dt.datetime.fromisoformat(s["as_of"])).total_seconds()
        sections[name] = {**s["value"], "as_of": s["as_of"], "every_min": INTERVAL_MIN.get(name), "old": age > INTERVAL_MIN.get(name, 5) * 60 + 300}
    visitors = None
    if vis and vis["data"].get("value"):
        age = (now - dt.datetime.fromisoformat(vis["data"]["as_of"])).total_seconds()
        visitors = {**visitor_split(vis["data"]["value"], day.isoformat()), "as_of": vis["data"]["as_of"], "old": age > 5 * 60}
    calls = {}
    for r in conn.execute("SELECT source, sum(calls) FILTER (WHERE hour = %s) AS this_hour, sum(calls) FILTER (WHERE hour = %s) AS last_hour, "
                          "sum(errors) FILTER (WHERE hour >= %s) AS errors FROM live_calls GROUP BY source",
                          (now.replace(minute=0, second=0, microsecond=0), now.replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=1),
                           now - dt.timedelta(hours=2))).fetchall():
        calls[r["source"]] = {"this_hour": int(r["this_hour"] or 0), "last_hour": int(r["last_hour"] or 0), "recent_errors": int(r["errors"] or 0)}
    return {"now": now.isoformat(), "day": day.isoformat(), "configured": configured, "sections": sections,
            "upstack_error": (up or {}).get("error"), "visitors": visitors, "visitors_error": (vis or {}).get("error"),
            "products": product_sales(conn, day), "hourly_snapshot": _hourly_fallback(conn, day), "calls": calls,
            "limits": {"upstack_every_s": UPSTACK_EVERY, "upstack_max_calls": UPSTACK_MAX_CALLS, "visitors_every_s": VISITORS_EVERY}}


def view(conn, app) -> dict:
    """GET /api/live: start a background refresh when something is due, answer at once from the cache."""
    cfg = app.config
    key, pixel, visitors_url = cfg.get("UPSTACK_API_KEY"), cfg.get("UPSTACK_PIXEL_ID"), cfg.get("LIVE_VISITORS_URL")
    now = utcnow()
    due = {r["key"] for r in conn.execute("SELECT key FROM live_cache WHERE next_after > %s", (now,)).fetchall()}
    if (key and pixel and "upstack" not in due) or (visitors_url and "visitors" not in due):
        args = (cfg["DATABASE_URL"], key, pixel, visitors_url)
        if cfg.get("LIVE_SYNC"):
            refresh_due(*args)
            conn.rollback()                                     # a new snapshot that sees what was just written
        else:
            threading.Thread(target=refresh_due, args=args, name="live-refresh", daemon=True).start()
    return payload(conn, utcnow(), bool(key and pixel))
