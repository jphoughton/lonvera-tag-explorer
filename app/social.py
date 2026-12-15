"""Organic social scheduler (/social): the calendar of posts that go to the Lonvera Facebook Page and its Instagram account, and the signed media link Meta fetches files from.

Reads use the app's read-only pool; every edit is one short read-write transaction (projection.rwdb). Nothing here calls Meta. Publishing is etl/social_publish.py (cron service `social`).
Routes: GET /api/social/status, /api/social/slots, /api/social/thumb/<slot_id>; POST /api/social/slots/<id>/{approve,skip,unskip,caption,swap}, POST /api/social/approve;
GET|HEAD /social-media/<token> (public by design: the signed token names one Drive file and expires after about an hour; there is no listing).
Docs: docs/SOCIAL.md."""
from __future__ import annotations

import datetime as dt
import json
import re

import requests
from flask import Blueprint, Response, current_app, jsonify, request

from etl import social_common as sc
from etl import social_plan as sp

from . import db
from . import queries as q

bp = Blueprint("social", __name__)
DRIVE = "https://www.googleapis.com/drive/v3"
_LIMITER = "_social_limiter"
COLS = ("id, slot_date, slot_time, kind, product, asset_file_id, asset_name, asset_mime, asset_width, asset_height, asset_nc_spend, asset_nc_roas, caption, caption_source, asset_source, ad_text, status, edited, "
        "fb_post_id, fb_status, fb_attempts, fb_error, ig_post_id, ig_status, ig_attempts, ig_error, note, published_at")
_session = None


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def _rw():
    from .projection import rwdb
    return rwdb.get_rw()


def _guard():
    from . import api
    return api._views_write_guard(_LIMITER, "SOCIAL_WRITES_PER_MIN", 60)


def _date(s, name):
    try:
        return dt.date.fromisoformat(str(s))
    except (TypeError, ValueError):
        raise q.ApiError(400, f"{name} must be a date like 2026-12-15") from None


def _shape(r: dict) -> dict:
    out = {k: _iso(r[k]) for k in r}
    out["slot_time"] = str(r["slot_time"])[:5]
    out["thumb"] = f"/api/social/thumb/{r['id']}" if r.get("asset_file_id") else None
    out["is_video"] = (r.get("asset_mime") or "").startswith("video/")
    for k in ("asset_nc_spend", "asset_nc_roas"):
        out[k] = float(r[k]) if r[k] is not None else None
    return out


# ------------------------------------------------------------------------------------------------------------------------ reads
@bp.get("/api/social/status")
def status():
    """Is publishing on, is the token there (what the `social` service last reported), and the totals."""
    conn = db.get_conn()
    hb = conn.execute("SELECT value, updated_at FROM app_meta WHERE key = %s", (sc.heartbeat_key(),)).fetchone()
    beat = {}
    if hb:
        try:
            beat = json.loads(hb["value"])
        except ValueError:
            beat = {}
    tot = conn.execute("SELECT count(*) AS slots, count(*) FILTER (WHERE asset_file_id IS NOT NULL) AS with_asset, count(*) FILTER (WHERE status = 'approved') AS approved, "
                       "count(*) FILTER (WHERE status = 'published') AS published, count(*) FILTER (WHERE status = 'failed') AS failed, min(slot_date) AS first_day, max(slot_date) AS last_day "
                       "FROM social_slots").fetchone()
    return jsonify(publishing_on=bool(beat.get("enabled")), token_present=bool(beat.get("token_present")), checked_at=beat.get("at"), state=beat.get("state") or "never run",
                   totals={k: _iso(v) for k, v in tot.items()})


