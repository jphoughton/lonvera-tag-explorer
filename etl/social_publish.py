"""Social publisher: publish due, approved slots of social_slots to the Lonvera Facebook Page and its linked Instagram account.

    python -m etl.social_publish            # the `social` cron service runs this every 15 minutes

SAFE BY DEFAULT: unless the Railway variable SOCIAL_PUBLISH_ENABLED is on AND META_PAGE_TOKEN (a Page access token) is set, the job logs that and exits 0 WITHOUT any Meta call.
What counts as due: status approved, Pacific slot time reached, not older than 2 hours (older ones are marked failed: "missed the 2 hour window"). Each platform is tried at most
3 times per slot; a platform whose post id is stored is never posted again, so a retry cannot double-post. Instagram is checked against its 24 hour publishing quota first.
Media: Meta needs public URLs, so each file goes out as a short-lived signed link served by the web app (/social-media/<token>, one file, about 1 hour).
Instagram: image_url / video_url container, then media_publish (Reels and Stories use media_type REELS / STORIES; a feed VIDEO is published as a Reel that also shows in the feed).
Facebook: /photos and /videos for feed, /video_reels for Reels, /photo_stories and /video_stories for Stories."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

import psycopg
import requests
from psycopg.rows import dict_row

from . import db
from .social_common import PAGE_ID, PT, heartbeat_key, ig_caption, media_url, publish_enabled, token_present

GRAPH = "https://graph.facebook.com/v23.0"
RUPLOAD = "https://rupload.facebook.com/video-upload/v23.0"
MAX_ATTEMPTS = 3
LATE_LIMIT = dt.timedelta(hours=2)
POLL_EVERY_S = 10
POLL_MAX_S = 240
LOCK_KEY = 727_313_001


class GraphError(Exception):
    """A Meta answer that is not success. The text never holds the token."""


class Deferred(Exception):
    """Not an error: try this slot again at the next run (for example the Instagram 24 hour quota is used up)."""


class Graph:
    def __init__(self, token: str, http=None, sleep=time.sleep, hide=()):
        self._tok, self.http, self.sleep = token, http or requests, sleep
        self._hide = [t for t in (token, *hide) if t]

    def _clean(self, s) -> str:
        s = str(s)
        for t in self._hide:
            s = s.replace(t, "***")
        return db.scrub(s)[:500]

    def call(self, method: str, path: str, data: dict | None = None, params: dict | None = None, url: str | None = None, headers: dict | None = None) -> dict:
        h = {"Authorization": "Bearer " + self._tok}                       # in a header, never in a URL
        h.update(headers or {})
        try:
            r = self.http.request(method, url or f"{GRAPH}/{path}", data=data, params=params, headers=h, timeout=120)
        except requests.RequestException as e:
            raise GraphError("network: " + self._clean(e)) from None
        try:
            j = r.json()
        except ValueError:
            j = {}
        if r.status_code >= 400 or (isinstance(j, dict) and j.get("error")):
            e = (j.get("error") or {}) if isinstance(j, dict) else {}
            raise GraphError(self._clean(f"HTTP {r.status_code} {e.get('message') or j or r.text[:200]} (code {e.get('code')}, subcode {e.get('error_subcode')})"))
        return j if isinstance(j, dict) else {}


# ---------------------------------------------------------------------------------------------------------------- Facebook
def page_graph(g: Graph, page_id: str = PAGE_ID) -> Graph:
    """Facebook Page edges (videos, Reels, Stories, photos) need the Page's own token; META_PAGE_TOKEN holds the system user's token.
    The Page token is read once per run with that token, kept in memory only, never stored or logged. Instagram keeps the system user token."""
    tok = (g.call("GET", page_id, params={"fields": "access_token"}).get("access_token") or "").strip()
    if not tok:
        raise GraphError("Meta returned no Page token for the Page; the system user needs the Page assigned to it")
    return Graph(tok, http=g.http, sleep=g.sleep, hide=(g._tok,))


def facebook_publish(g: Graph, slot: dict, page_id: str = PAGE_ID) -> str:
    kind, video = slot["kind"], (slot["asset_mime"] or "").startswith("video/")
    url = media_url(slot["asset_file_id"])
    cap = slot["caption"] or ""
    if kind == "story":
        if not video:
            ph = g.call("POST", f"{page_id}/photos", data={"url": url, "published": "false"})["id"]
            r = g.call("POST", f"{page_id}/photo_stories", data={"photo_id": ph})
            return str(r.get("post_id") or r.get("id") or ph)
        return _fb_video_upload(g, page_id, "video_stories", url, {})
    if kind == "reel":
        return _fb_video_upload(g, page_id, "video_reels", url, {"description": cap, "video_state": "PUBLISHED"})
    if video:
        r = g.call("POST", f"{page_id}/videos", data={"file_url": url, "description": cap})
        return str(r["id"])
    r = g.call("POST", f"{page_id}/photos", data={"url": url, "caption": cap, "published": "true"})
    return str(r.get("post_id") or r["id"])


def _fb_video_upload(g: Graph, page_id: str, edge: str, url: str, finish: dict) -> str:
    """Reels and video Stories: start -> hand Meta the file URL -> finish. Returns the video id (the Reel / Story post)."""
    st = g.call("POST", f"{page_id}/{edge}", data={"upload_phase": "start"})
    vid, up = str(st["video_id"]), st.get("upload_url") or f"{RUPLOAD}/{st['video_id']}"
    g.call("POST", "", url=up, headers={"file_url": url})
    g.call("POST", f"{page_id}/{edge}", data={"upload_phase": "finish", "video_id": vid, **finish})
    return vid


# ---------------------------------------------------------------------------------------------------------------- Instagram
def ig_account(g: Graph, page_id: str = PAGE_ID) -> str:
    j = g.call("GET", page_id, params={"fields": "instagram_business_account"})
    iid = (j.get("instagram_business_account") or {}).get("id")
    if not iid:
        raise GraphError("the Facebook Page has no linked Instagram business account")
    return str(iid)


def ig_quota_ok(g: Graph, ig_id: str) -> bool:
    j = g.call("GET", f"{ig_id}/content_publishing_limit", params={"fields": "quota_usage,config"})
    row = (j.get("data") or [{}])[0]
    total = int((row.get("config") or {}).get("quota_total") or 0)
    return not total or int(row.get("quota_usage") or 0) < total


def ig_container(g: Graph, ig_id: str, slot: dict) -> str:
    kind, video = slot["kind"], (slot["asset_mime"] or "").startswith("video/")
    url = media_url(slot["asset_file_id"])
    d: dict = {}
    if kind == "story":
        d = {"media_type": "STORIES", ("video_url" if video else "image_url"): url}
    elif video:                                                           # feed videos and Reels are both Reels on Instagram; feed ones also show on the grid
        d = {"media_type": "REELS", "video_url": url, "caption": ig_caption(slot["caption"]), "share_to_feed": "true"}
    else:
        d = {"image_url": url, "caption": ig_caption(slot["caption"])}
    return str(g.call("POST", f"{ig_id}/media", data=d)["id"])


def ig_wait(g: Graph, container: str, sleep=time.sleep) -> bool:
    """True when FINISHED; False when still IN_PROGRESS after the polling budget (the container id is kept, the next run picks it up); GraphError on ERROR / EXPIRED."""
    waited = 0
    while True:
        s = g.call("GET", container, params={"fields": "status_code,status"})
        code = s.get("status_code")
        if code == "FINISHED":
            return True
        if code in ("ERROR", "EXPIRED"):
            raise GraphError(f"Instagram container {code}: {s.get('status') or ''}")
        if waited >= POLL_MAX_S:
            return False
        sleep(POLL_EVERY_S)
        waited += POLL_EVERY_S


def instagram_publish(g: Graph, slot: dict, ig_id: str, save_container, sleep=time.sleep) -> str | None:
    """The Instagram media id, or None when the container is still processing. save_container(id|None) stores the container id on the slot."""
    cid = slot.get("ig_container_id")
    if not cid:
        if not ig_quota_ok(g, ig_id):
            raise Deferred("Instagram's 24 hour publishing limit is used up")
        cid = ig_container(g, ig_id, slot)
        save_container(cid)
    try:
        ready = ig_wait(g, cid, sleep)
    except GraphError:
        save_container(None)
        raise
    if not ready:
        return None
    return str(g.call("POST", f"{ig_id}/media_publish", data={"creation_id": cid})["id"])


# ---------------------------------------------------------------------------------------------------------------- the job
def due_slots(conn, now: dt.datetime) -> tuple[list[dict], int]:
    """(slots to try now, count marked failed for missing the 2 hour window). now is a Pacific datetime."""
    cutoff = (now - LATE_LIMIT).replace(tzinfo=None)
    n = conn.execute("UPDATE social_slots SET status='failed', note='Missed the 2 hour window, not published.', updated_at=now() "
                     "WHERE status='approved' AND fb_status<>'done' AND ig_status<>'done' AND (slot_date + slot_time) < %s", (cutoff,)).rowcount
    rows = conn.execute("SELECT * FROM social_slots WHERE status='approved' AND (slot_date + slot_time) <= %s AND (slot_date + slot_time) >= %s "
                        "AND (fb_status <> 'done' OR ig_status <> 'done') ORDER BY slot_date, slot_time, id", (now.replace(tzinfo=None), cutoff)).fetchall()
    conn.commit()
    return rows, n


def _fail(conn, sid: int, platform: str, err: str, attempts: int):
    st = "failed" if attempts >= MAX_ATTEMPTS else ""
    conn.execute(f"UPDATE social_slots SET {platform}_attempts=%s, {platform}_error=%s, {platform}_status=%s, updated_at=now() WHERE id=%s", (attempts, err, st, sid))
    conn.commit()


def finish(conn, sid: int):
    r = conn.execute("SELECT fb_status, ig_status FROM social_slots WHERE id=%s", (sid,)).fetchone()
    if r["fb_status"] == "done" and r["ig_status"] == "done":
        conn.execute("UPDATE social_slots SET status='published', published_at=now(), note='', updated_at=now() WHERE id=%s", (sid,))
    elif "failed" in (r["fb_status"], r["ig_status"]) and "" not in (r["fb_status"], r["ig_status"]):
        bad = [n for n, s in (("Facebook", r["fb_status"]), ("Instagram", r["ig_status"])) if s == "failed"]
        conn.execute("UPDATE social_slots SET status='failed', note=%s, updated_at=now() WHERE id=%s", (f"{' and '.join(bad)} failed after {MAX_ATTEMPTS} tries.", sid))
    conn.commit()


def process(conn, g: Graph, slot: dict, ctx: dict, sleep=time.sleep) -> dict:
    out = {"fb": None, "ig": None}
    sid = slot["id"]
    if slot["fb_status"] != "done" and slot["fb_attempts"] < MAX_ATTEMPTS:
        try:
            if "fb_g" not in ctx:
                ctx["fb_g"] = page_graph(g)
            pid = facebook_publish(ctx["fb_g"], slot)
            conn.execute("UPDATE social_slots SET fb_post_id=%s, fb_status='done', fb_error='', updated_at=now() WHERE id=%s", (pid, sid))
            conn.commit()
            out["fb"] = "done"
        except GraphError as e:
            _fail(conn, sid, "fb", str(e), slot["fb_attempts"] + 1)
            out["fb"] = "error"
    if slot["ig_status"] != "done" and slot["ig_attempts"] < MAX_ATTEMPTS:
        try:
            if "ig_id" not in ctx:
                ctx["ig_id"] = ig_account(g)
            def save(cid):
                conn.execute("UPDATE social_slots SET ig_container_id=%s, updated_at=now() WHERE id=%s", (cid, sid))
                conn.commit()
            pid = instagram_publish(g, slot, ctx["ig_id"], save, sleep)
            if pid:
                conn.execute("UPDATE social_slots SET ig_post_id=%s, ig_status='done', ig_error='', updated_at=now() WHERE id=%s", (pid, sid))
                conn.commit()
                out["ig"] = "done"
            else:
                out["ig"] = "processing"
        except Deferred as e:
            conn.execute("UPDATE social_slots SET ig_error=%s, updated_at=now() WHERE id=%s", (str(e), sid))
            conn.commit()
            out["ig"] = "deferred"
        except GraphError as e:
            _fail(conn, sid, "ig", str(e), slot["ig_attempts"] + 1)
            out["ig"] = "error"
    finish(conn, sid)
    return out


def heartbeat(conn, enabled: bool, token: bool, **extra):
    db.set_meta(conn, heartbeat_key(), json.dumps({"enabled": enabled, "token_present": token, "at": dt.datetime.now(dt.timezone.utc).isoformat(), **extra}))
    conn.commit()


def run(conn, env=None, http=None, now: dt.datetime | None = None, sleep=time.sleep, log=db.log) -> dict:
    env = os.environ if env is None else env
    enabled, tok = publish_enabled(env), token_present(env)
    if not enabled or not tok:
        heartbeat(conn, enabled, tok, state="off")
        log(f"  social_publish: publishing is off (SOCIAL_PUBLISH_ENABLED {'on' if enabled else 'off'}, META_PAGE_TOKEN {'set' if tok else 'missing'}); no Meta call made")
        return {"enabled": enabled, "token_present": tok, "attempted": 0}
    now = now or dt.datetime.now(PT)
    got = conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (LOCK_KEY,)).fetchone()["ok"]
    if not got:
        log("  social_publish: another run is in progress")
        return {"enabled": True, "token_present": True, "attempted": 0, "busy": True}
    try:
        g = Graph(env["META_PAGE_TOKEN"].strip(), http=http, sleep=sleep)
        slots, missed = due_slots(conn, now)
        ctx: dict = {}
        res = {"enabled": True, "token_present": True, "attempted": len(slots), "missed": missed, "fb_done": 0, "ig_done": 0}
        for s in slots:
            o = process(conn, g, s, ctx, sleep)
            res["fb_done"] += o["fb"] == "done"
            res["ig_done"] += o["ig"] == "done"
        heartbeat(conn, True, True, state="on", attempted=len(slots), missed=missed)
        return res
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()


def main(argv=None):
    argparse.ArgumentParser().parse_args(argv)
    # no etl_runs row: this runs every 15 minutes, which would bury the nightly jobs. The heartbeat (app_meta social_publish_status) and the slots themselves are the record.
    with psycopg.connect(db.database_url(), row_factory=dict_row) as conn:
        db.log(f"  social_publish: {json.dumps(run(conn), default=str)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                                                # noqa: BLE001
        db.log("social_publish FAILED:", db.scrub(e))
        sys.exit(1)
