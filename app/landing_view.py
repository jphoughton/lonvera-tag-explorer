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
NO_VISIT = "Spend with no tracked visit"
GOOGLE = "Google spend"
NO_PAGE = "Orders with no page"
NO_PRODUCT = "Orders with no product"
CHECKOUT_PATHS = {"/bl/checkout": "beef-liver", "/vb/checkout": "vita-bull", "/bf/checkout": "boneflex"}
CAPTION = ("New customers only; orders are counted from actual orders, never traced to ads. CPA = spend / new customers; ROAS = new-customer revenue / spend; cost per visitor = spend / visits. "
           "Spend is placed on a page by where each ad’s visits landed (allocated). Page orders are online store orders by the page the visit began on. "
           "A checkout’s spend and visits are those of its pages, so a page whose buy button leads to the other checkout skews both.")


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


def build(src, w: q.WindowSpec, meta: q.DataMeta) -> dict:
    lo, hi = w.span(meta)
    spans = src.spans()
    for key in ("spend", "actuals", "orders"):                      # one window for every money and order figure: days all three hold
        if spans[key][1] is not None:
            hi = min(hi, spans[key][1])
    names = src.product_names()
    rules = PageRules(src.ad_links(), names)
    landing = lambda path: rules.is_landing(path) and path not in CHECKOUT_PATHS
    first_v, last_v = spans["visits"]
    has_visits = first_v is not None and first_v <= lo and last_v >= hi          # a visit figure over part of the window is not shown

    ad_pages: dict[str, dict] = {}
    for r in src.ad_visits(lo, hi):
        if landing(r["path"]):
            ad_pages.setdefault(r["ad_id"], {})[r["path"]] = float(r["visits"])

    pages: dict[str, dict] = {}
    page = lambda key: pages.setdefault(key, {"spend": 0.0, "orders": 0, "revenue": 0.0, "visitors": 0, "atc": 0, "started": 0})
    meta_spend, ad_spend_by, no_visit = 0.0, {}, {}
    for r in src.ad_spend(lo, hi):
        spend, slug = _f(r["spend"]) or 0.0, r.get("product") if r.get("product") in names else None
        meta_spend += spend
        # an ad's spend stays within its product: only its visits to that product's pages (or pages naming no product) share it
        got = {p: v for p, v in (ad_pages.get(r["ad_id"]) or {}).items() if slug is None or rules.product(p) in (slug, None)}
        total = sum(got.values())
        if not total:
            no_visit[slug] = no_visit.get(slug, 0.0) + spend
        for path, v in got.items():
            page(path)["spend"] += spend * v / total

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

    steps: dict[str, dict] = {}                                     # Checkout Champ's own checkout addresses, by product
    by_day: dict = {}
    for r in src.visits(lo, hi):
        path, v, atc, ic = r["path"], int(r["visits"]), int(r["atc_visits"] or 0), int(r.get("ic_visits") or 0)
        day = by_day.setdefault(r["day"], {"visitors": 0, "atc": 0})
        if path in CHECKOUT_PATHS:
            day["atc"] += atc
            if has_visits:
                acc = steps.setdefault(CHECKOUT_PATHS[path], {"atc": 0, "started": 0})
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

    tree: dict = {}
    for key, acc in pages.items():
        if not (acc["spend"] >= 0.5 or acc["orders"] or acc["visitors"]):
            continue
        checkout = "Shopify" if acc["orders"] or site_of(key) == SITES[0] else "Checkout Champ"
        tree.setdefault(rules.product(key) or acc.get("slug"), {}).setdefault(checkout, []).append((key, acc))
    for slug, checkout in bought:
        tree.setdefault(slug, {}).setdefault(checkout, [])
    for slug in no_visit:
        tree.setdefault(slug, {})

    add = lambda accs, f: sum(a[f] for a in accs)
    products = []
    for slug, groups in tree.items():
        checkouts, placed_pages = [], []
        for checkout, entries in groups.items():
            accs = [a for _k, a in entries]
            placed_pages += accs
            champ = checkout == "Checkout Champ"
            orders, revenue = bought.get((slug, checkout), [0, 0.0])
            own = steps.get(slug) if champ else None
            rows = sorted((_row(label(k), "page", a["spend"], a["visitors"], a["atc"], a["started"], a["orders"], a["revenue"], key=k) for k, a in entries),
                          key=lambda r: (-(r["spend"] or 0), -(r["visitors"] or 0), r["label"]))
            if champ:
                for r in rows:
                    r["why"].update({k: NO_PAGE_REASON for k in ("orders", "cvr", "aov", "cpa", "roas")})
            small = {k for k, a in entries if a["spend"] < 0.5 and not a["orders"] and a["visitors"] < SMALL_PAGE_VISITS}
            if len(small) > 1:                                      # stray addresses with a handful of visits become one row
                rows = [r for r in rows if r["key"] not in small]
                few = [a for k, a in entries if k in small]
                rows.append(_row(f"{len(small)} other pages", "page", 0, add(few, "visitors"), add(few, "atc"), add(few, "started"), 0, 0, key="small"))
            rest_n, rest_v = orders - add(accs, "orders"), revenue - add(accs, "revenue")
            if rest_n:
                rest = _row(NO_PAGE, "page", 0, 0, 0, 0, rest_n, rest_v, key="no_page")
                rows.append(rest)
            checkouts.append({**_row(checkout, "checkout", add(accs, "spend"), add(accs, "visitors"), add(accs, "atc") + (own["atc"] if own else 0),
                                     own["started"] if own else add(accs, "started"), orders, revenue), "rows": rows})
        checkouts.sort(key=lambda r: -(r["spend"] or 0))
        if no_visit.get(slug):
            checkouts.append({**_row(NO_VISIT, "checkout", no_visit[slug], 0, 0, 0, 0, 0), "rows": []})
        orders = sum(bought.get((slug, c), [0, 0])[0] for c in CHECKOUTS.values())
        revenue = sum(bought.get((slug, c), [0, 0.0])[1] for c in CHECKOUTS.values())
        own = steps.get(slug) or {"atc": 0, "started": 0}
        products.append({**_row(names.get(slug) or "Other", "product", add(placed_pages, "spend") + no_visit.get(slug, 0.0), add(placed_pages, "visitors"),
                                add(placed_pages, "atc") + own["atc"], own["started"] + add(placed_pages, "started"), orders, revenue, slug=slug or "other"), "rows": checkouts})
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

    daily = []
    for r in daily_rows:
        seen = by_day.get(r["day"]) or {}
        sp = None if r["meta_spend"] is None and r["google_spend"] is None else (_f(r["meta_spend"]) or 0) + (_f(r["google_spend"]) or 0)
        v, atc, orders, rev = seen.get("visitors") or None, seen.get("atc") or None, _f(r["new_customers"]), _f(r["revenue"])
        daily.append({"day": _iso(r["day"]), "visitors": v, "atc": atc, "orders": orders, "atc_rate": _div(atc, v, 4), "cvr": _div(orders, v, 4), "revenue": rev, "spend": sp,
                      "cost_per_visitor": _div(sp, v, 2), "cpa": _div(sp, orders, 2)})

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

    on_pages = add(pages.values(), "orders")
    notes = [] if n is None else [f"{n - on_pages:,} of {n:,} new orders have no page evidence (Checkout Champ orders carry no page); they are in “{NO_PAGE}” rows."]
    warnings = []
    if not has_visits:
        warnings.append("Visits are not loaded for every day of this range, so visit totals, cost per visitor and conversion are blank in the headline and table." if first_v else "Visits are not loaded yet.")
    first_av, last_av = spans["ad_visits"]
    if first_av is None:
        warnings.append("Where ads’ visits land is not loaded yet, so no spend is placed on pages.")
    elif first_av > lo or last_av < hi:
        warnings.append(f"Ad visits are loaded {first_av:%b} {first_av.day} to {last_av:%b} {last_av.day} only; spend on other days is placed by those shares.")
    return {"view": "landing-pages", "window": w.info(meta), "range": {"from": _iso(lo), "to": _iso(hi), "days": (hi - lo).days + 1}, "headline": headline, "products": products,
            "unassigned": unassigned, "total": total, "daily": daily, "orders_without_page": None if n is None else n - on_pages, "notes": notes, "caption": CAPTION,
            "warning": " ".join(warnings) or None}
