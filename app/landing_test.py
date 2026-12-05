"""Landing pages, routing map and checkout test: where each ad link sends visitors (read from the redirect service) and, per product, how Checkout Champ and the Shopify pages are doing:
measured conversion, projected cost per new customer and return on ad spend, and whether the difference is more than chance. NEW CUSTOMERS ONLY.

Inputs
  routes     GET {REDIRECT_BASE_URL}/__routes     {entries: [{product, kind, entry, via, notes, destinations: [{checkout, url, share, tag}]}]}   shares are percent of new visitors
  visitors   GET {REDIRECT_BASE_URL}/__visitors   {timezone: 'America/Los_Angeles', rows: [{date, path, variant, source, n}]} (503 when its database cannot be read)
               source 'ccnew' = new visitors assigned by the Checkout Champ vs Shopify split (variant k = Checkout Champ, s = Shopify); source 'new' = new visitors of a Shopify page split
               (variant a/b/c). That is the whole visitor interface: both are fetched here and nowhere else, and a feed that does not answer reads 'unavailable', never zero.
  orders     new customers' first orders (landing_new_orders): Checkout Champ side = every Checkout Champ order of the product; Shopify side = online store orders whose landing address carries the
             redirect tag lvr=<variant> of that page.
  spend      Meta spend of the ads whose link is one of the product's entry links.

The measured window is whole Pacific days from the day after the test started, up to the last day for which orders, spend and visitor counts are all complete.
`build_test()` is pure; the fetchers are injected.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from etl import page_paths

from . import landing_view as lv

PT = ZoneInfo("America/Los_Angeles")
TEST_START = dt.datetime(2026, 12, 2, 17, 36, tzinfo=PT)
FIRST_DAY = TEST_START.date() + dt.timedelta(days=1)
BASE_URL = "https://shop.lonvera.com"
TIMEOUT = 8
CACHE_SECONDS = 60
MIN_ORDERS_VERDICT, MIN_DAYS_VERDICT = 50, 7
MIN_ORDERS_PROJECTION = 20
LIFT = 0.15
Z_ALPHA, Z_POWER = 1.959964, 0.841621
PRODUCT_SLUGS = {"Beef Liver": "beef-liver", "Vita Bull": "vita-bull", "Boneflex": "boneflex", "Vital Belle": "vita-belle"}
PAGE_TAGS = ("a", "b", "c")


def app_only(path) -> bool:
    """A "-s" copy page: reached only through the redirect service, so an order that landed there is a test order even without the tag
    (until 2026-12-04 the tag was the last parameter and fell past Shopify's 255-character landing address)."""
    return bool(path) and path.endswith("-s")

ROUTE_FACTS = [
    "The old page lonvera.com/pages/try-beef-liver is hidden: a redirect set in Shopify sends it to shop.lonvera.com/try-bl, which splits visitors again.",
    "Each visitor stays in their group for 30 days.",
    "An address like shop.lonvera.com/bl/sp?lvcc=1 is the forced Checkout Champ step: it always shows the Checkout Champ page.",
]
PEEKING = "Checking the result every day raises the chance of calling a difference that is only chance; decide on the day the sample is reached."
TEST_CAPTION = ("New customers only. Visitors: new visitors counted by the redirect service. Spend: Meta spend of the ads that link to the product’s entry links; because visitors are assigned at random, "
                "cost per visitor is the same for every page of a product. Visitors who reach the redirected old page from email or search are counted too and lower the cost per visitor. "
                "Orders: Checkout Champ side = every Checkout Champ first order of the product; Shopify side = online store first orders whose landing address carries the redirect tag, or whose landing page is a copy page (address ending -s) reached only through the redirect. The two sides "
                "are counted differently: an online store order without the tag on any other page is not counted for Shopify. Declined Checkout Champ cards never become orders. Conversion rate = orders divided by "
                "visitors; AOV (average order value) = revenue divided by orders; projected CPA (cost per new customer) = cost per visitor divided by conversion rate; projected ROAS (return on ad spend) = revenue per visitor divided by cost "
                "per visitor. This ROAS uses Shopify order revenue.")

_cache: dict[str, tuple[float, object]] = {}


def base_url() -> str:
    return (os.environ.get("REDIRECT_BASE_URL") or BASE_URL).rstrip("/")


def fetch_json(path: str):
    """GET one public JSON document of the redirect service; raises ValueError with a plain reason. Cached for a minute."""
    url = base_url() + path
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        r = requests.get(url, timeout=TIMEOUT, allow_redirects=False, headers={"Accept": "application/json"})
    except requests.RequestException:
        raise ValueError("the redirect service did not answer") from None
    if r.status_code != 200:
        raise ValueError(f"the redirect service answered {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        raise ValueError("the redirect service did not return the expected data") from None
    _cache[url] = (time.monotonic(), data)
    return data


def _web(url) -> str | None:
    s = str(url or "")
    return s if urlsplit(s).scheme in ("https", "http") and len(s) < 500 else None


def clean_routes(data) -> list[dict]:
    """The routes document, reduced to the fields shown; raises ValueError when it is not the expected shape."""
    try:
        out = []
        for e in data["entries"]:
            dests = [{"checkout": "CheckoutChamp" if d["checkout"] == "CheckoutChamp" else "Shopify", "url": _web(d["url"]), "share": float(d["share"]),
                      "tag": (str(d["tag"])[:1] if d.get("tag") else None)} for d in e["destinations"]]
            if not _web(e["entry"]) or any(d["url"] is None for d in dests):
                raise ValueError
            out.append({"product": str(e["product"])[:60], "kind": str(e.get("kind") or "ad_link")[:30], "entry": _web(e["entry"]), "via": _web(e.get("via")),
                        "notes": [str(n)[:300] for n in e.get("notes") or []], "destinations": dests})
    except (KeyError, TypeError, ValueError):
        raise ValueError("the redirect service did not return the expected data") from None
    if not out:
        raise ValueError("the redirect service lists no links")
    return out


def clean_visitors(data) -> list[dict]:
    try:
        return [{"date": dt.date.fromisoformat(str(r["date"])[:10]), "path": str(r["path"])[:200], "variant": str(r["variant"])[:1], "source": str(r["source"])[:20], "n": int(r["n"])}
                for r in data["rows"]]
    except (KeyError, TypeError, ValueError):
        raise ValueError("the redirect service did not return the expected data") from None


def routing(fetch=None) -> dict:
    fetch = fetch or fetch_json
    try:
        return {"status": "ok", "error": None, "entries": clean_routes(fetch("/__routes")), "facts": ROUTE_FACTS}
    except ValueError as e:
        return {"status": "unavailable", "error": f"The routing map cannot be shown: {e}.", "entries": [], "facts": ROUTE_FACTS}


# ---------------------------------------------------------------------------------------------------------------- statistics

def p_two_sided(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def conversion_test(x1: int, n1: int, x2: int, n2: int) -> dict | None:
    """Two proportions, side 1 minus side 2: difference, 95% confidence interval and the pooled z-test p-value."""
    if not (n1 and n2) or x1 > n1 or x2 > n2:
        return None
    a, b = x1 / n1, x2 / n2
    pooled = (x1 + x2) / (n1 + n2)
    se0 = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    se = math.sqrt(a * (1 - a) / n1 + b * (1 - b) / n2)
    return {"diff": a - b, "low": a - b - Z_ALPHA * se, "high": a - b + Z_ALPHA * se, "p": p_two_sided((a - b) / se0) if se0 else None}


def welch_test(n1: int, sum1: float, sq1: float, n2: int, sum2: float, sq2: float) -> dict | None:
    """Revenue per visitor, every visitor counted (those who did not buy as zero). Welch; the samples are large, so the normal curve stands in for Student's."""
    if n1 < 2 or n2 < 2:
        return None
    m1, m2 = sum1 / n1, sum2 / n2
    v1 = max(sq1 - n1 * m1 * m1, 0.0) / (n1 - 1)
    v2 = max(sq2 - n2 * m2 * m2, 0.0) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    if not se:
        return None
    d = m1 - m2
    return {"diff": d, "low": d - Z_ALPHA * se, "high": d + Z_ALPHA * se, "p": p_two_sided(d / se)}


def needed_per_side(base: float, lift: float = LIFT) -> int | None:
    """Visitors per side for 80% power to detect a relative difference of `lift` from `base` at the 5% level."""
    a, b = base, base * (1 + lift)
    if not (0 < a < 1 and 0 < b < 1):
        return None
    m = (a + b) / 2
    return math.ceil((Z_ALPHA * math.sqrt(2 * m * (1 - m)) + Z_POWER * math.sqrt(a * (1 - a) + b * (1 - b))) ** 2 / (b - a) ** 2)


def sample_ratio(observed_a: int, observed_b: int, expected_share_a: float | None) -> dict | None:
    n = observed_a + observed_b
    if not n or expected_share_a is None or not 0 < expected_share_a < 1:
        return None
    ea, eb = n * expected_share_a, n * (1 - expected_share_a)
    chi = (observed_a - ea) ** 2 / ea + (observed_b - eb) ** 2 / eb
    p = math.erfc(math.sqrt(chi / 2))
    return {"expected_share": expected_share_a, "observed_share": observed_a / n, "p": p, "mismatch": p < 0.001}


def compare(a: dict, b: dict, days: int, name_a: str, name_b: str) -> dict:
    """a, b: {visitors, orders, revenue, revenue_sq}. Verdict is on conversion rate; 'Too early' until both sides have enough orders and days."""
    measured = a["visitors"] is not None and b["visitors"] is not None
    conv = conversion_test(a["orders"], a["visitors"], b["orders"], b["visitors"]) if measured else None
    rev = welch_test(a["visitors"], a["revenue"], a["revenue_sq"], b["visitors"], b["revenue"], b["revenue_sq"]) if measured and conv else None
    base = (b["orders"] / b["visitors"]) if measured and b["visitors"] else None
    need = needed_per_side(base) if base else None
    have = min(a["visitors"], b["visitors"]) if measured else None
    if not measured and days >= MIN_DAYS_VERDICT:
        verdict = "Visitor counts unavailable"
    elif measured and (a["orders"] > a["visitors"] or b["orders"] > b["visitors"]):
        verdict = "Cannot compare: more orders than visitors"
    elif not measured or min(a["orders"], b["orders"]) < MIN_ORDERS_VERDICT or days < MIN_DAYS_VERDICT or conv is None or conv["p"] is None:
        verdict = "Too early"
    elif conv["p"] < 0.05:
        verdict = f"{name_a if conv['diff'] > 0 else name_b} ahead"
    else:
        verdict = "No clear difference"
    return {"a": name_a, "b": name_b, "verdict": verdict, "conversion": conv, "revenue_per_visitor": rev, "needed_per_side": need,
            "still_needed": None if need is None or have is None else max(need - have, 0)}


# ---------------------------------------------------------------------------------------------------------------- the readout

def _key(url: str) -> str:
    return lv.entry_key(page_paths.page_key(url) or "")


def _short(url: str) -> str:
    u = urlsplit(url)
    return (u.hostname or "") + u.path


def _stats(orders: list[dict], visitors) -> dict:
    total = sum(float(o["total_price"]) for o in orders)
    return {"visitors": visitors, "orders": len(orders), "revenue": total, "revenue_sq": sum(float(o["total_price"]) ** 2 for o in orders)}


def _shown(s: dict, cpv, all_visitors, measured: bool) -> dict:
    v = s["visitors"]
    orders = s["orders"] if measured else None
    revenue = round(s["revenue"], 2) if measured else None
    cr = lv._div(orders, v, 6)
    rpv = lv._div(revenue, v, 6)
    return {"visitors": v, "share": lv._div(v, all_visitors, 4), "spend": None if cpv is None or v is None else round(cpv * v, 2), "cost_per_visitor": None if cpv is None else round(cpv, 4),
            "orders": orders, "cvr": cr, "aov": lv._div(revenue, orders, 2), "revenue": revenue, "cpa": lv._div(cpv, cr, 2), "roas": lv._div(rpv, cpv, 2)}


def project(spend, cpv, pages: list[dict]) -> dict:
    """pages: [{share, stats:{visitors, orders, revenue}, ...}] -> each page's projection for `spend`, and the blended total of the current split."""
    rows, blend_orders, blend_revenue, complete = [], 0.0, 0.0, True
    for p in pages:
        s, share = p["stats"], p["share"]
        v, orders = s["visitors"], s["orders"]
        early = orders is None or v is None or orders < MIN_ORDERS_PROJECTION
        cr = None if early or not v else orders / v
        rpv = None if early or not v else s["revenue"] / v
        usable = cr is not None and cpv and spend is not None
        page_spend = None if spend is None or share is None else spend * share
        page_visitors = None if page_spend is None or not cpv else page_spend / cpv
        proj_orders = page_visitors * cr if usable and page_visitors is not None else None
        proj_revenue = page_visitors * rpv if usable and page_visitors is not None else None
        rows.append({"page": p["page"], "url": p["url"], "checkout": p["checkout"], "tags": p["tags"], "share": share, "spend": None if page_spend is None else round(page_spend, 2),
                     "visitors": None if page_visitors is None else round(page_visitors), "measured_visitors": v, "measured_orders": orders,
                     "cvr": None if v in (None, 0) or orders is None else orders / v, "too_early": early,
                     "orders": None if proj_orders is None else round(proj_orders, 1), "cpa": round(cpv / cr, 2) if usable and cr else None,
                     "roas": round(rpv / cpv, 2) if usable else None,
                     "all_orders": round(spend / cpv * cr, 1) if usable else None, "all_revenue": round(spend / cpv * rpv, 2) if usable else None})
        if share:
            if proj_orders is None:
                complete = False
            else:
                blend_orders += proj_orders
                blend_revenue += proj_revenue
        elif share is None:
            complete = False
    blended = None
    if complete and rows and spend:
        blended = {"spend": round(spend, 2), "visitors": round(spend / cpv), "orders": round(blend_orders, 1), "revenue": round(blend_revenue, 2),
                   "cpa": lv._div(spend, blend_orders, 2), "roas": lv._div(blend_revenue, spend, 2)}
    return {"rows": rows, "blended": blended}


def build_test(src, routes: list[dict] | None, visitors: list[dict] | None, today: dt.date, spend_override: dict | None = None,
               routes_error: str | None = None, visitors_error: str | None = None) -> dict:
    """spend_override: {product slug: spend amount typed on the page}."""
    names = src.product_names()
    spans = src.spans()
    last_order, last_spend = spans["orders"][1], spans["spend"][1]
    ends = [today - dt.timedelta(days=1)]
    ends.append(last_order - dt.timedelta(days=1) if last_order else dt.date.min)
    ends.append(last_spend or dt.date.min)
    through = min(ends)
    measured = through >= FIRST_DAY
    days = (through - FIRST_DAY).days + 1 if measured else 0
    out = {"view": "landing-test", "start": "December 2, 2026 at 5:36 pm Pacific", "first_day": lv._iso(FIRST_DAY), "through": lv._iso(through) if measured else None, "days": days,
           "caption": TEST_CAPTION, "peeking": PEEKING, "min_orders": MIN_ORDERS_VERDICT, "min_days": MIN_DAYS_VERDICT, "min_orders_projection": MIN_ORDERS_PROJECTION,
           "routes_status": "ok" if routes else "unavailable", "routes_error": routes_error, "visitors_status": "ok" if visitors is not None else "unavailable",
           "visitors_error": visitors_error, "products": [],
           "message": None if measured else (f"The first whole day of the test is {FIRST_DAY:%B} {FIRST_DAY.day}, 2026. Results appear once that day’s orders and spend have loaded "
                                              "(orders load once a day in the early afternoon).")}
    if not routes:
        return out

    rules = lv.PageRules(src.ad_links(), names)
    orders = src.orders(FIRST_DAY, through) if measured else []
    ad_spend = src.ad_spend(FIRST_DAY, through) if measured else []

    by_product: dict[str, list] = {}
    for e in routes:
        slug = PRODUCT_SLUGS.get(e["product"])
        if slug:
            by_product.setdefault(slug, []).append(e)

    for slug, entries in by_product.items():
        paths = [_key(e["via"] or e["entry"]) for e in entries]
        spend_keys = set(paths) | {_key(e["entry"]) for e in entries}
        pages: dict[tuple, dict] = {}
        for e, path in zip(entries, paths):
            for d in e["destinations"]:
                k = (d["checkout"], page_paths.page_key(d["url"]))
                pg = pages.setdefault(k, {"checkout": d["checkout"], "key": k[1], "url": d["url"], "page": _short(d["url"]), "tags": [], "feeds": []})
                if d["tag"] and d["tag"] not in pg["tags"]:
                    pg["tags"].append(d["tag"])
                pg["feeds"].append({"path": path, "tag": d["tag"], "share": d["share"] / 100.0})

        mine = [r for r in visitors or [] if lv.entry_key(r["path"].lower().rstrip("/")) in paths and r["date"] >= TEST_START.date()]
        window = [r for r in mine if measured and FIRST_DAY <= r["date"] <= through]

        def count(rows, path=None, source="ccnew", variant=None):
            return sum(r["n"] for r in rows if r["source"] == source and (path is None or lv.entry_key(r["path"].lower().rstrip("/")) == path)
                       and (variant is None or r["variant"] == variant))

        def seen(n):
            """No visitor feed, or no measured day: unknown, not zero."""
            return n if visitors is not None and measured else None

        cc_v, shop_v = count(window, variant="k"), count(window, variant="s")
        product_v = cc_v + shop_v

        spend = None
        if measured:
            spend = sum(float(r["spend"] or 0) for r in ad_spend if lv.entry_key(rules.destination(r["ad_id"]) or "") in spend_keys)
        cpv = spend / product_v if spend and visitors is not None and product_v else None

        champ = [o for o in orders if o["checkout"] == "CheckoutChamp" and lv.ORDER_PRODUCT_SLUG.get(o.get("product")) == slug]
        online = [o for o in orders if o["checkout"] == "Shopify" and lv.ORDER_PRODUCT_SLUG.get(o.get("product")) == slug]
        shop_page_keys = {k[1] for k in pages if k[0] == "Shopify"}
        shop_tags = {(k[1], t) for k, p in pages.items() if k[0] == "Shopify" for t in p["tags"]}
        tagged = [o for o in online if (o.get("landing_path"), o.get("redirect_tag")) in shop_tags]
        untagged = [o for o in online if not o.get("redirect_tag") and o.get("landing_path") in shop_page_keys and app_only(o.get("landing_path"))]
        counted = tagged + untagged
        on_test_pages = [o for o in orders if o["checkout"] == "Shopify" and o.get("landing_path") in shop_page_keys]
        matching = {"online_orders": len(online), "with_landing_address": sum(1 for o in online if o.get("landing_path")), "with_tag": sum(1 for o in online if o.get("redirect_tag")),
                    "counted_for_shopify": len(counted), "counted_by_page": len(untagged), "on_test_pages": len(on_test_pages), "on_test_pages_tagged": sum(1 for o in on_test_pages if o.get("redirect_tag"))}

        variants, page_rows, page_stats = [], [], []
        for k, p in pages.items():
            if k[0] == "CheckoutChamp":
                visitors_n = seen(cc_v)
                page_orders = champ
            else:
                n = 0
                for f in {(x["path"], x["tag"]) for x in p["feeds"]}:
                    n += count(window, f[0], "new", f[1]) if f[1] in PAGE_TAGS else count(window, f[0], "ccnew", "s")
                visitors_n = seen(n)
                page_orders = [o for o in counted if o.get("landing_path") == k[1] and (o.get("redirect_tag") in p["tags"] or not o.get("redirect_tag"))]
                for tag in p["tags"]:
                    feeds = {x["path"] for x in p["feeds"] if x["tag"] == tag}
                    tn = sum(count(window, f, "new", tag) if tag in PAGE_TAGS else count(window, f, "ccnew", "s") for f in feeds)
                    variants.append({"label": f"Shopify page {p['page']} (tag {tag})", "checkout": "Shopify", "sub": True,
                                     "stats": _stats([o for o in page_orders if o.get("redirect_tag") == tag], seen(tn))})
            page_stats.append({"checkout": k[0], "page": p["page"], "url": p["url"], "tags": p["tags"], "feeds": p["feeds"], "stats": _stats(page_orders, visitors_n)})

        arm_cc, arm_shop = _stats(champ, seen(cc_v)), _stats(counted, seen(shop_v))
        arms = [{"label": "Checkout Champ", "checkout": "CheckoutChamp", "sub": False, "stats": arm_cc},
                {"label": "Shopify (all pages)", "checkout": "Shopify", "sub": False, "stats": arm_shop}]

        # the split each page gets: the entries' shares weighted by how many new visitors each entry assigned
        weights = {path: count(mine, path) for path in set(paths)}
        total_w = sum(weights.values())
        if not total_w:
            first = next((path for e, path in zip(entries, paths) if e["kind"] == "ad_link"), paths[0])
            weights, total_w = {first: 1}, 1
        for p in page_stats:
            p["share"] = round(sum(weights.get(f["path"], 0) * f["share"] for f in p["feeds"]) / total_w, 4)
        page_stats.sort(key=lambda p: (p["checkout"] != "CheckoutChamp", -p["share"]))
        for p in page_stats:
            p["stats_shown"] = p["stats"] if measured else {**p["stats"], "orders": None}

        override = (spend_override or {}).get(slug)
        use = override if override is not None else spend
        projection = project(use, cpv, [{**p, "stats": p["stats_shown"]} for p in page_stats])
        page_visitors = sum(p["stats"]["visitors"] or 0 for p in page_stats if p["checkout"] == "Shopify")

        # sample ratio: every assigned visitor since the start against the share each entry is set to
        all_cc, all_shop = count(mine, variant="k"), count(mine, variant="s")
        expected = None
        if all_cc + all_shop:
            expected = sum(count(mine, path) * sum(d["share"] for d in e["destinations"] if d["checkout"] == "CheckoutChamp") / 100.0 for e, path in zip(entries, paths)) / (all_cc + all_shop)
        shop_pages = [p for p in page_stats if p["checkout"] == "Shopify"]
        page_cmp = [compare(p["stats"], shop_pages[0]["stats"], days, p["page"], shop_pages[0]["page"]) for p in shop_pages[1:]] if measured else []

        out["products"].append({
            "slug": slug, "name": names.get(slug) or slug, "entries": [_short(e["entry"]) for e in entries],
            "assigned_since_start": None if visitors is None else {"champ": all_cc, "shopify": all_shop},
            "spend": None if spend is None else round(spend, 2), "spend_used": None if use is None else round(use, 2), "spend_typed": override is not None,
            "visitors": seen(product_v), "cost_per_visitor": None if cpv is None else round(cpv, 4),
            "shopify_visitors": seen(shop_v), "shopify_page_visitors": seen(page_visitors),
            "variants": [{"label": v["label"], "checkout": v["checkout"], "sub": v["sub"], **_shown(v["stats"], cpv, product_v or None, measured)} for v in arms + variants],
            "comparison": compare(arm_cc, arm_shop, days, "Checkout Champ", "Shopify") if measured else
                          {"a": "Checkout Champ", "b": "Shopify", "verdict": "Too early", "conversion": None, "revenue_per_visitor": None, "needed_per_side": None, "still_needed": None},
            "page_comparisons": page_cmp, "sample_ratio": sample_ratio(all_cc, all_shop, expected), "projection": projection,
            "matching": matching})
    out["products"].sort(key=lambda p: -(p["spend"] or 0))
    return out


def readout(src, today: dt.date, spend_override: dict | None = None, fetch=None) -> dict:
    fetch = fetch or fetch_json
    routes = visitors = None
    routes_error = visitors_error = None
    try:
        routes = clean_routes(fetch("/__routes"))
    except ValueError as e:
        routes_error = f"The routing map cannot be read ({e}), so the test readout cannot be shown."
    try:
        visitors = clean_visitors(fetch("/__visitors"))
    except ValueError as e:
        visitors_error = f"Visitor counts unavailable: {e}."
    return build_test(src, routes, visitors, today, spend_override, routes_error, visitors_error)
