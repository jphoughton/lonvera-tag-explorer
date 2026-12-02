"""Mock of GET /api/funnel for tests/ui/mock_server.py: the REAL payload code in app/funnel.py over made-up days (2026-01-01 .. 2026-11-09).
Per account and day: spend 100 (Main) / 10 (BackUp), impressions 1000 x spend / 50, link clicks, page views, adds to cart, new-customer purchases 2, revenue 150."""
from __future__ import annotations

import datetime as dt

from flask import jsonify, request

from app import funnel as F

LAST = dt.date(2026, 11, 9)
# month-to-month differences so the colour scale and the drivers have something to show: November's cost per 1,000 impressions and adds to cart move
PER = {"Lonvera Main": dict(spend=100, impressions=2000, link_clicks=40, landing_page_views=30, add_to_carts=6, nc_purchases=2, nc_revenue=150, meta_purchases=3),
       "Lonvera BackUp": dict(spend=10, impressions=500, link_clicks=5, landing_page_views=4, add_to_carts=1, nc_purchases=0, nc_revenue=0, meta_purchases=1)}


SHARES = (("vita-bull", 0.4), ("beef-liver", 0.3), ("boneflex", 0.2), ("mixed", 0.1))


class _Res:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class FakeConn:
    def execute(self, sql, params):
        if "funnel_product_daily" in sql:                                        # the account day split over the four products: Vita Bull's cost per impression moves
            out = []
            for row in self.execute("FROM funnel_daily", params).rows:
                for product, share in SHARES:
                    part = {k: (row[k] * share if k in F.SUMS or k == "meta_purchases" else row[k]) for k in row}
                    if product == "vita-bull":
                        part["impressions"] += row["day"].month * 30
                    out.append({**part, "product": product})
            return _Res(out)
        if "funnel_pixel_daily" in sql:                                          # Meta Ads first-time visitors: 400 a day, 300 in February (so NC Conv Rate moves)
            out, d = [], dt.date(2025, 11, 1)
            while d <= params["b"]:
                if d >= params["a"]:
                    out.append({"day": d, "source": "Meta Ads", "new_visitors": 300 if d.month == 2 else 400})
                d += dt.timedelta(days=1)
            return _Res(out)
        if "max(day)" in sql:
            return _Res([{"d": min(LAST, params[0]), "at": None}])
        out, d = [], dt.date(2025, 11, 1)
        while d <= params["b"]:
            if d >= params["a"]:
                n = len(params["accounts"])
                row = {k: sum(PER[a][k] for a in params["accounts"]) for k in F.SUMS + ("meta_purchases",)}
                row["impressions"] += d.month * 20
                row["add_to_carts"] += d.month % 3
                if d.month == 2:
                    row["nc_revenue"] += 10                      # February moves NC-ROAS (through average order value)
                out.append({"day": d, "n": n, "n_nc": n, "n_mp": n, **row})
            d += dt.timedelta(days=1)
        return _Res(out)


class PaidConn:
    """Rows for the Google and Meta + Google views: Google spend 20 and Meta (two accounts) 110 a day, pixel sessions and adds to cart per source, actual new customers 10 a day."""
    def execute(self, sql, params):
        out, d = [], dt.date(2025, 11, 1)
        while d <= params["b"]:
            if d >= params["a"]:
                m = d.month
                if "FROM google_daily" in sql:
                    out.append({"day": d, "spend": 20, "impressions": 800 + m * 10, "nc_customers": 3, "nc_revenue": 200 + (10 if m == 2 else 0)})
                elif "FROM funnel_daily" in sql:
                    out.append({"day": d, "n": 2, "spend": 110, "impressions": 2500 + m * 20})
                elif "FROM upstack_orders_daily" in sql:
                    out.append({"day": d, "nc_customers": 10, "nc_revenue": 700 + (30 if m == 2 else 0)})
                elif "FROM funnel_pixel_daily" in sql:
                    out += [{"day": d, "source": "Meta Ads", "sessions": 400, "add_to_carts": 40 + m % 3, "new_visitors": 250, "loaded_at": None}, {"day": d, "source": "Google Ads", "sessions": 30, "add_to_carts": 4, "new_visitors": 20, "loaded_at": None}]
            d += dt.timedelta(days=1)
        return _Res(out)


def register(app, deps):
    Bad = deps["Bad"]

    @app.get("/api/funnel")
    def funnel_mock():
        account = request.args.get("account", "all")
        if account not in F.ACCOUNTS:
            raise Bad("account must be all or main")
        end = request.args.get("end")
        platform = request.args.get("platform", "meta")
        if platform != "meta":
            return jsonify(F.paid_payload(PaidConn(), platform, today=LAST + dt.timedelta(days=1), grain=request.args.get("grain", "month"), end=dt.date.fromisoformat(end) if end else None,
                                          target=request.args.get("target")))
        return jsonify(F.payload(FakeConn(), account, today=LAST + dt.timedelta(days=1), grain=request.args.get("grain", "month"), end=dt.date.fromisoformat(end) if end else None,
                                 target=request.args.get("target"), product=request.args.get("product") or None))
