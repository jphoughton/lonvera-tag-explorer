"""Landing pages, conversion section: new customers' orders against visits by site, checkout, product, page, product x checkout and product x page, by day, week or month, with the
previous period and a trend. NEW CUSTOMERS ONLY. A rate is shown only when its orders and its visits can both be placed on the row; otherwise it is blank and the row says why.

How a visit and an order are placed (the page's caption says the same in plain words):
  visit     an Upstack session that viewed a landing page. Site = by the shape of the address (lonvera.com pages, products and collections; everything else shop.lonvera.com). Product = the
            product the address names or its ads advertise. A visit has no checkout.
  order     a new customer's first order. Checkout = who wrote the order (exact). Product = its main item (exact). Page and site: online store orders by the first page of the visit;
            Checkout Champ orders record no page, so they have neither.
  spend     Meta spend by the page the ad links to (site, page) or the ad's product; never by checkout.
`build()` is pure (same source as app/landing_view.py).
"""
from __future__ import annotations

import datetime as dt

from . import landing_view as lv

DIMENSIONS = {"site": "Site", "checkout": "Checkout", "product": "Product", "page": "Landing page", "product_checkout": "Product and checkout", "product_page": "Product and landing page"}
GRAINS = ("day", "week", "month")
HISTORY_DAYS = 120
FIELDS = ("visits", "atc", "orders", "revenue", "spend", "up_spend", "nc_rev", "nc_new", "champ_seen")

ALL, TOTAL = "all", "total"
U_CHAMP, U_OTHER, U_SPEND, U_NOPRODUCT, U_CROSS = "u:champ", "u:otherpage", "u:spend", "u:product", "u:cross"
UNASSIGNED_LABELS = {U_CHAMP: "Checkout Champ orders (no page recorded)", U_OTHER: "Online store orders that did not start on a landing page",
                     U_SPEND: "Meta spend that cannot be tied to a row", U_NOPRODUCT: "No product recorded", U_CROSS: "Orders of another product than the page’s"}
ALL_LABEL, TOTAL_LABEL = "All landing pages combined", "Everything, including what is not placed"

WHY_CHECKOUT = "A visit has no checkout (pages on lonvera.com can check out on Checkout Champ), and ads do not choose one. For a like-for-like comparison use the test readout."
WHY_CHAMP_PAGE = "Checkout Champ orders record no page, so orders and conversion rate are blank."
WHY_MIXED = "This page also takes Checkout Champ orders, which record no page, so its rate is blank for periods where that happened."
WHY_SITE_SHOP = "Pages on shop.lonvera.com check out on Checkout Champ, whose orders record no page or site, so orders and conversion rate are blank."
NOTE_SITE_MAIN = "Online store orders only: Checkout Champ orders record no page or site."

CAPTION = ("New customers only. A visit is an Upstack session that viewed a landing page (a session that viewed two pages counts on both); add-to-cart rate is the share of those sessions that added "
           "to cart on the page. An order is a new customer’s first Shopify order: its checkout and product are read from the order itself; an online store order belongs to the page and site where "
           "the visit started; a Checkout Champ order records neither. Declined Checkout Champ cards never become orders. Conversion rate = orders divided by visits. AOV (average order value) = revenue of those "
           "orders (tax and shipping in, before refunds) divided by the orders. ROAS (return on ad spend) = Upstack new-customer revenue divided by Meta spend; CPA (cost per new customer) = Meta spend "
           "divided by Upstack new customers, both from the ads tied to the row. Blank means it cannot be measured or the source does not reach back that far.")
COMPUTABLE = [
    "Computable: conversion rate by product, by lonvera.com page, by product and lonvera.com page, for lonvera.com as a site (online store orders only) and for all landing pages combined.",
    "Computable: orders, revenue and AOV by checkout and by product and checkout.",
    "Blank: conversion rate by checkout and by product and checkout (a visit has no checkout).",
    "Blank: orders and conversion rate for pages on shop.lonvera.com (Checkout Champ orders record no page), and for a lonvera.com page in periods where it also took Checkout Champ orders.",
    "Blank: spend, ROAS and CPA by checkout (ads do not choose the checkout).",
]


