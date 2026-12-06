"""Mock of GET /api/landing-pages/{summary,routing,test} for tests/ui/mock_server.py: made-up rows through the REAL payload builders in app/landing_view.py
and app/landing_test.py. The redirect service is never called: routes and visitor counts are made up here.

Per day: try-beef-liver gets $1,000 of spend, 400 visits and 4 online orders of $50 (tag a); shop.lonvera.com/bl/sp gets $500, 100 visits and 2 Checkout Champ orders of $80; one ad with no
known link spends $100; one online order of $30 starts on the home page. Page table and conversion: last day Nov 2 2026. Checkout test: whole days Dec 3 - Dec 4 2026."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

from flask import jsonify, request

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app import landing_test as T, lp_funnel_view as F, queries as q            # noqa: E402

D = dt.date
LAST = D(2026, 11, 2)
TRY, SP = "https://lonvera.com/pages/try-beef-liver", "https://shop.lonvera.com/bl/sp"
A1, A2, A9 = "120000000000001", "120000000000002", "120000000000009"


class MemSource:
    def __init__(self, first=D(2026, 7, 6), last=LAST, orders_last=None):
        self.first, self.last, self.orders_last = first, last, orders_last or last

    def _days(self, lo, hi, last=None):
        a, b = max(lo, self.first), min(hi, last or self.last)
        return [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]

    def product_names(self):
        return {"vita-bull": "Vita Bull", "beef-liver": "Beef Liver", "boneflex": "Boneflex"}

    def ad_links(self):
        return [{"ad_id": A1, "url": TRY, "product": "beef-liver"}, {"ad_id": A2, "url": SP, "product": "beef-liver"}]

    ADS = ((A1, "beef-liver", 1000.0, 800.0, 10.0), (A2, "beef-liver", 500.0, 200.0, 3.0), (A9, "vita-bull", 100.0, 0.0, 0.0))

    def ad_spend(self, lo, hi):
        n = len(self._days(lo, hi))
        return [{"ad_id": a, "product": p, "spend": s * n} for a, p, s, _r, _c in self.ADS] if n else []

    def ad_visits(self, lo, hi):
        return [{"ad_id": A1, "path": "/pages/try-beef-liver", "visits": 90}, {"ad_id": A1, "path": "/bl/sp", "visits": 10}, {"ad_id": A2, "path": "/bl/sp", "visits": 50}]

    def daily(self, lo, hi):
        meta = sum(a[2] for a in self.ADS)
        return [{"day": d, "meta_spend": meta, "google_spend": 50.0, "new_customers": 8, "revenue": 500.0} for d in self._days(lo, hi)]

    def orders(self, lo, hi):
        o = lambda day, checkout, total, path=None, content=None, tag=None: {"order_date": day, "processed_at": None, "checkout": checkout, "product": "BeefLiver", "total_price": total,
                                                                             "landing_path": path, "redirect_tag": tag, "utm_content": content, "utm_term": None}
        return [x for d in self._days(lo, hi, self.orders_last)
                for x in [o(d, "Shopify", 50.0, "/pages/try-beef-liver", tag="a") for _ in range(4)] + [o(d, "CheckoutChamp", 80.0, content=A2) for _ in range(2)] + [o(d, "Shopify", 30.0, "/")]]

    def visits(self, lo, hi):
        return [{"day": d, "path": p, "visits": n, "atc_visits": n // 10, "ic_visits": 0} for d in self._days(lo, hi) for p, n in (("/pages/try-beef-liver", 400), ("/bl/sp", 100), ("/", 900))]

    def ads(self, ids, names):
        return [{"ad_id": i, "ad_name": "x", "adset_id": "1", "adset_name": "s"} for i in ids]

    def spans(self):
        return {"visits": (self.first, self.last), "ad_visits": (self.first, self.last), "orders": (self.first, self.orders_last), "spend": (self.first, self.last), "actuals": (self.first, self.last)}

    def checkout_days(self, lo, hi):
        return [{"day": d, "path": p, "champ": c, "shopify": s} for d in self._days(lo, hi) for p, c, s in (("/pages/try-beef-liver", 0, 30), ("/bl/sp", 20, 0))]

    def checkout_starts(self, lo, hi):
        return [{"day": lo + dt.timedelta(days=i), "shopify": 12, "champ": 8} for i in range((hi - lo).days + 1)]

    def product_spend_daily(self, lo, hi):
        return [{"day": d, "product": p, "spend": s} for d in self._days(lo, hi) for _a, p, s, _r, _c in self.ADS]

    def funnel_windows(self, lo, hi):
        return [(lo, hi)]

    def funnel(self, lo, hi):
        r = lambda level, product, checkout, path, v, atc, ic, n: {"level": level, "product": product, "checkout": checkout, "path": path, "visitors": v, "atc": atc, "checkout_started": ic, "purchases": n}
        return [r("product", "beef-liver", "", "", 480, None, None, 20), r("checkout", "beef-liver", "Shopify", "", 400, 40, 30, 16), r("checkout", "beef-liver", "CheckoutChamp", "", 100, None, 25, 5),
                r("page", "beef-liver", "Shopify", "/pages/try-beef-liver", 400, 40, 30, 16), r("page", "beef-liver", "CheckoutChamp", "/bl/sp", 100, None, 25, 5),
                r("total", "", "", "", 480, None, None, 20), r("paid", "", "Shopify", "", 480, None, None, 14), r("paid", "", "CheckoutChamp", "", 480, None, None, 6)]

    def unmatched_nc_revenue(self, lo, hi):
        return 123.0


ROUTES = {"entries": [{"product": "Vita Bull", "kind": "ad_link", "entry": "https://shop.lonvera.com/vb/sp", "via": None, "notes": [], "destinations": [
    {"checkout": "CheckoutChamp", "url": "https://shop.lonvera.com/vb/sp", "share": 70, "tag": None}, {"checkout": "Shopify", "url": "https://lonvera.com/pages/try-vita-bull-s", "share": 30, "tag": "a"}]}, {"product": "Beef Liver", "kind": "ad_link", "entry": SP, "via": None, "notes": [], "destinations": [
    {"checkout": "CheckoutChamp", "url": SP, "share": 50, "tag": None}, {"checkout": "Shopify", "url": TRY, "share": 50, "tag": "a"}]}]}
VISITORS = {"timezone": "America/Los_Angeles", "rows": [{"date": d, "path": "/bl/sp", "variant": v, "source": s, "n": n}
                                                        for d in ("2026-12-03", "2026-12-04") for v, s, n in (("k", "ccnew", 100), ("s", "ccnew", 100), ("a", "new", 100))]}


def register(app, deps):
    Bad = deps["Bad"]

    def fake_fetch(path):
        return ROUTES if path == "/__routes" else VISITORS

    @app.get("/api/landing-pages/summary")
    def mock_landing():
        try:
            meta = q.DataMeta(daily_start=D(2026, 5, 6), data_through=LAST, impressions_from=D(2026, 5, 6))
            w = q.parse_window({k: request.args[k] for k in ("window", "from", "to") if k in request.args}, meta)
            lo, hi = w.span(meta)
            rows = [{"day": lo + dt.timedelta(days=i), "product": p, "spend": 1000.0, "sessions": 400, "atc": 40, "checkouts": 20, "purchases": 5, "aov": 80.0, "loaded_at": None}
                    for i in range((min(hi, LAST) - lo).days + 1) for p, _n in F.PRODUCTS]
            split = [{**r, "checkout": c, "spend": 500.0} for r in rows for c in ("shopify", "champ")]
            store = [{"day": r["day"], "sessions_all": 450, "sessions_landing": 400, "new_customers": 5, "nc_revenue": 400.0, "spend": 1000.0} for r in rows if r["product"] == "all"]
            today = hi
            if "from" not in request.args:                  # a window ending at the latest day also gets today so far
                today = hi + dt.timedelta(days=1)
                rows += [{**r, "day": today} for r in rows if r["day"] == hi]
                split += [{**r, "day": today} for r in split if r["day"] == hi]
            checkout = [{"day": r["day"], "checkout": c, "product": pr, "sessions": 0 if pr == "other" else 200, "starts": 0 if pr == "other" else 20, "purchases": 3 if pr != "other" else 1,
                         "nc_revenue": 240.0 if pr == "all" else None, "rev": None if pr == "other" else 240.0 if pr == "all" else 60.0, "rev_orders": 3, "spend": None if pr == "other" else 1500.0 if pr == "all" else 500.0} for r in rows if r["product"] == "all" for c in ("shopify", "champ") for pr in ("all", "beef-liver", "vita-bull", "boneflex", "other")]
            return jsonify({**F.payload(rows, lo, hi, today, split, store, request.args.get("group") or "day", checkout), "window": w.info(meta)})
        except q.ApiError as e:
            raise Bad(e.message)

    @app.get("/api/landing-pages/routing")
    def mock_landing_routing():
        return jsonify(T.routing(fetch=fake_fetch))

    @app.get("/api/landing-pages/test")
    def mock_landing_test():
        override = {request.args["product"]: float(request.args["spend"])} if request.args.get("spend") and request.args.get("product") else {}
        src = MemSource(first=D(2026, 12, 1), last=D(2026, 12, 4), orders_last=D(2026, 12, 5))
        return jsonify(T.readout(src, D(2026, 12, 6), override, fetch=fake_fetch))
