"""Mock /api/live: the real payload shape (app/live.py shapes each section) over made-up Upstack answers."""
import datetime as dt

from flask import jsonify

from app import live as L


def _answer(primary, compare=None):
    return {"results": [{"data": {"primary": primary, "compare": compare or []}}]}


def sample(now):
    day = now.astimezone(L.PT).date().isoformat()
    totals = {m: 100.0 for m in L.TOTAL_MEASURES}
    totals.update({"orders.total_revenue": 5000.0, "orders.count": 80.0, "meta.spend": 1000.0, "google.spend": 0.0, "orders.new_customer_total_revenue": 800.0})
    answers = {
        "totals": _answer([totals], [{**totals, "orders.count": 64.0}]),
        "now": _answer([{"tracked.visitors": 42, "tracked.add_to_carts": 3, "tracked.initiate_checkouts": 2, "tracked.purchases": 1}]),
        "series": _answer([{"dt": f"{day}T0{i}:00:00", "tracked.sessions": 10 + i, "orders.count": i} for i in range(6)]),
        "checkout_cc": _answer([{"orders.count": 30, "orders.total_revenue": 1800, "orders.new_customers": 12}], [{"orders.count": 25}]),
        "checkout_web": _answer([{"orders.count": 10, "orders.total_revenue": 700, "orders.new_customers": 8}], [{"orders.count": 5}]),
        "cities": _answer([{"city": "Sydney", "tracked.sessions": 20}, {"city": None, "tracked.sessions": 5}]),
        "order_types": _answer([{"order_type": "one_time_order", "orders.count": 50, "orders.total_revenue": 3000}]),
    }
    sections = {k: {**L.shape(k, a), "as_of": now.isoformat(), "every_min": L.INTERVAL_MIN[k], "old": False} for k, a in answers.items()}
    return {"now": now.isoformat(), "day": day, "configured": True, "sections": sections, "upstack_error": None, "visitors_error": None,
            "visitors": {"pages": [{"path": "/bl/sp", "checkoutchamp": 7, "shopify": 9}], "android": 4, "counted_in": "America/Los_Angeles", "as_of": now.isoformat(), "old": False},
            "products": {"available": True, "newest_order": now.isoformat(), "loaded_at": now.isoformat(),
                         "days": [{"day": day, "complete": False, "rows": [{"product": "Beef Liver", "orders": 4, "units": 9, "sales": 250.0}]}]},
            "hourly_snapshot": None, "calls": {"upstack": {"this_hour": 8, "last_hour": 40, "recent_errors": 0}},
            "limits": {"upstack_every_s": L.UPSTACK_EVERY, "upstack_max_calls": L.UPSTACK_MAX_CALLS, "visitors_every_s": L.VISITORS_EVERY}}


def register(app):
    app.add_url_rule("/api/live", "mock_live", lambda: jsonify(sample(L.utcnow())))
