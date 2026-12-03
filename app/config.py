"""App configuration. Everything comes from environment variables (Railway); tests pass overrides to create_app()."""
from __future__ import annotations

import os


def _flag(v: str | None) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


# Meta ad accounts by the name stored in meta_ads.account -> numeric account id (used to deep-link into Ads Manager)
META_ACCOUNT_IDS = {"lonvera main": "1671338033619223", "lonvera backup": "1543579384022317"}


def ads_manager_url(account: str | None, ad_id: str | None) -> str | None:
    """https://adsmanager.facebook.com/adsmanager/manage/ads?act=<account id>&selected_ad_ids=<ad id>; None when the account or ad is unknown."""
    if not ad_id or not account:
        return None
    key = str(account).strip().lower()
    act = META_ACCOUNT_IDS.get(key)
    if act is None and key.removeprefix("act_").isdigit():
        act = key.removeprefix("act_")
    return f"https://adsmanager.facebook.com/adsmanager/manage/ads?act={act}&selected_ad_ids={ad_id}" if act else None


def load_config(overrides: dict | None = None) -> dict:
    env = os.environ
    insecure = _flag(env.get("DEV_INSECURE_COOKIES"))
    cfg = {
        "DATABASE_URL": env.get("DATABASE_URL", ""),
        # JSON object {"JoshHoughton": "<werkzeug scrypt hash>", "Lazer": "<hash>"}. Missing / empty / invalid = nobody can log in (fail closed).
        "APP_USERS": env.get("APP_USERS", ""),
        # A missing SECRET_KEY is only tolerated in local dev (DEV_INSECURE_COOKIES=1): sessions would otherwise
        # differ per gunicorn worker.
        "SECRET_KEY": env.get("SECRET_KEY", "") or ("dev-only-secret-key" if insecure else ""),
        "DEV_INSECURE_COOKIES": insecure,
        # AUTH_DISABLED=1 opens the whole app (every check passes, user = "guest"). Unset it / set 0 and the APP_USERS logins apply again.
        "AUTH_DISABLED": _flag(env.get("AUTH_DISABLED")),
        # Ad previews (server-side Graph call). Unset = the preview endpoints answer {"enabled": false}. Never returned or logged.
        "META_PREVIEW_TOKEN": env.get("META_PREVIEW_TOKEN", ""),
        # Live page (/live, app/live.py). Without both Upstack values the page says so and makes no Upstack call. Never returned or logged.
        "UPSTACK_API_KEY": env.get("UPSTACK_API_KEY", ""),
        "UPSTACK_PIXEL_ID": env.get("UPSTACK_PIXEL_ID", ""),
        "LIVE_VISITORS_URL": env.get("LIVE_VISITORS_URL", "https://shop.lonvera.com/__visitors"),
        "LIVE_SYNC": False,                                    # tests: refresh inside the request instead of a background thread
        "SESSION_DAYS": int(env.get("SESSION_DAYS", "30")),
        "LOGIN_MAX_FAILS": int(env.get("LOGIN_MAX_FAILS", "5")),                 # failures per (client IP, username) in the window
        "LOGIN_MAX_FAILS_IP": int(env.get("LOGIN_MAX_FAILS_IP", "20")),          # failures per client IP in the window
        "API_KEY_MAX_FAILS_IP": int(env.get("API_KEY_MAX_FAILS_IP", "20")),      # failed API key lookups per client IP in the same window
        "LOGIN_FAIL_WINDOW_SEC": int(env.get("LOGIN_FAIL_WINDOW_SEC", "600")),
        "DB_POOL_MIN": int(env.get("DB_POOL_MIN", "1")),
        "DB_POOL_MAX": int(env.get("DB_POOL_MAX", "8")),
        "STATEMENT_TIMEOUT_MS": int(env.get("STATEMENT_TIMEOUT_MS", "20000")),
        # In-process cache of finished metrics responses (MB, 0 = off): served until the ETL changes the data, see app/respcache.py.
        "RESPONSE_CACHE_MB": int(env.get("RESPONSE_CACHE_MB", "64")),
        "RESPONSE_CACHE_TTL_SEC": int(env.get("RESPONSE_CACHE_TTL_SEC", "600")),
        # Railway terminates TLS at a proxy; trust exactly one hop for the client IP / scheme.
        "TRUST_PROXY": _flag(env.get("TRUST_PROXY")) or bool(env.get("RAILWAY_ENVIRONMENT")),
    }
    if overrides:
        cfg.update(overrides)
    return cfg