@bp.get("/api/social/slots")
def slots():
    """Slots in a date range ({from, to} Pacific dates, default today + 14 days) with optional kind / product / status filters, plus counts of the whole range by kind, product and status."""
    today = dt.datetime.now(sc.PT).date()
    d1 = _date(request.args.get("from") or today, "from")
    d2 = _date(request.args.get("to") or today + dt.timedelta(days=14), "to")
    if d2 < d1 or (d2 - d1).days > 400:
        raise q.ApiError(400, "to must be on or after from, within 400 days")
    conn = db.get_conn()
    base = conn.execute(f"SELECT {COLS} FROM social_slots WHERE slot_date BETWEEN %s AND %s ORDER BY slot_date, slot_time, kind, id", (d1, d2)).fetchall()
    counts = {"kind": {}, "product": {}, "status": {}, "with_caption": 0}
    for r in base:
        for k in ("kind", "product", "status"):
            counts[k][r[k] or "none"] = counts[k].get(r[k] or "none", 0) + 1
        counts["with_caption"] += bool(r["caption"])
    f = {k: request.args.get(k) for k in ("kind", "product", "status")}
    rows = [r for r in base if all(not v or (r[k] or "none") == v for k, v in f.items())]
    return jsonify({"from": str(d1), "to": str(d2), "total": len(base), "shown": len(rows), "counts": counts, "slots": [_shape(r) for r in rows]})


@bp.get("/api/social/thumb/<int:slot_id>")
def thumb(slot_id: int):
    """A small picture of the slot's asset, read from Drive's own thumbnail. The browser keeps it for a day."""
    r = db.get_conn().execute("SELECT asset_file_id FROM social_slots WHERE id = %s", (slot_id,)).fetchone()
    if not r or not r["asset_file_id"]:
        raise q.ApiError(404, "no asset")
    s = _drive()
    try:
        j = s.get(f"{DRIVE}/files/{r['asset_file_id']}", params={"fields": "thumbnailLink", "supportsAllDrives": "true"}, timeout=20).json()
        link = j.get("thumbnailLink")
        if not link:
            raise q.ApiError(404, "no thumbnail yet")
        img = requests.get(re.sub(r"=s\d+$", "=s360", link), timeout=20)
    except requests.RequestException:
        raise q.ApiError(502, "Drive did not answer") from None
    if img.status_code != 200:
        raise q.ApiError(404, "no thumbnail yet")
    resp = Response(img.content, mimetype=img.headers.get("Content-Type", "image/jpeg"))
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def _secret() -> bytes:
    """The key the `social` service signs with is the same SECRET_KEY variable; the app's configured key is the fallback."""
    try:
        return sc.media_secret()
    except RuntimeError:
        return ("social-media:" + current_app.config["SECRET_KEY"]).encode()


def _drive():
    global _session
    if _session is None:
        _session = sc.drive_session()
    return _session


