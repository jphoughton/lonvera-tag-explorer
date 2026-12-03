"""One definition of "which page is this address" for the Landing pages view: the ETL (Upstack visit paths, Shopify landing_site) and app/landing_view.py (ad destinations) all key pages with it.

A page key is the lower-case path without query string, fragment, locale prefix or trailing slash; the two Lonvera hosts (lonvera.com and shop.lonvera.com) share the key space, any other host is
kept in front of the path. Addresses that can carry a customer's token (checkout, order, account and cart links) are never stored."""
from __future__ import annotations

import re
import urllib.parse

OWN_HOSTS = {"", "lonvera.com", "www.lonvera.com", "shop.lonvera.com"}
PRIVATE_KEY = "(checkout, cart or account link)"
_PRIVATE_SEGMENTS = {"account", "authenticate", "cart", "checkouts", "orders", "wallets"}
_PRIVATE_FIRST = {"a", "apps", "cdn", "tools"}
_LOCALE = re.compile(r"^/[a-z]{2}(-[a-z]{2})?(?=/(pages|products|collections)/)")


def _path(raw: str) -> str:
    p = urllib.parse.unquote(raw or "/").lower()
    p = re.sub(r"/{2,}", "/", p if p.startswith("/") else "/" + p)
    p = _LOCALE.sub("", p)
    if p.endswith("/index.html"):
        p = p[: -len("/index.html")]
    return p.rstrip("/") or "/"


def is_private(path: str) -> bool:
    segs = [s for s in path.split("/") if s]
    if not segs:
        return False
    if segs[0] in _PRIVATE_FIRST or len(path) > 200:
        return True
    return any(s in _PRIVATE_SEGMENTS or re.fullmatch(r"\d{8,}", s) or (len(s) >= 24 and "-" not in s and re.search(r"\d", s)) for s in segs)


def page_key(address: str | None) -> str | None:
    """A full URL or a path -> the page key; None when there is nothing to key; PRIVATE_KEY for token-carrying addresses."""
    if not address or not str(address).strip():
        return None
    s = str(address).strip()
    try:
        u = urllib.parse.urlsplit(s)
    except ValueError:
        return None
    host = (u.hostname or "").lower() if u.scheme or s.startswith("//") else ""
    path = _path(u.path if u.scheme or s.startswith("//") else s.split("?", 1)[0].split("#", 1)[0])
    if is_private(path):
        return PRIVATE_KEY
    return path if host in OWN_HOSTS else host.removeprefix("www.") + path
