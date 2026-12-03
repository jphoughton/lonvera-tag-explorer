"""/api/live: the call budget (5 minutes, 4 queries, only on request, back-off), the shared cache, and aggregates only."""
import datetime as dt
import json

import psycopg
import pytest

from app import live as L

from .conftest import DB_URL

NOW = dt.datetime(2026, 11, 3, 20, 0, tzinfo=dt.timezone.utc)       # 12:00 Pacific


def answer(*_a):
    return {"results": [{"data": {"primary": [{"orders.count": "7", "city": "Sydney", "tracked.sessions": 3, "order_type": "one_time_order", "dt": "2026-11-03T11:00:00"}],
                                  "compare": [{"orders.count": 5}]}}]}


@pytest.fixture()
def db(fx):
    with psycopg.connect(DB_URL, autocommit=True) as c:
        c.execute("DELETE FROM live_cache"), c.execute("DELETE FROM live_calls")
        yield c
        c.execute("DELETE FROM live_cache"), c.execute("DELETE FROM live_calls")


def cycle(db, at, post):
    held = L.claim(db, "upstack", L.UPSTACK_EVERY, at)
    if held:
        L.refresh_upstack(db, "k", "p", held, at, post)
    return held is not None


def test_one_refresh_per_five_minutes_and_at_most_four_queries(db):
    seen = []

    def post(key, pixel, body):
        seen.append(body)
        return answer()

    ran = [cycle(db, NOW + dt.timedelta(seconds=s), post) for s in range(0, 3600, 30)]      # an hour of viewers asking every 30 seconds
    assert sum(ran) == 12 and 40 <= len(seen) <= 48
    assert db.execute("SELECT sum(calls) FROM live_calls WHERE source = 'upstack'").fetchone()[0] == len(seen)
    sections = db.execute("SELECT data FROM live_cache WHERE key = 'upstack'").fetchone()[0]["sections"]
    assert set(sections) == {"totals", "now", *dict(L.SLOW)}
    ages = {k: (NOW + dt.timedelta(minutes=55) - dt.datetime.fromisoformat(v["as_of"])).total_seconds() / 60 for k, v in sections.items()}
    assert all(ages[k] <= L.INTERVAL_MIN[k] + 5 for k in ages), ages


def test_errors_stop_the_cycle_back_off_and_keep_the_last_values(db):
    assert cycle(db, NOW, answer)
    calls = []

    def limited(*_a):
        calls.append(1)
        raise L.SourceError("Upstack rate limit reached", 900)

    assert cycle(db, NOW + dt.timedelta(minutes=5), limited) and len(calls) == 1
    assert not cycle(db, NOW + dt.timedelta(minutes=19), limited)
    data, error, fails = db.execute("SELECT data, error, fails FROM live_cache").fetchone()
    assert error == "Upstack rate limit reached" and fails == 1 and data["sections"]["totals"]["value"]["today"]["orders.count"] == 7
    assert L.backoff(300, 1, None) == 300 and L.backoff(300, 3, None) == 1200 and L.backoff(300, 9, None) == 1800


def test_queries_compare_with_yesterday_at_the_same_time():
    body = L.query_body("totals", "p", NOW)
    assert body["dateRange"] == {"start": "2026-11-03T00:00:00", "end": "2026-11-03T12:00:00"}
    assert body["compareDateRange"] == {"start": "2026-11-02T00:00:00", "end": "2026-11-02T12:00:00"}
    assert L.query_body("now", "p", NOW)["dateRange"]["start"] == "2026-11-03T11:50:00"


def test_visitor_split_counts_only_today_and_the_split_source():
    rows = [{"date": "2026-11-03", "path": "/bl/sp", "source": s, "variant": v, "n": n} for s, v, n in (("ccnew", "k", 5), ("ccnew", "s", 6), ("new", "a", 99), ("android", "k", 2))]
    rows.append({"date": "2026-11-02", "path": "/bl/sp", "source": "ccnew", "variant": "k", "n": 50})
    out = L.visitor_split({"rows": rows, "timezone": "America/Los_Angeles"}, "2026-11-03")
    assert out["pages"] == [{"path": "/bl/sp", "checkoutchamp": 5, "shopify": 6}] and out["android"] == 2


def test_endpoint_without_keys_makes_no_call_and_returns_aggregates_only(db, app_factory, monkeypatch):
    monkeypatch.setattr(L.requests, "post", lambda *a, **k: pytest.fail("no Upstack call without keys"))
    app = app_factory(LIVE_SYNC=True, LIVE_VISITORS_URL="", UPSTACK_API_KEY="", UPSTACK_PIXEL_ID="", AUTH_DISABLED=True)
    d = app.test_client().get("/api/live").get_json()
    assert d["configured"] is False and d["sections"] == {} and d["calls"] == {}
    text = json.dumps(d).lower()
    assert not any(w in text for w in ("email", "customer_id", "order_number", "order_id", "address"))


def test_endpoint_refreshes_once_for_many_viewers_and_never_leaks_the_key(db, app_factory, monkeypatch):
    calls = []

    class R:
        status_code, headers = 200, {}

        def json(self):
            return answer()

    monkeypatch.setattr(L.requests, "post", lambda *a, **k: calls.append(1) or R())
    app = app_factory(LIVE_SYNC=True, LIVE_VISITORS_URL="", UPSTACK_API_KEY="sekret-key", UPSTACK_PIXEL_ID="sekret-pixel", AUTH_DISABLED=True)
    c = app.test_client()
    first = c.get("/api/live")
    for _ in range(5):
        c.get("/api/live")
    assert len(calls) == 4
    assert first.get_json()["sections"]["totals"]["today"]["orders.count"] == 7
    assert b"sekret" not in first.data and c.get("/live").status_code == 200


def test_login_is_required_when_logins_are_on(anon):
    assert anon.get("/api/live").status_code == 401
