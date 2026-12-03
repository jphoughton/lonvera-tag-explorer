"""Landing pages (Marketing metrics, /landing-pages): the shared rules of the view, and its page table.

NEW CUSTOMERS ONLY: every order, revenue, order value, conversion rate, cost per new customer and return on ad spend on this view counts a customer's first order.

No customer, order or revenue is ever traced to an ad:
  * orders    actual new-customer orders: all of them in the headline (analytics.orders_daily), by product bought and by checkout used (landing_new_orders). A page gets only online store orders
              whose visit began on it; Checkout Champ orders carry no page and stay in "Orders with no page";
  * visits    Upstack pixel sessions that viewed the page, added to cart, started checkout (page_visits_daily);
  * spend     Meta spend of each ad placed on pages in proportion to where its visits landed (page_ad_visits); the rest, and Google, are their own rows.
CPA = spend / actual new customers; ROAS = actual new-customer revenue / spend; cost per visitor = spend / visits. Missing data reads blank, not 0.

Shape (same as app/meta_pages.py): `build()` is a pure function of a *source*; `DbSource` reads Postgres and tests feed the same builders from made-up rows. app/landing_test.py uses the same source and the same page rules.
"""
from __future__ import annotations

import datetime as dt
import re

from etl import page_paths

from . import queries as q

REDIRECT_LINKS = ("/bl/sp", "/vb/sp", "/bf/sp")        # shop.lonvera.com ad addresses served by the redirect service
ALIAS_PRODUCTS = {"bl": "/bl/sp", "beef-liver": "/bl/sp", "vb": "/vb/sp", "vita-bull": "/vb/sp", "vital-bull": "/vb/sp", "bf": "/bf/sp", "bone-flex": "/bf/sp", "boneflex": "/bf/sp"}
REDIRECT_SINCE = dt.date(2026, 12, 1)
LANDING_PATH = re.compile(r"^/pages/(try-|lovin-|lp-|[^/]*(-lp(-|$)|landing|listicle|-pdp))")
PRODUCT_PATTERNS = (("vita-belle", r"vital?-?belle"), ("vita-bull", r"vital?-?l?-?bull|(^|[/-])vb([/-]|$)"), ("beef-liver", r"liver|(^|[/-])bl([/-]|$)"),
                    ("boneflex", r"bone-?flex|(^|[/-])bf([/-]|$)"))
ORDER_PRODUCT_SLUG = {"VitaBull": "vita-bull", "BeefLiver": "beef-liver", "Boneflex": "boneflex", "VitaBelle": "vita-belle"}
CHECKOUTS = {"CheckoutChamp": "Checkout Champ", "Shopify": "Shopify"}
SITES = ("lonvera.com", "shop.lonvera.com")

SMALL_PAGE_VISITS = 50                                  # below this, with no spend and no order, a page is folded into "other pages"
NO_VISIT = "Spend not matched to a page"
GOOGLE = "Google spend"
NO_PAGE = "Orders with no page"
NO_PRODUCT = "Orders with no product"
CHECKOUT_PATH = re.compile(r"^/(bl|vb|bf)/checkout(-[ab])?$")      # -a / -b: the checkout split test addresses (Aug 27 on); leaving them out hid their add to carts
CHECKOUT_PRODUCT = {"bl": "beef-liver", "vb": "vita-bull", "bf": "boneflex"}

# Which checkout a page sent people to is OBSERVED, per day: page_checkout_daily holds how many people went from the page to a Checkout Champ checkout address and to a Shopify checkout
# (etl/landing_funnel.py). No list of buy buttons is kept, so a page that moves is picked up by itself.
SIDE_SHARE = 0.7                # of a page's checkout starters on a day, this share on one checkout names the day; less on both is "mixed" (the day a page changed)
MIN_STARTERS = 5                # fewer starters than this say nothing: the nearest named day of the page within FILL_DAYS stands in
FILL_DAYS = 7
MIN_ARM_VISITS = 100            # fewer visits than this give no rate
MIN_ARM_SHARE = 0.10            # a checkout counts on a day only when it had this share of the product's visits (a trickle beside it would take all its stray orders)
MAX_UNKNOWN_SHARE = 0.10        # a day with more of a product's visits than this on pages whose checkout is not clear is left out
MIXED = "mixed"


class Checkouts:
    def __init__(self, rows: list[dict]):
        self.named: dict[str, dict] = {}
        for r in rows:
            c, s = int(r["champ"]), int(r["shopify"])
            if c + s >= MIN_STARTERS:
                side = "CheckoutChamp" if c / (c + s) >= SIDE_SHARE else "Shopify" if s / (c + s) >= SIDE_SHARE else MIXED
                self.named.setdefault(r["path"], {})[r["day"]] = side

    def of(self, path: str, day: dt.date) -> str | None:
        days = self.named.get(path) or {}
        if day in days:
            return days[day]
        near = sorted((abs((d - day).days), d) for d in days if abs((d - day).days) <= FILL_DAYS)
        return days[near[0][1]] if near else None

    def over(self, path: str, lo: dt.date, hi: dt.date) -> str | None:
        """The checkout of a page over a whole range: one name only when every named day agrees."""
        seen = {x for x in (self.of(path, lo + dt.timedelta(days=i)) for i in range((hi - lo).days + 1)) if x}
        return None if not seen else next(iter(seen)) if len(seen) == 1 else MIXED


