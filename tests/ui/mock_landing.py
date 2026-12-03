"""Mock of GET /api/landing-pages/{performance,conversion,routing,test} for tests/ui/mock_server.py: made-up rows through the REAL payload builders in app/landing_view.py,
app/landing_conversion.py and app/landing_test.py. The redirect service is never called: routes and visitor counts are made up here.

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
from app import landing_conversion as C, landing_test as T, landing_view as M, queries as q            # noqa: E402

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

    def ad_daily(self, lo, hi):
        return [{"day": d, "ad_id": a, "product": p, "spend": s, "up_spend": s, "nc_revenue": r, "new_customers": n} for d in self._days(lo, hi) for a, p, s, r, n in self.ADS]

    def ad_spend(self, lo, hi):
        n = len(self._days(lo, hi))
        return [{"ad_id": a, "product": p, "spend": s * n, "up_spend": s * n, "nc_revenue": r * n, "new_customers": c * n} for a, p, s, r, c in self.ADS] if n else []

    def orders(self, lo, hi):
        o = lambda day, checkout, total, path=None, content=None, tag=None: {"order_date": day, "processed_at": None, "checkout": checkout, "product": "BeefLiver", "total_price": total,
                                                                             "landing_path": path, "redirect_tag": tag, "utm_content": content, "utm_term": None}
        return [x for d in self._days(lo, hi, self.orders_last)
                for x in [o(d, "Shopify", 50.0, "/pages/try-beef-liver", tag="a") for _ in range(4)] + [o(d, "CheckoutChamp", 80.0, content=A2) for _ in range(2)] + [o(d, "Shopify", 30.0, "/")]]

    def visits(self, lo, hi):
        return [{"day": d, "path": p, "visits": n, "atc_visits": n // 10} for d in self._days(lo, hi) for p, n in (("/pages/try-beef-liver", 400), ("/bl/sp", 100), ("/", 900))]

    def ads(self, ids, names):
        return [{"ad_id": i, "ad_name": "x", "adset_id": "1", "adset_name": "s"} for i in ids]

    def spans(self):
        return {"visits": (self.first, self.last), "orders": (self.first, self.orders_last), "spend": (self.first, self.last)}

    def unmatched_nc_revenue(self, lo, hi):
        return 123.0


ROUTES = {"entries": [{"product": "Beef Liver", "kind": "ad_link", "entry": SP, "via": None, "notes": [], "destinations": [
    {"checkout": "CheckoutChamp", "url": SP, "share": 50, "tag": None}, {"checkout": "Shopify", "url": TRY, "share": 50, "tag": "a"}]}]}
VISITORS = {"timezone": "America/Los_Angeles", "rows": [{"date": d, "path": "/bl/sp", "variant": v, "source": s, "n": n}
                                                        for d in ("2026-12-03", "2026-12-04") for v, s, n in (("k", "ccnew", 100), ("s", "ccnew", 100), ("a", "new", 100))]}


def register(app, deps):
    Bad = deps["Bad"]

    def fake_fetch(path):
        return ROUTES if path == "/__routes" else VISITORS

    @app.get("/api/landing-pages/performance")
    def mock_landing():
        try:
            meta = q.DataMeta(daily_start=D(2026, 5, 6), data_through=LAST, impressions_from=D(2026, 5, 6))
            w = q.parse_window({k: request.args[k] for k in ("window", "from", "to") if k in request.args}, meta)
            return jsonify(M.build(MemSource(), w, meta, request.args.get("product")))
        except q.ApiError as e:
            raise Bad(e.message)

    @app.get("/api/landing-pages/conversion")
    def mock_landing_conversion():
        return jsonify(C.build(MemSource(), request.args.get("by", "product"), request.args.get("grain", "week"), request.args.get("row"), request.args.get("product")))

    @app.get("/api/landing-pages/routing")
    def mock_landing_routing():
        return jsonify(T.routing(fetch=fake_fetch))

    @app.get("/api/landing-pages/test")
    def mock_landing_test():
        override = {request.args["product"]: float(request.args["spend"])} if request.args.get("spend") and request.args.get("product") else {}
        src = MemSource(first=D(2026, 12, 1), last=D(2026, 12, 4), orders_last=D(2026, 12, 5))
        return jsonify(T.readout(src, D(2026, 12, 6), override, fetch=fake_fetch))
