"""Landing pages (Marketing metrics, /landing-pages): the shared rules of the view, and its page table.

NEW CUSTOMERS ONLY: every order, revenue, order value, conversion rate, cost per new customer and return on ad spend on this view counts a customer's first order.

Three attributions, never mixed in one ratio:
  * visits    Upstack pixel sessions that viewed the page, and that added to cart on it (page_visits_daily);
  * orders    new customers' first orders from Shopify (landing_new_orders). Online store orders go to the first page of the visit; Checkout Champ orders carry no page, so the page table places
              them by the destination of the ad named in their tracking tags (the conversion rate section leaves them unplaced);
  * spend     each Meta ad's spend goes to the page its link points at (landing_page_ads); Upstack new-customer revenue and new customers of the SAME ads give ROAS and CPA.
Anything unmatched is its own row and is never spread across pages. Missing data reads blank, not 0.

Shape (same as app/meta_pages.py): `build()` is a pure function of a *source*; `DbSource` reads Postgres and tests feed the same builders from made-up rows. app/landing_conversion.py and
app/landing_test.py use the same source and the same page rules.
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

NO_DESTINATION = "Meta ads with no known link"
MANY_DESTINATIONS = "Meta ads linking to more than one page"
OTHER_PAGE = "Orders that started on a page no ad links to"
NO_PAGE = "Orders with no page recorded"

NEW_ONLY = "New customers only: orders, revenue, order value, conversion rate, cost per new customer and return on ad spend count a customer’s first order."
CAPTION = ("Visits: Upstack pixel sessions that viewed the page; share of visits is the page’s part of the visits to the pages listed. "
           "Orders and AOV (average order value: revenue of those orders divided by the orders, tax and shipping in, before refunds): new customers’ first Shopify orders; an online store order goes to "
           "the first page of the visit, a Checkout Champ order to the page linked by the ad named in its tracking tags. Declined Checkout Champ cards never become orders. "
           "Meta spend: spend of the ads whose link goes to the page; share of spend is out of all Meta spend shown. The link is the one recorded for the ad; where an ad was later pointed elsewhere or its page "
           "forwards visitors, its spend stays on the recorded page while the visits show where people went. "
           "NC revenue and new customers: Upstack new-customer (NC) figures credited to those same ads (any click in the last 30 days). "
           "NC ROAS (return on ad spend): that revenue divided by their Meta spend. CPA (cost per new customer): their Meta spend divided by those new customers. "
           "Orders and AOV come from order records and do not feed NC ROAS or CPA.")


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


class AdTags:
    """The page of the ad a Checkout Champ order's tags name. Tags come in two shapes: an ad id (in utm_content or utm_term), or the ad name in utm_content with the ad set (id or name)
    in utm_term. A name shared by several ads counts only when every one of them that has a known link points at the same single page."""

    def __init__(self, src, rules: PageRules, orders: list[dict]):
        champ = [o for o in orders if o["checkout"] == "CheckoutChamp"]
        ids = sorted({v for o in champ for v in (o.get("utm_content"), o.get("utm_term")) if v and v.isdigit()})
        names = sorted({o["utm_content"] for o in champ if o.get("utm_content") and not o["utm_content"].isdigit()})
        found = src.ads(ids, names) if champ else []
        self.rules = rules
        self.by_id = {a["ad_id"]: a for a in found}
        self.by_name: dict[str, list] = {}
        for a in found:
            self.by_name.setdefault(a["ad_name"], []).append(a)

    def page(self, o: dict) -> str | None:
        content, term = o.get("utm_content"), o.get("utm_term")
        for v in (content, term):
            if v and v in self.by_id:
                return self.rules.destination(v)
        cands = self.by_name.get(content) or [] if content else []
        if term:
            field = "adset_id" if term.isdigit() else "adset_name"
            cands = [a for a in cands if a.get(field) == term]
        pages: set = set()
        for a in cands:
            pages |= self.rules.ad_pages.get(a["ad_id"]) or set()
        return next(iter(pages)) if len(pages) == 1 else None


class DbSource:
    def __init__(self, conn):
        self.conn = conn

    def _rows(self, sql, args=()):
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def ad_daily(self, lo, hi) -> list[dict]:
        """Per day and ad: Meta spend, and Upstack new-customer revenue and new customers (up_spend = the spend of the rows Upstack is loaded for)."""
        return self._rows("""SELECT d.day, d.ad_id, max(d.product_slug) AS product, sum(d.spend) AS spend, sum(d.spend) FILTER (WHERE d.upstack_new_customers IS NOT NULL) AS up_spend,
                                    sum(d.upstack_new_customer_revenue) AS nc_revenue, sum(d.upstack_new_customers) AS new_customers
                             FROM analytics.meta_ad_daily d WHERE d.day BETWEEN %s AND %s GROUP BY d.day, d.ad_id""", (lo, hi))

    def ad_spend(self, lo, hi) -> list[dict]:
        return self._rows("""SELECT d.ad_id, max(d.product_slug) AS product, sum(d.spend) AS spend, sum(d.spend) FILTER (WHERE d.upstack_new_customers IS NOT NULL) AS up_spend,
                                    sum(d.upstack_new_customer_revenue) AS nc_revenue, sum(d.upstack_new_customers) AS new_customers
                             FROM analytics.meta_ad_daily d WHERE d.day BETWEEN %s AND %s GROUP BY d.ad_id""", (lo, hi))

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
        return self._rows("SELECT day, path, visits, atc_visits FROM public.page_visits_daily WHERE day BETWEEN %s AND %s", (lo, hi))

    def spans(self) -> dict:
        """First and last day each source holds, for the whole view: {visits|orders|spend: (first, last)}. orders_through = the last day whose orders are all in."""
        out = {}
        for key, sql in (("visits", "SELECT min(day) AS a, max(day) AS b FROM public.page_visits_daily"),
                         ("orders", "SELECT min(order_date) AS a, max(order_date) AS b FROM public.landing_new_orders"),
                         ("spend", "SELECT min(day) AS a, max(day) AS b FROM analytics.meta_ad_daily")):
            r = self.conn.execute(sql).fetchone()
            out[key] = (r["a"], r["b"])
        return out

    def unmatched_nc_revenue(self, lo, hi) -> float | None:
        r = self.conn.execute("SELECT sum(new_customer_revenue) AS v FROM analytics.attribution_unmapped_daily WHERE day BETWEEN %s AND %s", (lo, hi)).fetchone()
        return _f(r["v"])

    def product_names(self) -> dict[str, str]:
        return {r["slug"]: r["name"] for r in self._rows("SELECT slug, name FROM public.products ORDER BY sort_order, slug")}


def product_choices(names: dict) -> list[dict]:
    return [{"slug": s, "name": n} for s, n in names.items() if s in {p for p, _r in PRODUCT_PATTERNS}]


def _blank() -> dict:
    return {"sessions": None, "orders": 0, "revenue": 0.0, "redirect_orders": 0, "ads": 0, "spend": None, "up_spend": None, "nc_revenue": None, "new_customers": None}


def _metrics(acc: dict, sessions_total, spend_total, orders_loaded: bool) -> dict:
    orders = acc["orders"] if orders_loaded else None
    return {"sessions": acc["sessions"], "session_share": _div(acc["sessions"], sessions_total, 4), "orders": orders,
            "aov": _div(acc["revenue"], orders, 2), "ads": acc["ads"] or None, "spend": None if acc["spend"] is None else round(acc["spend"], 2),
            "spend_share": _div(acc["spend"], spend_total, 4), "nc_revenue": None if acc["nc_revenue"] is None else round(acc["nc_revenue"], 2),
            "nc_roas": _div(acc["nc_revenue"], acc["up_spend"], 2),
            "new_customers": None if acc["new_customers"] is None else round(acc["new_customers"], 1), "cpa": _div(acc["up_spend"], acc["new_customers"], 2)}


def build(src, w: q.WindowSpec, meta: q.DataMeta, product: str | None = None) -> dict:
    lo, hi = w.span(meta)
    names = src.product_names()
    rules = PageRules(src.ad_links(), names)

    pages: dict[str, dict] = {}
    other: dict[str, dict] = {}
    cov = {"spend_total": 0.0, "spend_on_page": 0.0, "orders_total": 0, "orders_on_page": 0, "online_total": 0, "online_on_page": 0, "champ_total": 0, "champ_on_page": 0}

    # ---- Meta spend and Upstack new-customer figures, by the ad's link
    for r in src.ad_spend(lo, hi):
        spend, up_spend, nc, nn = _f(r["spend"]), _f(r["up_spend"]), _f(r["nc_revenue"]), _f(r.get("new_customers"))
        if not (spend or nc):
            continue
        links = rules.ad_pages.get(r["ad_id"]) or set()
        if len(links) == 1:
            key = next(iter(links))
            prod = rules.product(key)
            acc = pages.setdefault(key, _blank())
        else:
            key, prod = (MANY_DESTINATIONS if links else NO_DESTINATION), r.get("product")
            acc = None
        if product and prod != product:
            continue
        if acc is None:
            acc = other.setdefault(key, _blank())
        acc["ads"] += 1 if spend else 0
        for k, v in (("spend", spend), ("up_spend", up_spend), ("nc_revenue", nc), ("new_customers", nn)):
            acc[k] = _add(acc[k], v)
        cov["spend_total"] += spend or 0.0
        cov["spend_on_page"] += (spend or 0.0) if len(links) == 1 else 0.0

    # ---- new customers' orders, from order records
    first, last = src.spans()["orders"]
    orders_loaded = first is not None and first <= hi and last >= lo
    orders = src.orders(max(lo, first), min(hi, last)) if orders_loaded else []
    tags = AdTags(src, rules, orders)
    for o in orders:
        is_champ = o["checkout"] == "CheckoutChamp"
        if is_champ:
            key = tags.page(o)
            bucket = key if key else NO_PAGE
        else:
            key = o.get("landing_path")
            bucket = key if rules.is_landing(key) else (OTHER_PAGE if key else NO_PAGE)
        on_page = bucket not in (OTHER_PAGE, NO_PAGE)
        prod = rules.product(bucket) if on_page else ORDER_PRODUCT_SLUG.get(o.get("product"))
        if product and prod != product:
            continue
        acc = (pages if on_page else other).setdefault(bucket, _blank())
        acc["orders"] += 1
        acc["revenue"] += float(o["total_price"])
        acc["redirect_orders"] += 1 if o.get("redirect_tag") else 0
        kind = "champ" if is_champ else "online"
        cov["orders_total"] += 1
        cov[kind + "_total"] += 1
        if on_page:
            cov["orders_on_page"] += 1
            cov[kind + "_on_page"] += 1

    # ---- visits
    visits: dict[str, int] = {}
    days = set()
    for r in src.visits(lo, hi):
        visits[r["path"]] = visits.get(r["path"], 0) + int(r["visits"])
        days.add(r["day"])
    for key in visits:
        if rules.is_landing(key) and (not product or rules.product(key) == product):
            pages.setdefault(key, _blank())
    for key, acc in pages.items():
        acc["sessions"] = visits.get(key)
    if product:
        pages = {k: v for k, v in pages.items() if rules.product(k) == product}
    pages = {k: v for k, v in pages.items() if v["spend"] or v["nc_revenue"] or v["orders"] or v["sessions"]}

    sessions_total = sum(v["sessions"] for v in pages.values() if v["sessions"] is not None) or None
    spend_total = cov["spend_total"] or None

    def note(key: str, acc: dict) -> str | None:
        parts = []
        if key in REDIRECT_LINKS and hi >= REDIRECT_SINCE:
            parts.append("Sends some of its visitors on to lonvera.com pages since Dec 1, 2026; its ad spend stays on this row")
        if acc["redirect_orders"]:
            parts.append(f"{acc['redirect_orders']} of {acc['orders']} orders arrived through a shop.lonvera.com redirect")
        return ". ".join(parts) or None

    rows = []
    for key, acc in pages.items():
        slug = rules.product(key)
        rows.append({"key": key, "page": label(key), "product": names.get(slug), "product_slug": slug, "unmatched": False, "note": note(key, acc),
                     **_metrics(acc, sessions_total, spend_total, orders_loaded)})
    rows.sort(key=lambda r: (-(r["spend"] or 0.0), -(r["sessions"] or 0), -(r["orders"] or 0), r["page"]))
    for key in (NO_DESTINATION, MANY_DESTINATIONS, OTHER_PAGE, NO_PAGE):
        if key in other:
            acc = other[key]
            m = _metrics(acc, sessions_total, spend_total, orders_loaded)
            if key in (NO_DESTINATION, MANY_DESTINATIONS):             # a spend-only row says nothing about orders
                m.update(orders=None, aov=None)
            rows.append({"key": key, "page": key, "product": None, "product_slug": None, "unmatched": True, "note": None, **m})

    total_acc = _blank()
    total_acc["sessions"] = sessions_total
    for acc in list(pages.values()) + list(other.values()):
        for k in ("orders", "revenue", "ads"):
            total_acc[k] += acc[k]
        for k in ("spend", "up_spend", "nc_revenue", "new_customers"):
            total_acc[k] = _add(total_acc[k], acc[k])
    total = {"key": "total", "page": "Total", "product": None, **_metrics(total_acc, sessions_total, spend_total, orders_loaded)} if rows else None

    info = w.info(meta)
    return {"view": "landing-pages", "window": info, "window_info": info, "compare_info": None, "range": {"from": _iso(lo), "to": _iso(hi), "days": (hi - lo).days + 1},
            "product": product, "products": product_choices(names), "rows": rows, "total": total, "new_customers_only": NEW_ONLY, "caption": CAPTION,
            "coverage": {**{k: (round(v, 2) if isinstance(v, float) else v) for k, v in cov.items()},
                         "spend_share": _div(cov["spend_on_page"], cov["spend_total"], 4),
                         "orders_share": _div(cov["orders_on_page"], cov["orders_total"], 4) if orders_loaded else None,
                         "unmatched_nc_revenue": None if product else src.unmatched_nc_revenue(lo, hi),
                         "session_days": len(days), "orders_loaded": orders_loaded,
                         "orders_from": _iso(max(lo, first)) if orders_loaded else None, "orders_to": _iso(min(hi, last)) if orders_loaded else None,
                         "ads_mapped": len(rules.ad_pages)}}
