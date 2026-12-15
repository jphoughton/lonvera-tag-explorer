"""Shared pieces of the organic social scheduler (docs/SOCIAL.md): slot kinds, products, caption rules, the signed media link and the on/off switches.

Used by etl/social_plan.py (fills the calendar), etl/social_publish.py (publishes due slots) and app/social.py (the /social page and the media route).
No Meta call lives here."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
KINDS = ("feed", "reel", "story")
PRODUCTS = ("vita-bull", "beef-liver", "boneflex")
PRODUCT_LABELS = {"vita-bull": "Vital Bull", "beef-liver": "Beef Liver", "boneflex": "Boneflex"}
PAGE_ID = "161085663758792"
DEFAULT_BASE_URL = "https://web-production-358da.up.railway.app"
MEDIA_TTL_S = 3600
IG_CAPTION_MAX = 2200
RANK_MIN_SPEND = 1000.0                     # an ad family counts as ranked only with this much lifetime Meta spend (Upstack new-customer basis) ...
RANK_MIN_ROAS = 0.50                        # ... and at least this Upstack new-customer return; spend with a lower return goes to the back of the pool
CONCEPT_GAP_DAYS = 7                        # at most one variant of a concept (hook A/B ...) in any 7 days
HEART_KIDNEY = re.compile(r"\b(hearts?|kidneys?)\b", re.I)


def caption_ok(text: str, product: str | None) -> bool:
    """Vital Bull's organs are testicle, liver, prostate and bone marrow only: a Vital Bull caption that names heart or kidney is never used. No other caption rule."""
    t = (text or "").strip()
    if not t:
        return False
    return not (product == "vita-bull" and HEART_KIDNEY.search(t))


# Dated or promo assets are never scheduled: sales, bumpers, holiday and countdown ads age out, and a price or an end date on a post that runs months later is wrong.
PROMO = re.compile(r"(\bsale\b|bumper|bfcm|black\s*friday|cyber|el\s*ni[nñ]o|holiday|christmas|xmas|reindeer|santa|new\s*year|countdown|\d+\s*%\s*off|\bends?\s+(?:in|on|at|today|tonight|tomorrow|soon|midnight|sunday|monday|tuesday|wednesday|thursday|friday|saturday|\d)|limited[\s-]*time|hours?\s+left|"
                   r"buy\s*\d+\s*,?\s*get\s*\d+|\bb\d+g\d+\b|bogo|free\s+shipping|offer[\s-]*promo|offer[\s-]*price|price[\s-]*led|free\s+bottles?|\$\s?\d)", re.I)


def is_promo(*texts) -> bool:
    return any(t and PROMO.search(str(t)) for t in texts)


def is_internal(name: str) -> bool:
    return (name or "").strip().lower().startswith("internal-")


def nk(text: str) -> str:
    """Name key: lower case, extension and every non-alphanumeric removed (file names and Meta ad names differ only in punctuation)."""
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\.[A-Za-z0-9]{2,4}$", "", (text or "").lower()))


_CODE = re.compile(r"^([A-Za-z]{2,6}[-_ ]?(?:[A-Za-z]{1,6}[-_ ]?)?\d+(?:[-_]\d+)?)")


def concept_key(name: str) -> str:
    """The concept a creative belongs to: its name without the hook / variation / copy marker, so hook A and hook B of one concept share a key."""
    t = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", (name or "").strip().lower())
    t = re.sub(r"@\d+x$", "", t)
    t = re.sub(r"(\d+\.\d+)\.\d+$", r"\1", t)
    m = _CODE.match(t)
    if m and not t.startswith(("lonvera", "bull-", "boneflex", "liver-", "beef")):            # static / brief codes: VB-322-20, BF-S15, BL-07 name the concept, the rest is variant noise
        return re.sub(r"[^a-z0-9]+", "", m.group(1))
    t = t.split(" - ")[0] if " - " in t and len(t.split(" - ")[0]) > 5 else t
    t = re.sub(r"[-_ ]*copy[-_ \d]*", " ", t)
    for _ in range(2):
        t = re.sub(r"(?<![a-z])[-_ ]*(hook|variation|var|h|v|ver)[-_ ]*\d+[a-z]?$", "", t.strip())
        t = re.sub(r"[-_ ]*(hook|variation|var)[-_ ]*[a-z]$", "", t.strip())
        t = re.sub(r"[-_ ]*(main[-_ ]*ad|mainad|bumper[-_ ]*ad\d*)$", "", t.strip())
    t = re.sub(r"(\d)[a-z]$", r"\1", t.strip())
    return re.sub(r"[^a-z0-9]+", "", t)


def ig_caption(text: str) -> str:
    """Instagram takes 2,200 characters: cut on a paragraph (else a sentence, else a word) boundary, never mid-word."""
    t = (text or "").strip()
    if len(t) <= IG_CAPTION_MAX:
        return t
    cut = t[:IG_CAPTION_MAX]
    for sep in ("\n\n", "\n", ". ", " "):
        i = cut.rfind(sep)
        if i >= IG_CAPTION_MAX * 0.6:
            return cut[:i].rstrip()
    return cut.rstrip()


# ---------------------------------------------------------------------------------------------------------------- signed media link
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def media_secret() -> bytes:
    s = os.environ.get("SOCIAL_MEDIA_SECRET") or os.environ.get("SECRET_KEY") or ""
    if not s:
        raise RuntimeError("SECRET_KEY (or SOCIAL_MEDIA_SECRET) is required to sign social media links")
    return ("social-media:" + s).encode()


def sign_media(file_id: str, ttl: int = MEDIA_TTL_S, now: float | None = None, secret: bytes | None = None) -> str:
    """A short-lived token for one Drive file: base64url({f: id, e: expiry}) + '.' + HMAC-SHA256. It names exactly one file and expires, so the route cannot list or read anything else."""
    body = _b64(json.dumps({"f": file_id, "e": int((now if now is not None else time.time()) + ttl)}, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret or media_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_media(token: str, now: float | None = None, secret: bytes | None = None) -> str | None:
    """The Drive file id the token was made for, or None when it is malformed, forged or expired."""
    try:
        body, sig = token.split(".", 1)
        good = _b64(hmac.new(secret or media_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        d = json.loads(_unb64(body))
        if not isinstance(d, dict) or int(d["e"]) < (now if now is not None else time.time()):
            return None
        fid = str(d["f"])
        return fid if re.fullmatch(r"[A-Za-z0-9_-]{10,80}", fid) else None
    except Exception:                                                                    # noqa: BLE001 - any bad token is simply "no"
        return None


def media_url(file_id: str, base: str | None = None, **kw) -> str:
    return f"{(base or os.environ.get('SOCIAL_MEDIA_BASE_URL') or DEFAULT_BASE_URL).rstrip('/')}/social-media/{sign_media(file_id, **kw)}"


# ---------------------------------------------------------------------------------------------------------------- switches
def publish_enabled(env=None) -> bool:
    return str((env if env is not None else os.environ).get("SOCIAL_PUBLISH_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def token_present(env=None) -> bool:
    return bool(((env if env is not None else os.environ).get("META_PAGE_TOKEN") or "").strip())


def heartbeat_key() -> str:
    return "social_publish_status"


def drive_session():
    """Read-only Drive session on the service account (never prints credentials)."""
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    from .drive_io import SCOPES, _info
    return AuthorizedSession(service_account.Credentials.from_service_account_info(_info(), scopes=SCOPES))
