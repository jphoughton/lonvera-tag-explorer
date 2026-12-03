"""Fixtures for the API tests: a throwaway Postgres database seeded with tests/api/fixture_data.py (see seed_fixture.py)."""
from __future__ import annotations

import os

import psycopg
import pytest
from werkzeug.security import generate_password_hash

from app import create_app

from . import seed_fixture as S

PG_BASE = os.environ.get("TEST_PG_BASE", "postgresql://localhost")
DB_NAME = os.environ.get("TEST_API_DB", "tagexp_apitest")
DB_URL = f"{PG_BASE}/{DB_NAME}"
USERS_PLAIN = {"JoshHoughton": "correct horse battery", "Lazer": "staple battery horse"}
PASSWORD = USERS_PLAIN["JoshHoughton"]
# cheap scrypt parameters keep ~700 test logins fast; production hashes use werkzeug's default scrypt (scripts/auth/hash_password.py)
USERS = {u: generate_password_hash(pw, method="scrypt:1024:8:1") for u, pw in USERS_PLAIN.items()}


@pytest.fixture(scope="session")
def fx():
    try:
        S.recreate_db(f"{PG_BASE}/postgres", DB_NAME)
        with psycopg.connect(DB_URL) as conn:
            S.apply_migrations(conn)
            return S.seed(conn)
    except psycopg.OperationalError as e:       # no local Postgres -> skip the whole suite instead of erroring
        pytest.skip(f"Postgres not available for API tests: {e}")


@pytest.fixture(autouse=True)
def _real_projection_package(monkeypatch):
    """The projection tests point registry.PACKAGE at fake packages and the app reads it on every request, so an API test that follows one on the same worker
    got stub results (500 on /api/projection/pnl/table). Which files share a worker depends on the run, so it showed up now and then."""
    from app.projection import registry
    monkeypatch.setattr(registry, "PACKAGE", "app.projection")


def make_app(**overrides):
    cfg = {"DATABASE_URL": DB_URL, "APP_USERS": dict(USERS), "SECRET_KEY": "test-secret-key", "DEV_INSECURE_COOKIES": True,
           "LOGIN_MAX_FAILS": 5, "DB_POOL_MAX": 4, "RESPONSE_CACHE_MB": 0,
           "LIVE_VISITORS_URL": "", "UPSTACK_API_KEY": "", "UPSTACK_PIXEL_ID": ""}        # (no test calls an outside source)          # (tests of the cache turn it on explicitly)
    cfg.update(overrides)
    from app.projection import registry
    fake, registry.PACKAGE = registry.PACKAGE, "app.projection"        # a projection test on this worker may have left a fake package in place: the app registers the real modules
    try:
        return create_app(cfg)
    finally:
        registry.PACKAGE = fake


@pytest.fixture(scope="session")
def app(fx):
    a = make_app()
    yield a
    a.extensions["pool"].close()


@pytest.fixture()
def app_factory(fx):
    """Build extra apps (own login throttle / cookie policy) and close their pools afterwards."""
    made = []

    def factory(**overrides):
        a = make_app(**overrides)
        made.append(a)
        return a

    yield factory
    for a in made:
        a.extensions["pool"].close()


@pytest.fixture()
def anon(app):
    return app.test_client()


@pytest.fixture()
def client(app):
    c = app.test_client()
    r = c.post("/api/login", json={"username": "JoshHoughton", "password": PASSWORD})
    assert r.status_code == 204
    return c


@pytest.fixture(scope="session")
def pg(fx):
    """Direct (plain) connection for assertions about the database itself."""
    with psycopg.connect(DB_URL) as conn:
        yield conn