def bucket_of(day: dt.date, grain: str) -> tuple[dt.date, dt.date]:
    if grain == "day":
        return day, day
    if grain == "week":
        a = day - dt.timedelta(days=day.weekday())
        return a, a + dt.timedelta(days=6)
    a = day.replace(day=1)
    return a, (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


def complete_buckets(first: dt.date, last: dt.date, grain: str) -> list[tuple[dt.date, dt.date]]:
    """Whole buckets whose last day is <= last and whose last day is >= first."""
    out, d = [], first
    while d <= last:
        a, b = bucket_of(d, grain)
        if b <= last:
            out.append((a, b))
        d = b + dt.timedelta(days=1)
    return out


class Facts:
    def __init__(self):
        self.cells: dict[str, dict[dt.date, dict]] = {}
        self.labels: dict[str, str] = {}

    def add(self, key: str, day: dt.date, **values):
        cell = self.cells.setdefault(key, {}).setdefault(day, dict.fromkeys(FIELDS, 0.0))
        for k, v in values.items():
            if v:
                cell[k] += float(v)

    def total(self, key: str, a: dt.date, b: dt.date) -> dict:
        out = dict.fromkeys(FIELDS, 0.0)
        for day, cell in self.cells.get(key, {}).items():
            if a <= day <= b:
                for k in FIELDS:
                    out[k] += cell[k]
        return out


def _row_props(dim: str, key: str, rules) -> dict:
    """What a row can honestly show: visits, orders, rate, spend; and why not."""
    p = {"visits": True, "orders": True, "rate": True, "spend": True, "why": None}
    if key == U_CHAMP or key == U_OTHER or key == U_CROSS:
        p.update(visits=False, rate=False, spend=False)
    elif key == U_SPEND:
        p.update(visits=False, orders=False, rate=False)
    elif key == U_NOPRODUCT:
        p.update(rate=False)
    elif key == TOTAL:
        p.update(rate=False)
    elif key == ALL:
        p["spend"] = dim not in ("checkout", "product_checkout")           # ads do not choose a checkout: all of it is on the unassigned row
    elif dim in ("checkout", "product_checkout"):
        p.update(visits=False, rate=False, spend=False, why=WHY_CHECKOUT)
    elif dim == "site":
        if key == lv.SITES[1]:
            p.update(orders=False, rate=False, why=WHY_SITE_SHOP)
        else:
            p.update(why=NOTE_SITE_MAIN)
    elif dim in ("page", "product_page"):
        page = key.split("|")[-1]
        if lv.site_of(page) != lv.SITES[0]:
            p.update(orders=False, rate=False, why=WHY_CHAMP_PAGE)
    return p


def _metrics(c: dict, props: dict, spans: dict, a: dt.date) -> dict:
    """One cell sum -> the shown metrics. A source that does not reach back to the bucket's first day reads blank."""
    covered = {k: spans[k][0] is not None and spans[k][0] <= a for k in ("visits", "orders", "spend")}
    visits = c["visits"] if props["visits"] and covered["visits"] else None
    atc = c["atc"] if visits is not None else None
    orders = c["orders"] if props["orders"] and covered["orders"] else None
    revenue = c["revenue"] if orders is not None else None
    has_spend = props["spend"] and covered["spend"]
    spend = c["spend"] if has_spend else None
    mixed = bool(c["champ_seen"])
    rate_ok = props["rate"] and not mixed
    return {"visits": None if visits is None else int(visits), "atc_rate": lv._div(atc, visits, 4), "orders": None if orders is None else int(orders),
            "cvr": lv._div(orders, visits, 4) if rate_ok else None, "revenue": None if revenue is None else round(revenue, 2), "aov": lv._div(revenue, orders, 2),
            "spend": None if spend is None else round(spend, 2), "roas": lv._div(c["nc_rev"], c["up_spend"], 2) if has_spend else None,
            "cpa": lv._div(c["up_spend"], c["nc_new"], 2) if has_spend else None}


def gather(src, dim: str, lo: dt.date, hi: dt.date, product: str | None) -> tuple[Facts, lv.PageRules]:
    names = src.product_names()
    rules = lv.PageRules(src.ad_links(), names)
    f = Facts()
    pname = lambda s: names.get(s) or s
    page_label = lambda k: lv.label(k)

    def key_label(key, text):
        f.labels.setdefault(key, text)
        return key

    def want(prod):
        return not product or prod == product

    def put(key, day, in_all=False, in_total=True, **values):
        if key is not None:
            f.add(key, day, **values)
        if in_all:
            f.add(ALL, day, **values)
        if in_total:
            f.add(TOTAL, day, **values)

    # ---- visits
    for r in src.visits(lo, hi):
        page = r["path"]
        if not rules.is_landing(page):
            continue
        prod = rules.product(page)
        if not want(prod):
            continue
        if dim == "site":
            key = key_label(lv.site_of(page), lv.site_of(page))
        elif dim == "product":
            key = key_label(prod, pname(prod)) if prod else U_NOPRODUCT
        elif dim == "page":
            key = key_label(page, page_label(page))
        elif dim == "product_page":
            key = key_label(f"{prod}|{page}", f"{pname(prod)} · {page_label(page)}") if prod else U_NOPRODUCT
        else:
            key = None                                  # a visit has no checkout
        put(key, r["day"], in_all=True, visits=r["visits"], atc=r["atc_visits"])

    # ---- new customers' orders
    orders = src.orders(lo, hi)
    tags = lv.AdTags(src, rules, orders)
    for o in orders:
        day, champ = o["order_date"], o["checkout"] == "CheckoutChamp"
        prod = lv.ORDER_PRODUCT_SLUG.get(o.get("product"))
        page = None if champ else (o.get("landing_path") if rules.is_landing(o.get("landing_path")) else None)
        scope = prod if (champ or page is None or dim != "page") else rules.product(page)
        if not want(scope):
            continue
        checkout = o["checkout"]
        tied = champ or page is not None                        # an order the landing page visits can have produced
        values = {"orders": 1, "revenue": o["total_price"]}
        if dim == "checkout":
            key = key_label(checkout, lv.CHECKOUTS[checkout])
        elif dim == "product_checkout":
            key = key_label(f"{prod}|{checkout}", f"{pname(prod)} · {lv.CHECKOUTS[checkout]}") if prod else U_NOPRODUCT
        elif dim == "product":
            key = (key_label(prod, pname(prod)) if prod else U_NOPRODUCT) if tied else U_OTHER
        elif dim == "site":
            key = key_label(lv.site_of(page), lv.site_of(page)) if page else (U_CHAMP if champ else U_OTHER)
        elif dim == "page":
            key = key_label(page, page_label(page)) if page else (U_CHAMP if champ else U_OTHER)
        else:                                                   # product_page
            if page is None:
                key = U_CHAMP if champ else U_OTHER
            elif prod is None or rules.product(page) != prod:
                key = U_CROSS
            else:
                key = key_label(f"{prod}|{page}", f"{pname(prod)} · {page_label(page)}")
        put(key, day, in_all=tied, **values)
        if champ:                                               # a lonvera.com page whose ads sold through Checkout Champ: its own orders miss those
            seen = tags.page(o)
            if seen and lv.site_of(seen) == lv.SITES[0]:
                if dim == "page" and want(rules.product(seen)):
                    f.add(key_label(seen, page_label(seen)), day, champ_seen=1)
                elif dim == "product_page" and rules.product(seen) and want(rules.product(seen)):
                    s = rules.product(seen)
                    f.add(key_label(f"{s}|{seen}", f"{pname(s)} · {page_label(seen)}"), day, champ_seen=1)

    # ---- Meta spend and Upstack new-customer figures
    for r in src.ad_daily(lo, hi):
        if not (r["spend"] or r["nc_revenue"]):
            continue
        page = rules.destination(r["ad_id"])
        ad_product = r.get("product") if r.get("product") in names else None
        prod = ad_product if dim == "product" else (rules.product(page) if page else ad_product)
        if not want(prod):
            continue
        values = {"spend": r["spend"], "up_spend": r["up_spend"], "nc_rev": r["nc_revenue"], "nc_new": r["new_customers"]}
        if dim == "product":
            key = key_label(prod, pname(prod)) if prod else U_SPEND
        elif dim == "site":
            key = key_label(lv.site_of(page), lv.site_of(page)) if page and lv.site_of(page) else U_SPEND
        elif dim == "page":
            key = key_label(page, page_label(page)) if page else U_SPEND
        elif dim == "product_page":
            key = key_label(f"{prod}|{page}", f"{pname(prod)} · {page_label(page)}") if page and prod else U_SPEND
        else:
            key = U_SPEND
        put(key, r["day"], in_all=key != U_SPEND, **values)           # spend tied to no row stays out of the combined row: it has its own row
    return f, rules


def build(src, by: str = "product", grain: str = "week", row: str | None = None, product: str | None = None) -> dict:
    by = by if by in DIMENSIONS else "product"
    grain = grain if grain in GRAINS else "week"
    spans = src.spans()
    names = src.product_names()
    last_visit, last_order, last_spend = spans["visits"][1], spans["orders"][1], spans["spend"][1]
    ends = [d for d in (last_visit, None if last_order is None else last_order - dt.timedelta(days=1), last_spend) if d is not None]
    base = {"view": "landing-conversion", "by": by, "grain": grain, "product": product, "dimensions": DIMENSIONS, "products": lv.product_choices(names),
            "caption": CAPTION, "computable": COMPUTABLE,
            "sources": [{"key": k, "label": lbl, "first": lv._iso(spans[k][0]), "last": lv._iso(spans[k][1])} for k, lbl in
                        (("visits", "Visits and add-to-carts (Upstack)"), ("orders", "New customers’ orders (Shopify)"), ("spend", "Meta spend and Upstack new customers"))]}
    if not ends:
        return {**base, "periods": None, "rows": [], "trend": None}
    through = min(ends)
    firsts = [spans[k][0] for k in ("visits", "orders", "spend") if spans[k][0] is not None]
    since = max(through - dt.timedelta(days=HISTORY_DAYS - 1), min(firsts))
    buckets = complete_buckets(since, through, grain)
    if not buckets:
        return {**base, "periods": None, "rows": [], "trend": None}
    cur = buckets[-1]
    prev = bucket_of(cur[0] - dt.timedelta(days=1), grain)
    facts, rules = gather(src, by, min(buckets[0][0], prev[0]), cur[1], product)

    def row_out(key, kind, text):
        props = _row_props(by, key, rules)
        c, p = facts.total(key, *cur), facts.total(key, *prev)
        why = props["why"]
        if by in ("page", "product_page") and props["rate"] and (c["champ_seen"] or p["champ_seen"]):
            why = WHY_MIXED
        return {"key": key, "label": text, "kind": kind, "why": why, "current": _metrics(c, props, spans, cur[0]), "previous": _metrics(p, props, spans, prev[0])}

    shown = [row_out(k, "row", facts.labels[k]) for k in facts.labels
             if any(v for t in (facts.total(k, *cur), facts.total(k, *prev)) for f_, v in t.items() if f_ != "champ_seen")]
    shown.sort(key=lambda r: (-(r["current"]["spend"] or 0), -(r["current"]["visits"] or 0), -(r["current"]["orders"] or 0), r["label"]))
    rows = shown + [row_out(ALL, "combined", ALL_LABEL)]
    for k in (U_CHAMP, U_OTHER, U_CROSS, U_NOPRODUCT, U_SPEND):
        if any(v for t in (facts.total(k, *cur), facts.total(k, *prev)) for v in t.values()):
            rows.append(row_out(k, "unassigned", UNASSIGNED_LABELS[k]))
    rows.append(row_out(TOTAL, "total", TOTAL_LABEL))

    choices = [{"key": ALL, "label": ALL_LABEL}] + [{"key": k, "label": v} for k, v in sorted(facts.labels.items(), key=lambda kv: kv[1])]
    chosen = row if row in facts.labels else ALL
    props = _row_props(by, chosen, rules)
    points = [{"from": lv._iso(a), "to": lv._iso(b), **_metrics(facts.total(chosen, a, b), props, spans, a)} for a, b in buckets]
    return {**base, "periods": {"current": {"from": lv._iso(cur[0]), "to": lv._iso(cur[1])}, "previous": {"from": lv._iso(prev[0]), "to": lv._iso(prev[1])}},
            "rows": rows, "trend": {"key": chosen, "label": next(c["label"] for c in choices if c["key"] == chosen), "why": props["why"], "points": points, "choices": choices}}
