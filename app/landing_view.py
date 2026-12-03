"""Shared rules about landing pages: which addresses are landing pages, which product each belongs to, which checkout a page was seen to use, and the reads the checkout test
(app/landing_test.py) and the nightly pulls make. The /landing-pages tables themselves are built in app/lp_funnel_view.py.

NEW CUSTOMERS ONLY: every order here is a customer's first order."""
from __future__ import annotations

import datetime as dt
import re

from etl import page_paths

REDIRECT_LINKS = ("/bl/sp", "/vb/sp", "/bf/sp")        # shop.lonvera.com ad addresses served by the redirect service
ALIAS_PRODUCTS = {"bl": "/bl/sp", "beef-liver": "/bl/sp", "vb": "/vb/sp", "vita-bull": "/vb/sp", "vital-bull": "/vb/sp", "bf": "/bf/sp", "bone-flex": "/bf/sp", "boneflex": "/bf/sp"}
REDIRECT_SINCE = dt.date(2026, 12, 1)
LANDING_PATH = re.compile(r"^/pages/(try-|lovin-|lp-|[^/]*(-lp(-|$)|landing|listicle|-pdp))")
PRODUCT_PATTERNS = (("vita-belle", r"vital?-?belle"), ("vita-bull", r"vital?-?l?-?bull|(^|[/-])vb([/-]|$)"), ("beef-liver", r"liver|(^|[/-])bl([/-]|$)"),
                    ("boneflex", r"bone-?flex|(^|[/-])bf([/-]|$)"))
ORDER_PRODUCT_SLUG = {"VitaBull": "vita-bull", "BeefLiver": "beef-liver", "Boneflex": "boneflex", "VitaBelle": "vita-belle"}
CHECKOUTS = {"CheckoutChamp": "Checkout Champ", "Shopify": "Shopify"}
SITES = ("lonvera.com", "shop.lonvera.com")

CHECKOUT_PATH = re.compile(r"^/(bl|vb|bf)/checkout(-[ab])?$")      # -a / -b: the checkout split test addresses (Aug 27 on); leaving them out hid their add to carts
CHECKOUT_PRODUCT = {"bl": "beef-liver", "vb": "vita-bull", "bf": "boneflex"}

# Which checkout a page sent people to is OBSERVED, per day: page_checkout_daily holds how many people went from the page to a Checkout Champ checkout address and to a Shopify checkout
# (etl/landing_funnel.py). No list of buy buttons is kept, so a page that moves is picked up by itself.
SIDE_SHARE = 0.7                # of a page's checkout starters on a day, this share on one checkout names the day; less on both is "mixed" (the day a page changed)
MIN_STARTERS = 5                # fewer starters than this say nothing: the nearest named day of the page within FILL_DAYS stands in
FILL_DAYS = 7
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


def checkout_slug(path: str) -> str | None:
    m = CHECKOUT_PATH.match(path or "")
    return CHECKOUT_PRODUCT[m.group(1)] if m else None


def _div(a, b, nd):
    if a is None or b is None or float(b) == 0:
        return None
    return round(float(a) / float(b), nd)


def _iso(d):
    return d.isoformat() if d else None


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

    def ad_links(self) -> list[dict]:
        """Every (ad, page address) ever found, with the ad's product."""
        return self._rows("""SELECT a.ad_id, l.url, m.product_slug AS product FROM public.landing_page_ads a JOIN public.landing_pages l ON l.id = a.landing_page_id
                             LEFT JOIN analytics.meta_ads m ON m.ad_id = a.ad_id""")

    def orders(self, lo, hi) -> list[dict]:
        """New customers' first orders."""
        return self._rows("""SELECT order_date, processed_at, checkout, product, total_price, landing_path, redirect_tag, utm_content, utm_term
                             FROM public.landing_new_orders WHERE order_date BETWEEN %s AND %s""", (lo, hi))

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