def checkouts_from(src, lo: dt.date, hi: dt.date) -> Checkouts:
    return Checkouts(src.checkout_days(lo - dt.timedelta(days=FILL_DAYS), hi + dt.timedelta(days=FILL_DAYS)))


def checkout_slug(path: str) -> str | None:
    m = CHECKOUT_PATH.match(path or "")
    return CHECKOUT_PRODUCT[m.group(1)] if m else None
CAPTION = "New customers only. CPA = spend / new customers; ROAS = new-customer revenue / spend. Spend is placed on pages by where each ad’s visits landed."


UNCLEAR = "Checkout not clear"


def _f(x):
    return None if x is None else float(x)


def _div(a, b, nd):
    if a is None or b is None or float(b) == 0:
        return None
    return round(float(a) / float(b), nd)


def _iso(d):
    return d.isoformat() if d else None


def _add(a, b):
    """None-aware sum: missing stays missing until something is added."""
    if b is None:
        return a
    return float(b) if a is None else a + float(b)


def entry_key(key: str) -> str:
    """A source-prefixed spelling of an ad link (/fb/bl) is the same entry as the plain link (/bl/sp)."""
    parts = key.split("/")
    if len(parts) == 3 and parts[1] not in ("pages", "products", "collections") and parts[2] in ALIAS_PRODUCTS:
        return ALIAS_PRODUCTS[parts[2]]
    return key


def page_product(key: str, ad_products: dict[str, str]) -> str | None:
    """The product the address names, else the product most of the ads linking to it advertise, else unknown."""
    for slug, rx in PRODUCT_PATTERNS:
        if re.search(rx, key):
            return slug
    return ad_products.get(key)


def site_of(key: str) -> str | None:
    """The website a page key lives on. Upstack reports paths without a host: Shopify's page shapes are lonvera.com, everything else is shop.lonvera.com."""
    if not key.startswith("/"):
        return None
    return SITES[0] if key == "/" or key.startswith(("/pages/", "/collections/", "/products/")) else SITES[1]


def label(key: str) -> str:
    site = site_of(key)
    return key if site is None else site + key


class PageRules:
    """The ads' destinations and what follows from them: which addresses are landing pages and which product each belongs to."""

    def __init__(self, links: list[dict], product_names: dict):
        self.names = product_names
        self.ad_pages: dict[str, set] = {}
        votes: dict[str, dict[str, int]] = {}
        for r in links:
            key = page_paths.page_key(r["url"])
            if key is None or key == page_paths.PRIVATE_KEY:
                continue
            self.ad_pages.setdefault(r["ad_id"], set()).add(key)
            if r.get("product") in product_names:
                votes.setdefault(key, {})
                votes[key][r["product"]] = votes[key].get(r["product"], 0) + 1
        self.ad_products = {k: max(sorted(v), key=v.get) for k, v in votes.items()}
        self.destinations = set().union(*self.ad_pages.values()) if self.ad_pages else set()

    def is_landing(self, key: str | None) -> bool:
        return bool(key) and key != page_paths.PRIVATE_KEY and (key in self.destinations or key in REDIRECT_LINKS or bool(LANDING_PATH.search(key)))

    def product(self, key: str) -> str | None:
        return page_product(key, self.ad_products)

    def destination(self, ad_id: str) -> str | None:
        pages = self.ad_pages.get(ad_id) or set()
        return next(iter(pages)) if len(pages) == 1 else None