# ------------------------------------------------------------------------------------------------------------------------ the signed media link
@bp.route("/social-media/<token>", methods=["GET", "HEAD"])
def media(token: str):
    """Stream one Drive file to Meta. Public: the HMAC token (about 1 hour) is the access, and it names exactly one file. Range requests are passed through so video fetches resume."""
    fid = sc.verify_media(token, secret=_secret())
    if not fid:
        return Response("expired or invalid link", status=404, mimetype="text/plain")
    hdr = {}
    if request.headers.get("Range"):
        hdr["Range"] = request.headers["Range"]
    try:
        up = _drive().get(f"{DRIVE}/files/{fid}", params={"alt": "media", "supportsAllDrives": "true"}, headers=hdr, stream=True, timeout=60)
    except requests.RequestException:
        return Response("storage did not answer", status=502, mimetype="text/plain")
    if up.status_code not in (200, 206):
        return Response("not found", status=404 if up.status_code in (403, 404) else 502, mimetype="text/plain")
    out = {k: up.headers[k] for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges") if k in up.headers}
    out["Cache-Control"] = "private, no-store"
    if request.method == "HEAD":
        up.close()
        return Response(status=up.status_code, headers=out)
    return Response(up.iter_content(1 << 20), status=up.status_code, headers=out)


# ------------------------------------------------------------------------------------------------------------------------ edits
def _body() -> dict:
    b = request.get_json(silent=True)
    return b if isinstance(b, dict) else {}


def _slot_for_edit(w, sid: int) -> dict:
    r = w.execute("SELECT * FROM social_slots WHERE id = %s FOR UPDATE", (sid,)).fetchone()
    if not r:
        raise q.ApiError(404, "slot not found")
    if r["status"] == "published" or r["fb_post_id"] or r["ig_post_id"]:
        raise q.ApiError(409, "this slot is already published (at least one platform)")
    return r


@bp.post("/api/social/slots/<int:sid>/approve")
def approve(sid: int):
    blocked = _guard()
    if blocked is not None:
        return blocked
    with _rw() as w:
        r = _slot_for_edit(w, sid)
        if not r["asset_file_id"]:
            raise q.ApiError(409, "this slot has no asset yet")
        w.execute("UPDATE social_slots SET status='approved', fb_attempts=0, ig_attempts=0, fb_status='', ig_status='', fb_error='', ig_error='', note='', updated_at=now() WHERE id=%s", (sid,))
    return jsonify(ok=True)


@bp.post("/api/social/slots/<int:sid>/skip")
def skip(sid: int):
    blocked = _guard()
    if blocked is not None:
        return blocked
    with _rw() as w:
        _slot_for_edit(w, sid)
        w.execute("UPDATE social_slots SET status='skipped', edited=true, updated_at=now() WHERE id=%s", (sid,))
    return jsonify(ok=True)


@bp.post("/api/social/slots/<int:sid>/unskip")
def unskip(sid: int):
    blocked = _guard()
    if blocked is not None:
        return blocked
    with _rw() as w:
        _slot_for_edit(w, sid)
        w.execute("UPDATE social_slots SET status='planned', edited=true, updated_at=now() WHERE id=%s AND status='skipped'", (sid,))
    return jsonify(ok=True)


@bp.post("/api/social/slots/<int:sid>/caption")
def set_caption(sid: int):
    blocked = _guard()
    if blocked is not None:
        return blocked
    cap = _body().get("caption")
    if not isinstance(cap, str) or len(cap) > 20000:
        raise q.ApiError(400, "caption must be text of up to 20,000 characters")
    with _rw() as w:
        r = _slot_for_edit(w, sid)
        if r["kind"] == "story":
            raise q.ApiError(409, "Stories carry no caption")
        w.execute("UPDATE social_slots SET caption=%s, caption_source='manual', edited=true, updated_at=now() WHERE id=%s", (cap.strip(), sid))
    return jsonify(ok=True)


@bp.post("/api/social/slots/<int:sid>/swap")
def swap(sid: int):
    """Replace the asset with the next best unused one of the right shape (same product first), with that ticket's caption. Marks the slot edited so the planner leaves it alone."""
    blocked = _guard()
    if blocked is not None:
        return blocked
    with _rw() as w:
        r = _slot_for_edit(w, sid)
        pick = sp.next_best(w, r)
        if pick is None:
            raise q.ApiError(409, "no unused asset of the right shape is left")
        cap, src = (pick["copies"][0] if pick["copies"] and r["kind"] != "story" else ("", ""))
        w.execute("UPDATE social_slots SET product=%s, asset_file_id=%s, asset_name=%s, asset_mime=%s, asset_width=%s, asset_height=%s, asset_assignment_id=%s, asset_nc_spend=%s, asset_nc_roas=%s, "
                  "caption=%s, caption_source=%s, status=CASE WHEN status='skipped' THEN 'skipped' ELSE 'planned' END, edited=true, note='', ig_container_id=NULL, "
                  "fb_attempts=0, ig_attempts=0, fb_status='', ig_status='', fb_error='', ig_error='', updated_at=now() WHERE id=%s",
                  (pick["product"], pick["file_id"], pick["name"], pick["mime"], pick["width"], pick["height"], pick["assignment_id"], pick["spend"], pick["roas"], cap, src, sid))
    return jsonify(ok=True, asset=pick["name"], product=pick["product"])


@bp.post("/api/social/approve")
def approve_range():
    """Approve every planned slot with an asset in a date range: {from, to, kind?, product?}. Returns how many."""
    blocked = _guard()
    if blocked is not None:
        return blocked
    b = _body()
    d1, d2 = _date(b.get("from"), "from"), _date(b.get("to"), "to")
    if d2 < d1:
        raise q.ApiError(400, "to must be on or after from")
    sql = "UPDATE social_slots SET status='approved', updated_at=now() WHERE status='planned' AND asset_file_id IS NOT NULL AND slot_date BETWEEN %s AND %s"
    args: list = [d1, d2]
    for k in ("kind", "product"):
        if b.get(k):
            sql += f" AND {k} = %s"
            args.append(b[k])
    with _rw() as w:
        n = w.execute(sql, args).rowcount
    return jsonify(approved=n)