class DbSource:
    def __init__(self, conn):
        self.conn = conn

    def _rows(self, sql, args=()):
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def ad_spend(self, lo, hi) -> list[dict]:
        return self._rows("""SELECT d.ad_id, max(d.product_slug) AS product, sum(d.spend) AS spend FROM analytics.meta_ad_daily d WHERE d.day BETWEEN %s AND %s GROUP BY d.ad_id""", (lo, hi))

    def daily(self, lo, hi) -> list[dict]:
        """One row per day of the window: Meta spend, Google spend, all new customers and their revenue."""
        return self._rows("""SELECT g.day::date AS day, m.spend AS meta_spend, x.spend AS google_spend, o.new_customers, o.new_customer_revenue AS revenue
                             FROM generate_series(%s::date, %s::date, interval '1 day') g(day)
                             LEFT JOIN (SELECT day, sum(spend) AS spend FROM analytics.meta_ad_daily GROUP BY day) m ON m.day = g.day::date
                             LEFT JOIN (SELECT day, sum(spend) AS spend FROM public.google_daily GROUP BY day) x ON x.day = g.day::date
                             LEFT JOIN analytics.orders_daily o ON o.day = g.day::date ORDER BY 1""", (lo, hi))

    def ad_visits(self, lo, hi) -> list[dict]:
        return self._rows("SELECT ad_id, path, sum(visits) AS visits FROM public.page_ad_visits WHERE day BETWEEN %s AND %s GROUP BY 1, 2", (lo, hi))

    def ad_links(self) -> list[dict]:
        """Every (ad, page address) ever found, with the ad's product."""
        return self._rows("""SELECT a.ad_id, l.url, m.product_slug AS product FROM public.landing_page_ads a JOIN public.landing_pages l ON l.id = a.landing_page_id
                             LEFT JOIN analytics.meta_ads m ON m.ad_id = a.ad_id""")

    def ads(self, ids: list[str], names: list[str]) -> list[dict]:
        if not ids and not names:
            return []
        return self._rows("SELECT ad_id, ad_name, adset_id, adset_name FROM analytics.meta_ads WHERE ad_id = ANY(%s) OR ad_name = ANY(%s)", (ids, names))

    def orders(self, lo, hi) -> list[dict]:
        """New customers' first orders."""
        return self._rows("""SELECT order_date, processed_at, checkout, product, total_price, landing_path, redirect_tag, utm_content, utm_term
                             FROM public.landing_new_orders WHERE order_date BETWEEN %s AND %s""", (lo, hi))

    def visits(self, lo, hi) -> list[dict]:
        return self._rows("SELECT day, path, visits, atc_visits, ic_visits FROM public.page_visits_daily WHERE day BETWEEN %s AND %s", (lo, hi))

    def checkout_starts(self, lo, hi) -> list[dict]:
        return self._rows("SELECT day, shopify, champ FROM public.checkout_starts_daily WHERE day BETWEEN %s AND %s", (lo, hi))

    def checkout_days(self, lo, hi) -> list[dict]:
        return self._rows("SELECT day, path, champ, shopify FROM public.page_checkout_daily WHERE day BETWEEN %s AND %s", (lo, hi))

    def product_spend_daily(self, lo, hi) -> list[dict]:
        return self._rows("SELECT day, product_slug AS product, sum(spend) AS spend FROM analytics.meta_ad_daily WHERE day BETWEEN %s AND %s GROUP BY 1, 2", (lo, hi))

    def funnel_windows(self, lo, hi) -> list[tuple]:
        """Stored Upstack funnel date ranges that could stand for [lo, hi]."""
        rows = self._rows("SELECT DISTINCT date_from, date_to FROM public.landing_funnel WHERE date_to BETWEEN %s AND %s", (hi - dt.timedelta(days=FUNNEL_STALE_DAYS), hi))
        return [(r["date_from"], r["date_to"]) for r in rows]

    def funnel(self, lo, hi) -> list[dict]:
        return self._rows("SELECT level, product, checkout, path, visitors, atc, checkout_started, purchases FROM public.landing_funnel WHERE date_from = %s AND date_to = %s", (lo, hi))

    def spans(self) -> dict:
        """First and last day each source holds: {visits|ad_visits|orders|spend|actuals: (first, last)}."""
        out = {}
        for key, sql in (("visits", "SELECT min(day) AS a, max(day) AS b FROM public.page_visits_daily"),
                         ("ad_visits", "SELECT min(day) AS a, max(day) AS b FROM public.page_ad_visits"),
                         ("orders", "SELECT min(order_date) AS a, max(order_date) AS b FROM public.landing_new_orders"),
                         ("spend", "SELECT min(day) AS a, max(day) AS b FROM analytics.meta_ad_daily"),
                         ("actuals", "SELECT min(day) AS a, max(day) AS b FROM analytics.orders_daily")):
            r = self.conn.execute(sql).fetchone()
            out[key] = (r["a"], r["b"])
        return out

    def product_names(self) -> dict[str, str]:
        return {r["slug"]: r["name"] for r in self._rows("SELECT slug, name FROM public.products ORDER BY sort_order, slug")}

REASONS = {
    "visitors": "No visit recorded on this address for these days",
    "cost_per_visitor": "Needs spend and visits",
    "atc": "No add to cart is tracked on this address (the buy button skips the cart, or Checkout Champ does not send it)",
    "checkout_started": "Checkout start is not tracked per page: it fires on the checkout address (Shopify checkout addresses name no product or page)",
    "spend": "No ad spend was placed here", "orders": "No new-customer order", "cvr": "Needs visits and orders", "aov": "No orders", "cpa": "Needs spend and orders", "roas": "Needs spend and orders",
}
NO_PAGE_REASON = "Checkout Champ orders carry no page, so no order, conversion rate, AOV, CPA or ROAS can be given per page"


def _row(label_, level, spend, visitors, atc, started, orders, revenue, **extra) -> dict:
    m = {"spend": None if not spend else round(spend, 2), "visitors": visitors or None, "atc": atc or None, "checkout_started": started or None, "orders": orders or None}
    m["cost_per_visitor"] = _div(spend, visitors, 2) if spend and visitors else None
    m["cvr"] = _div(orders, visitors, 4) if orders else None
    m["aov"] = _div(revenue, orders, 2) if orders else None
    m["cpa"] = _div(spend, orders, 2) if spend and orders else None
    m["roas"] = _div(revenue, spend, 2) if spend and orders else None
    why = {k: REASONS[k] for k, v in m.items() if v is None and k in REASONS}
    return {"label": label_, "level": level, **m, "why": why, **extra}


def _periods(daily: list[dict], grain: str, lo: dt.date, hi: dt.date) -> list[dict]:
    """Weeks (Monday to Sunday) or months of the daily rows. Sums first, then ratios from the sums; `partial` marks a period the range does not hold whole."""
    groups: dict[dt.date, list] = {}
    for r in daily:
        d = dt.date.fromisoformat(r["day"])
        groups.setdefault(d - dt.timedelta(days=d.weekday()) if grain == "week" else d.replace(day=1), []).append(r)
    out = []
    for start, rows in sorted(groups.items()):
        end = start + dt.timedelta(days=6) if grain == "week" else (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        total = lambda k: None if all(r[k] is None for r in rows) else sum(r[k] or 0 for r in rows)
        pair = lambda a, b, nd: _div(sum(r[a] for r in rows if r[a] is not None and r[b] is not None) or None,
                                     sum(r[b] for r in rows if r[a] is not None and r[b] is not None) or None, nd)
        def whole(*keys):                          # sums only when every day of the period has every figure: no partial count, no ratio over some of the days
            if any(r[k] is None for r in rows for k in keys):
                return [None] * len(keys)
            return [sum(r[k] for r in rows) for k in keys]

        def over(a, b, nd):
            x, y = whole(a, b)
            return _div(x, y, nd) if y else None

        out.append({"day": _iso(start), "from": _iso(max(start, lo)), "to": _iso(min(end, hi)), "partial": start < lo or end > hi,
                    **{k: total(k) for k in ("visitors", "atc", "orders", "revenue", "spend")},
                    "atc_rate": pair("atc", "visitors", 4), "cvr": pair("orders", "visitors", 4), "cost_per_visitor": pair("spend", "visitors", 2), "cpa": pair("spend", "orders", 2),
                    "checkout_started": whole("checkout_started")[0], "start_rate": over("checkout_started", "visitors", 4), "cost_per_atc": over("spend", "atc", 2),
                    "cost_per_start": over("spend", "checkout_started", 2), "roas": over("revenue", "spend", 2)})
    return out


def place_spend(src, rules: "PageRules", names: dict, lo: dt.date, hi: dt.date) -> tuple[float, dict, dict]:
    """(all Meta spend, {page path: spend placed on it by where each ad's visits landed}, {product: spend of ads with no such visit})."""
    ad_pages: dict[str, dict] = {}
    for r in src.ad_visits(lo, hi):
        if rules.is_landing(r["path"]) and checkout_slug(r["path"]) is None:
            ad_pages.setdefault(r["ad_id"], {})[r["path"]] = float(r["visits"])
    meta_spend, placed, no_visit = 0.0, {}, {}
    for r in src.ad_spend(lo, hi):
        spend, slug = _f(r["spend"]) or 0.0, r.get("product") if r.get("product") in names else None
        meta_spend += spend
        # an ad's spend stays within its product: only its visits to that product's pages (or pages naming no product) share it
        got = {p: v for p, v in (ad_pages.get(r["ad_id"]) or {}).items() if slug is None or rules.product(p) in (slug, None)}
        total = sum(got.values())
        if not total:
            no_visit[slug] = no_visit.get(slug, 0.0) + spend
        for path, v in got.items():
            placed[path] = placed.get(path, 0.0) + spend * v / total
    return meta_spend, placed, no_visit


def checkout_projection(src, rules: "PageRules", names: dict, lo: dt.date, hi: dt.date, spans: dict) -> dict:
    """What CPA and ROAS would be if all of a product's visits went to one checkout: product cost per visitor against that checkout's own conversion rate and order value.

    The checkout of each page on each day is the one its visitors were seen to reach. A product's day counts when its checkout is clear for nearly all visits; a checkout counts on a day when
    it carried a real share of them. Each row says which days it used."""
    first_v, last_v = spans["visits"]
    out = {"from": None, "to": None, "asked_from": _iso(lo), "asked_to": _iso(hi), "rows": []}
    if first_v is None:
        return out
    first, last = max(lo, first_v), min(hi, last_v)
    if last < first:
        return out
    out.update({"from": _iso(first), "to": _iso(last)})
    seen_checkouts = checkouts_from(src, first, last)
    visits: dict[str, dict] = {}                            # product -> day -> {checkout: visits}
    for r in src.visits(first, last):
        path = r["path"]
        slug = None if checkout_slug(path) or not rules.is_landing(path) else rules.product(path)
        if slug not in names or slug not in ORDER_PRODUCT_SLUG.values():
            continue
        side = seen_checkouts.of(path, r["day"])
        acc = visits.setdefault(slug, {}).setdefault(r["day"], {"CheckoutChamp": 0, "Shopify": 0, None: 0})
        acc[side if side in CHECKOUTS else None] += int(r["visits"])
    spend: dict[tuple, float] = {}
    for r in src.product_spend_daily(first, last):
        spend[(r["day"], r["product"])] = spend.get((r["day"], r["product"]), 0.0) + (_f(r["spend"]) or 0.0)
    bought: dict[tuple, list] = {}
    for o in src.orders(first, last):
        bought.setdefault((ORDER_PRODUCT_SLUG.get(o.get("product")), o["checkout"], o["order_date"]), []).append(float(o["total_price"]))
    for slug, days in visits.items():
        clear = sorted(d for d, v in days.items() if sum(v.values()) and v[None] / sum(v.values()) <= MAX_UNKNOWN_SHARE)
        total = sum(sum(days[d].values()) for d in clear)
        cost = sum(spend.get((d, slug), 0.0) for d in clear)
        cpv = cost / total if cost and total else None
        row = {"slug": slug, "name": names[slug], "visitors": total or None, "cost_per_visitor": None if cpv is None else round(cpv, 2), "days": len(clear),
               "from": _iso(clear[0]) if clear else None, "to": _iso(clear[-1]) if clear else None,
               "why": None if clear else "On every day too many visits were on pages whose checkout is not clear"}
        for field, code in (("shopify", "Shopify"), ("champ", "CheckoutChamp")):
            mine = [d for d in clear if days[d][code] >= MIN_ARM_SHARE * sum(days[d].values())]
            n = sum(days[d][code] for d in mine)
            totals = [t for d in mine for t in bought.get((slug, code, d), [])]
            ok = n >= MIN_ARM_VISITS and bool(totals)
            cvr = len(totals) / n if ok else None
            aov = sum(totals) / len(totals) if totals else None
            row[field] = {"visitors": n or None, "orders": len(totals) or None, "cvr": None if cvr is None else round(cvr, 4), "aov": None if aov is None else round(aov, 2),
                          "cpa": round(cpv / cvr, 2) if ok and cpv else None, "roas": round(aov * cvr / cpv, 2) if ok and cpv else None,
                          "days": len(mine), "from": _iso(mine[0]) if mine else None, "to": _iso(mine[-1]) if mine else None}
        out["rows"].append(row)
    out["rows"].sort(key=lambda r: -(r["visitors"] or 0))
    return out


# ---------------------------------------------------------------- page results: Upstack people (etl/landing_funnel.py), the same basis for both checkouts

FUNNEL_STALE_DAYS = 3                       # a stored range of the same length ending this much earlier may stand in (the nightly pull trails the ads)
FUNNEL_MAX_DAYS = 90
FUNNEL_REASONS = {
    "visitors": "Too few visits on this address for its own count", "purchases": "Too few visits on this address for its own count",
    "atc": "Add to cart is not tracked on Checkout Champ pages, nor given for a page that changed checkout",
    "checkout_started": "Given per checkout; not for a page that changed checkout",
    "cvr": "Needs visitors and purchases", "spend": "No ad spend was placed here", "cpa": "Needs spend and purchases",
}


def _funnel_row(label_, level, spend, counts, **extra) -> dict:
    c = counts or {}
    m = {"spend": round(spend, 2) if spend and spend >= 0.5 else None, **{k: c.get(k) for k in ("visitors", "atc", "checkout_started", "purchases")}}
    m["cvr"] = _div(m["purchases"], m["visitors"], 4) if m["purchases"] is not None else None
    m["cpa"] = _div(m["spend"], m["purchases"], 2) if m["spend"] and m["purchases"] else None
    return {"label": label_, "level": level, **m, "why": {k: FUNNEL_REASONS[k] for k, v in m.items() if v is None and k in FUNNEL_REASONS}, **extra}


def page_funnel(src, rules: "PageRules", names: dict, lo: dt.date, hi: dt.date) -> dict:
    """Product -> checkout -> page rows of Upstack people for [lo, hi], or the closest stored range of the same length; a message when none is stored."""
    out = {"from": None, "to": None, "message": None, "products": [], "total": None, "coverage": [], "overlap": None}
    days = (hi - lo).days + 1
    if days < 1:
        return out
    if days > FUNNEL_MAX_DAYS:
        out["message"] = f"Upstack counts people over {FUNNEL_MAX_DAYS} days at most. Pick a shorter range."
        return out
    stored = [w for w in src.funnel_windows(lo, hi) if (w[1] - w[0]).days + 1 == days]
    if (lo, hi) in stored:
        a, b = lo, hi
    elif stored:
        a, b = max(stored, key=lambda w: w[1])
    else:
        out["message"] = "Counts of people do not add up across days, so they are stored for set ranges only: 1d, 7d, 14d, 30d, 60d, 90d, MTD, and whole weeks and months."
        return out
    rows = src.funnel(a, b)
    out.update({"from": _iso(a), "to": _iso(b)})
    spend = place_spend(src, rules, names, a, b)[1]
    seen_checkouts = checkouts_from(src, a, b)
    checkout_of = lambda p: seen_checkouts.over(p, a, b)
    by = {(r["level"], r["product"], r["checkout"], r["path"]): r for r in rows}
    spend_of: dict[str, dict] = {}                          # product -> {path: spend}
    for path, v in spend.items():
        slug = rules.product(path)
        spend_of.setdefault(slug if slug in names else "other", {})[path] = v
    listed_purchases = 0
    for slug in sorted({r["product"] for r in rows if r["level"] == "product"}):
        mine = spend_of.get(slug, {})
        pages = [r for r in rows if r["level"] == "page" and r["product"] == slug]
        listed = {r["path"] for r in pages}
        listed_purchases += sum(r["purchases"] for r in pages)

        def page_rows(code=None):
            got = [_funnel_row(label(r["path"]), "page", mine.get(r["path"]), r, key=r["path"]) for r in pages if code is None or r["checkout"] == code]
            got.sort(key=lambda r: (-(r["spend"] or 0), -(r["visitors"] or 0)))
            rest = [p for p, v in mine.items() if p not in listed and v >= 0.5 and (code is None or checkout_of(p) == code)]
            if rest:
                got.append(_funnel_row(f"{len(rest)} quieter pages", "page", sum(mine[p] for p in rest), None, key="small"))
            return got

        groups = [r for r in rows if r["level"] == "checkout" and r["product"] == slug]
        if groups:
            kids = []
            for g in groups:
                code = g["checkout"]
                kids.append({**_funnel_row(CHECKOUTS[code], "checkout", sum(v for p, v in mine.items() if checkout_of(p) == code), g), "rows": page_rows(code)})
            kids.sort(key=lambda r: -(r["spend"] or 0))
            kids += [r for r in page_rows() if r["key"] != "small" and checkout_of(r["key"]) not in CHECKOUTS]
        else:
            kids = page_rows()
        out["products"].append({**_funnel_row(names.get(slug) or "Other", "product", sum(mine.values()), by.get(("product", slug, "", "")), slug=slug), "rows": kids})
    out["products"].sort(key=lambda r: -(r["spend"] or 0))
    total = by.get(("total", "", "", ""))
    if total:
        out["total"] = _funnel_row("All landing pages", "total", sum(spend.values()), total)
        out["overlap"] = {"page_rows": listed_purchases, "people": total["purchases"]}
    orders = {}
    for o in src.orders(a, b):
        orders[o["checkout"]] = orders.get(o["checkout"], 0) + 1
    for code, name in CHECKOUTS.items():
        seen = by.get(("paid", "", code, ""))
        if seen and orders.get(code):
            out["coverage"].append({"checkout": name, "upstack": seen["purchases"], "orders": orders[code], "share": round(seen["purchases"] / orders[code], 4)})
    return out


def build(src, w: q.WindowSpec, meta: q.DataMeta) -> dict:
    lo, hi = w.span(meta)
    spans = src.spans()
    for key in ("spend", "actuals", "orders"):                      # one window for every money and order figure: days all three hold
        if spans[key][1] is not None:
            hi = min(hi, spans[key][1])
    names = src.product_names()
    rules = PageRules(src.ad_links(), names)
    landing = lambda path: rules.is_landing(path) and checkout_slug(path) is None
    first_v, last_v = spans["visits"]
    has_visits = first_v is not None and first_v <= lo and last_v >= hi          # a visit figure over part of the window is not shown

    meta_spend, placed, no_visit = place_spend(src, rules, names, lo, hi)
    pages: dict[str, dict] = {}
    page = lambda key: pages.setdefault(key, {"spend": 0.0, "orders": 0, "revenue": 0.0, "visitors": 0, "atc": 0, "started": 0})
    for key, spend in placed.items():
        page(key)["spend"] += spend

    bought: dict[tuple, list] = {}                                  # (product, checkout) -> [orders, revenue]
    for o in src.orders(lo, hi):
        slug = ORDER_PRODUCT_SLUG.get(o.get("product"))
        if slug is None:
            continue
        checkout, price = CHECKOUTS[o["checkout"]], float(o["total_price"])
        acc = bought.setdefault((slug, checkout), [0, 0.0])
        acc[0] += 1
        acc[1] += price
        path = o.get("landing_path")
        if o["checkout"] == "Shopify" and path and landing(path) and rules.product(path) in (slug, None):
            pg = page(path)
            pg["orders"] += 1
            pg["revenue"] += price
            pg["slug"] = slug

    seen_checkouts = checkouts_from(src, lo, hi)
    split: dict[str, dict] = {}                                     # page -> {checkout or None: [visits, add to cart, checkout started]}
    steps: dict[str, dict] = {}                                     # Checkout Champ's own checkout addresses, by product
    by_day: dict = {}
    for r in src.visits(lo, hi):
        path, v, atc, ic = r["path"], int(r["visits"]), int(r["atc_visits"] or 0), int(r.get("ic_visits") or 0)
        day = by_day.setdefault(r["day"], {"visitors": 0, "atc": 0})
        if checkout_slug(path):
            day["atc"] += atc
            if has_visits:
                acc = steps.setdefault(checkout_slug(path), {"atc": 0, "started": 0})
                acc["atc"] += atc
                acc["started"] += ic
        elif landing(path):
            day["visitors"] += v
            day["atc"] += atc
            if has_visits:
                acc = page(path)
                acc["visitors"] += v
                acc["atc"] += atc
                acc["started"] += ic
                side = seen_checkouts.of(path, r["day"])
                part = split.setdefault(path, {}).setdefault(side if side in CHECKOUTS else None, [0, 0, 0])
                part[0] += v
                part[1] += atc
                part[2] += ic

    tree: dict = {}
    for key, acc in pages.items():
        if not (acc["spend"] >= 0.5 or acc["orders"] or acc["visitors"]):
            continue
        tree.setdefault(rules.product(key) or acc.get("slug"), []).append((key, acc))
    for slug, _checkout in bought:
        tree.setdefault(slug, [])
    for slug in no_visit:
        tree.setdefault(slug, [])

    add = lambda accs, f: sum(a[f] for a in accs)

    def by_checkout(key, acc) -> dict:
        """The page's figures divided between the checkouts it was seen to use, by the visits of each day; spend follows the visits. Orders stay on Shopify, the only checkout that records a page."""
        parts = split.get(key) or {}
        total = sum(p[0] for p in parts.values())
        if not total:
            return {"Shopify" if acc["orders"] else seen_checkouts.over(key, lo, hi): acc}
        got = {}
        for side, (v, atc, ic) in parts.items():
            got[side] = {"spend": acc["spend"] * v / total, "visitors": v, "atc": atc, "started": ic, "orders": 0, "revenue": 0.0}
        if acc["orders"]:
            got.setdefault("Shopify", {"spend": 0.0, "visitors": 0, "atc": 0, "started": 0, "orders": 0, "revenue": 0.0}).update(orders=acc["orders"], revenue=acc["revenue"])
        return got

    def page_rows(entries, orders, revenue, code=None):
        """Page rows of one checkout (or of a whole product), and the orders no page of theirs holds."""
        rows = []
        for k, a in entries:
            r = _row(label(k), "page", a["spend"], a["visitors"], a["atc"], a["started"], a["orders"], a["revenue"], key=k)
            if code == "CheckoutChamp":
                r.update(orders=None, cvr=None, aov=None, cpa=None, roas=None)
                r["why"].update({f: NO_PAGE_REASON for f in ("orders", "cvr", "aov", "cpa", "roas")})
            rows.append(r)
        rows.sort(key=lambda r: (-(r["spend"] or 0), -(r["visitors"] or 0), r["label"]))
        small = {k for k, a in entries if a["spend"] < 0.5 and not a["orders"] and a["visitors"] < SMALL_PAGE_VISITS}
        if len(small) > 1:                                  # stray addresses with a handful of visits become one row
            rows = [r for r in rows if r["key"] not in small]
            few = [a for k, a in entries if k in small]
            rows.append(_row(f"{len(small)} other pages", "page", 0, add(few, "visitors"), add(few, "atc"), add(few, "started"), 0, 0, key="small"))
        rest_n, rest_v = orders - add([a for _k, a in entries], "orders"), revenue - add([a for _k, a in entries], "revenue")
        if rest_n > 0:
            rows.append(_row(NO_PAGE, "page", 0, 0, 0, 0, rest_n, rest_v, key="no_page"))
        return rows

    products, on_pages = [], 0
    for slug, entries in tree.items():
        accs = [a for _k, a in entries]
        orders = sum(bought.get((slug, c), [0, 0])[0] for c in CHECKOUTS.values())
        revenue = sum(bought.get((slug, c), [0, 0.0])[1] for c in CHECKOUTS.values())
        own = steps.get(slug) or {"atc": 0, "started": 0}
        total_v = add(accs, "visitors")
        on_pages += add(accs, "orders")
        groups: dict = {}
        for k, a in entries:
            for side, part in by_checkout(k, a).items():
                groups.setdefault(side if side in CHECKOUTS else None, []).append((k, part))
        for code, checkout in CHECKOUTS.items():
            if (slug, checkout) in bought:
                groups.setdefault(code, [])
        rows = []
        for code, mine in groups.items():
            got = [a for _k, a in mine]
            n, rev = bought.get((slug, CHECKOUTS[code]), [0, 0.0]) if code else (0, 0.0)
            cc = own if code == "CheckoutChamp" else {"atc": 0, "started": 0}
            rows.append({**_row(CHECKOUTS.get(code) or UNCLEAR, "checkout", add(got, "spend"), add(got, "visitors"), add(got, "atc") + cc["atc"],
                                cc["started"] or add(got, "started"), n, rev), "rows": page_rows(mine, n, rev, code)})
        rows.sort(key=lambda r: -(r["spend"] or 0))
        if no_visit.get(slug):
            rows.append({**_row(NO_VISIT, "checkout", no_visit[slug], 0, 0, 0, 0, 0), "rows": []})
        products.append({**_row(names.get(slug) or "Other", "product", add(accs, "spend") + no_visit.get(slug, 0.0), total_v,
                                add(accs, "atc") + own["atc"], own["started"] + add(accs, "started"), orders, revenue, slug=slug or "other"), "rows": rows})
    products.sort(key=lambda r: -(r["spend"] or 0))

    daily_rows = src.daily(lo, hi) if lo <= hi else []
    total_of = lambda k: None if all(r[k] is None for r in daily_rows) else sum(_f(r[k]) or 0 for r in daily_rows)
    google, n, revenue = total_of("google_spend") or 0.0, total_of("new_customers"), total_of("revenue")
    n = None if n is None else int(n)
    spend = meta_spend + google
    visits = add(pages.values(), "visitors") or None
    headline = {"spend": round(spend, 2) if spend else None, "meta_spend": round(meta_spend, 2), "google_spend": google, "new_customers": n, "revenue": revenue,
                "visitors": visits, "cost_per_visitor": _div(spend, visits, 2) if spend and visits else None,
                "cpa": _div(spend, n, 2) if spend and n else None, "roas": _div(revenue, spend, 2) if spend and revenue is not None else None}

    # people who started checkout that day, both checkouts: Shopify checkout starts plus views of the Checkout Champ checkout addresses
    started_on = {r["day"]: int(r["shopify"]) + int(r["champ"]) for r in (src.checkout_starts(lo, hi) if lo <= hi else [])}
    daily = []
    for r in daily_rows:
        seen = by_day.get(r["day"]) or {}
        sp = None if r["meta_spend"] is None and r["google_spend"] is None else (_f(r["meta_spend"]) or 0) + (_f(r["google_spend"]) or 0)
        v, atc, orders, rev = seen.get("visitors") or None, seen.get("atc") or None, _f(r["new_customers"]), _f(r["revenue"])
        daily.append({"day": _iso(r["day"]), "visitors": v, "atc": atc, "orders": orders, "atc_rate": _div(atc, v, 4), "cvr": _div(orders, v, 4), "revenue": rev, "spend": sp,
                      "cost_per_visitor": _div(sp, v, 2), "cpa": _div(sp, orders, 2),
                      "checkout_started": started_on.get(r["day"]), "start_rate": _div(started_on.get(r["day"]), v, 4), "cost_per_atc": _div(sp, atc, 2) if sp else None,
                      "cost_per_start": _div(sp, started_on.get(r["day"]), 2) if sp else None, "roas": _div(rev, sp, 2) if sp and rev is not None else None})

    unassigned = []
    if google:
        unassigned.append(_row(GOOGLE, "unassigned", google, 0, 0, 0, 0, 0, key="google"))
    no_product = None
    if n is not None:
        rest_n = n - sum(v[0] for v in bought.values())
        if rest_n:
            no_product = _row(NO_PRODUCT, "unassigned", 0, 0, 0, 0, rest_n, (revenue or 0) - sum(v[1] for v in bought.values()), key="no_product")
            unassigned.append(no_product)
    total = _row("Total", "total", spend, visits, None, None, n, revenue or 0)
    total.update(cpa=headline["cpa"], roas=headline["roas"])

    notes = [] if n is None else [f"{n - on_pages:,} of {n:,} orders have no page evidence: Checkout Champ orders carry no page."]
    warnings = []
    if not has_visits:
        warnings.append("Visits are not loaded for every day of this range, so visit totals, cost per visitor and conversion are blank in the headline and table." if first_v else "Visits are not loaded yet.")
    first_av, last_av = spans["ad_visits"]
    if first_av is None:
        warnings.append("Where ads’ visits land is not loaded yet, so no spend is placed on pages.")
    elif first_av > lo or last_av < hi:
        warnings.append(f"Ad visits are loaded {first_av:%b} {first_av.day} to {last_av:%b} {last_av.day} only; spend on other days is placed by those shares.")
    return {"view": "landing-pages", "window": w.info(meta), "range": {"from": _iso(lo), "to": _iso(hi), "days": (hi - lo).days + 1}, "headline": headline, "products": products,
            "unassigned": unassigned, "total": total, "daily": daily,
            "weekly": _periods(daily, "week", lo, hi), "monthly": _periods(daily, "month", lo, hi), "checkout_projection": checkout_projection(src, rules, names, lo, hi, spans), "page_funnel": page_funnel(src, rules, names, lo, hi), "orders_without_page": None if n is None else n - on_pages, "notes": notes, "caption": CAPTION,
            "warning": " ".join(warnings) or None}
