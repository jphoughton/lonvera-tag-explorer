"""Social planner: fill the organic social calendar (social_slots) from the posting pattern (social_slot_config).

    python -m etl.social_plan --days 90 [--start 2026-12-15] [--dry-run]

Only EMPTY future slots are filled: a slot that already holds an asset, or that a person edited, approved or skipped, is never touched. New slots are inserted as `planned`
(nothing is published until a person approves it and SOCIAL_PUBLISH_ENABLED is on).

Assets: the media files of Production tickets that asset_sync already copied into the Drive folder Lonvera - Assets (asset_sync_files; Drive is NOT re-scanned). Drive is asked only for the
pixel size of a file it has not measured before (cached in social_asset_dims). Shapes: feed = images (4:5 up to 1.91:1) and 1:1 / 4:5 videos; reel = 9:16 videos of 3 to 90 seconds;
story = 9:16 videos (up to 60 seconds) and 9:16 images.
Ranking: lifetime Upstack new-customer return (revenue / spend) of the ticket's launched Meta ads, only with >= $500 spend; unranked assets follow, newest ticket first.
Rotation: Vital Bull, Beef Liver and Boneflex take turns inside each kind, so they get the same number of slots. An asset is used in one slot only.
Caption (feed and reel only, never a Story): the ad's own primary text (ticket ad copy, else the Meta body of the ad's family). Vital Bull captions that name heart or kidney are skipped."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.rows import dict_row

from . import db
from .social_common import KINDS, PRODUCTS, PT, RANK_MIN_SPEND, caption_ok

DRIVE = "https://www.googleapis.com/drive/v3"
NINE_SIXTEEN = (0.50, 0.65)
FEED_VIDEO = (0.78, 1.02)
FEED_IMAGE = (0.75, 1.91)
STORY_VIDEO_MAX_MS = 60_000
REEL_VIDEO_RANGE_MS = (3_000, 90_000)


def shapes(mime: str, w, h, duration_ms) -> set[str]:
    """Which slot kinds a file can fill, from its type and pixel size. Unknown size = none."""
    if not w or not h:
        return set()
    r = w / h
    out: set[str] = set()
    video = (mime or "").startswith("video/")
    nine = NINE_SIXTEEN[0] <= r <= NINE_SIXTEEN[1]
    if video:
        if FEED_VIDEO[0] <= r <= FEED_VIDEO[1]:
            out.add("feed")
        if nine:
            if duration_ms is None or duration_ms <= STORY_VIDEO_MAX_MS:
                out.add("story")
            if duration_ms is None or REEL_VIDEO_RANGE_MS[0] <= duration_ms <= REEL_VIDEO_RANGE_MS[1]:
                out.add("reel")
    elif (mime or "").startswith("image/"):
        if FEED_IMAGE[0] <= r <= FEED_IMAGE[1]:
            out.add("feed")
        if nine:
            out.add("story")
    return out


# ---------------------------------------------------------------------------------------------------------------- candidates
CAND_SQL = """
SELECT DISTINCT ON (f.dest_file_id) f.dest_file_id AS file_id, f.source_name AS name, f.mime, f.assignment_id, a.product, a.launched_ad_ids, a.ad_copy
FROM asset_sync_files f JOIN creative_priorities_assignments a ON a.id = f.assignment_id
WHERE f.status IN ('synced','duplicate') AND COALESCE(f.dest_file_id,'') <> '' AND a.product = ANY(%s)
  AND (f.mime LIKE 'image/%%' OR f.mime LIKE 'video/%%')
ORDER BY f.dest_file_id, (jsonb_array_length(a.launched_ad_ids) > 0) DESC, f.assignment_id DESC"""
RANK_SQL = """
SELECT a.id AS assignment_id, sum(l.spend) AS spend, sum(l.conv_value) AS rev
FROM creative_priorities_assignments a
CROSS JOIN LATERAL jsonb_array_elements_text(a.launched_ad_ids) AS x(ad_id)
JOIN meta_ad_lifetime_upstack_nc l ON l.ad_id = x.ad_id
WHERE a.id = ANY(%s) GROUP BY a.id"""
BODY_SQL = """
SELECT a.id AS assignment_id, fc.meta_body, l.spend
FROM creative_priorities_assignments a
CROSS JOIN LATERAL jsonb_array_elements_text(a.launched_ad_ids) AS x(ad_id)
JOIN meta_ads m ON m.ad_id = x.ad_id
LEFT JOIN meta_family_map fm ON fm.meta_family_key = m.meta_family_key
JOIN family_content fc ON fc.family_key = COALESCE(fm.tracker_family_key, m.meta_family_key)
LEFT JOIN meta_ad_lifetime_upstack_nc l ON l.ad_id = x.ad_id
WHERE a.id = ANY(%s) AND COALESCE(fc.meta_body,'') <> ''
ORDER BY a.id, l.spend DESC NULLS LAST"""


def read_dims(conn, ids: list[str]) -> dict[str, dict]:
    rows = conn.execute("SELECT drive_file_id, width, height, duration_ms FROM social_asset_dims WHERE drive_file_id = ANY(%s)", (ids,)).fetchall()
    return {r["drive_file_id"]: r for r in rows}


def fetch_dims(session, file_id: str) -> dict:
    """Pixel size and length of one Drive file (files.get). Errors read as unknown size (stored, not retried)."""
    fields = "id,name,mimeType,size,videoMediaMetadata(width,height,durationMillis),imageMediaMetadata(width,height,rotation)"
    try:
        r = session.get(f"{DRIVE}/files/{file_id}", params={"fields": fields, "supportsAllDrives": "true"}, timeout=60)
        if r.status_code != 200:
            return {"drive_file_id": file_id, "width": None, "height": None, "duration_ms": None, "mime": "", "size_bytes": None, "name": ""}
        j = r.json()
    except Exception:                                                                    # noqa: BLE001
        return {"drive_file_id": file_id, "width": None, "height": None, "duration_ms": None, "mime": "", "size_bytes": None, "name": ""}
    v, im = j.get("videoMediaMetadata") or {}, j.get("imageMediaMetadata") or {}
    w, h = v.get("width") or im.get("width"), v.get("height") or im.get("height")
    if im and int(im.get("rotation") or 0) % 2 == 1:
        w, h = h, w
    return {"drive_file_id": file_id, "width": w, "height": h, "duration_ms": int(v["durationMillis"]) if v.get("durationMillis") else None,
            "mime": j.get("mimeType") or "", "size_bytes": int(j["size"]) if j.get("size") else None, "name": j.get("name") or ""}


def load_candidates(conn, session_factory, dry_run: bool, log=db.log) -> tuple[list[dict], dict]:
    """Every usable ticket asset with its shape, return and captions. session_factory None = cache only (no Drive call; files never measured are left out)."""
    rows = conn.execute(CAND_SQL, (list(PRODUCTS),)).fetchall()
    ids = [r["file_id"] for r in rows]
    dims = read_dims(conn, ids)
    missing = [i for i in ids if i not in dims] if session_factory is not None else []
    if missing:
        log(f"  social_plan: reading the pixel size of {len(missing)} Drive files (the rest are cached)")
        sess = session_factory()
        with ThreadPoolExecutor(max_workers=8) as ex:
            got = list(ex.map(lambda i: fetch_dims(sess, i), missing))
        for g in got:
            dims[g["drive_file_id"]] = g
        if not dry_run:
            for g in got:
                conn.execute("INSERT INTO social_asset_dims (drive_file_id, width, height, duration_ms, mime, size_bytes, name) VALUES (%(drive_file_id)s,%(width)s,%(height)s,%(duration_ms)s,%(mime)s,%(size_bytes)s,%(name)s) "
                             "ON CONFLICT (drive_file_id) DO NOTHING", g)
            conn.commit()
    aids = sorted({r["assignment_id"] for r in rows})
    rank = {r["assignment_id"]: r for r in conn.execute(RANK_SQL, (aids,)).fetchall()}
    bodies: dict[int, list[str]] = {}
    for r in conn.execute(BODY_SQL, (aids,)).fetchall():
        bodies.setdefault(r["assignment_id"], []).append(r["meta_body"])
    out = []
    for r in rows:
        d = dims.get(r["file_id"]) or {}
        mime = r["mime"] or d.get("mime") or ""
        ks = shapes(mime, d.get("width"), d.get("height"), d.get("duration_ms"))
        rk = rank.get(r["assignment_id"])
        spend = float(rk["spend"]) if rk and rk["spend"] is not None else None
        roas = round(float(rk["rev"] or 0) / spend, 3) if spend and spend >= RANK_MIN_SPEND else None
        out.append({"file_id": r["file_id"], "name": r["name"] or d.get("name") or "", "mime": mime, "assignment_id": r["assignment_id"], "product": r["product"],
                    "width": d.get("width"), "height": d.get("height"), "kinds": ks, "spend": spend, "roas": roas,
                    "copies": captions_for(r["ad_copy"], bodies.get(r["assignment_id"], []), r["product"])})
    stats = {"candidates": len(out), "sized": sum(1 for c in out if c["width"]), "ranked": sum(1 for c in out if c["roas"] is not None)}
    return out, stats


def captions_for(ad_copy, bodies: list[str], product: str) -> list[tuple[str, str]]:
    """Usable captions of one ticket in preference order: (text, source). Ticket ad copy first, then the Meta body of its ads' families."""
    out: list[tuple[str, str]] = []
    ac = ad_copy if isinstance(ad_copy, dict) else (json.loads(ad_copy) if isinstance(ad_copy, str) and ad_copy else {})
    for v in ac.values():
        for t in (v or {}).get("primary_texts") or []:
            if isinstance(t, str) and caption_ok(t, product):
                out.append((t.strip(), "ticket_ad_copy"))
    for t in bodies:
        if caption_ok(t, product):
            out.append((t.strip(), "family_content"))
    return out


def sort_pool(cands: list[dict]) -> list[dict]:
    """Ranked first by return (best first, then spend), then never-run assets, newest ticket first, then name (a stable order)."""
    return sorted(cands, key=lambda c: (c["roas"] is None, -(c["roas"] or 0), -(c["spend"] or 0), -c["assignment_id"], c["name"], c["file_id"]))


# ---------------------------------------------------------------------------------------------------------------- planning
def pattern(conn) -> dict[str, list[dt.time]]:
    out: dict[str, list[dt.time]] = {k: [] for k in KINDS}
    for r in conn.execute("SELECT kind, local_time FROM social_slot_config WHERE active ORDER BY local_time").fetchall():
        out[r["kind"]].append(r["local_time"])
    return out


def plan(cands: list[dict], pat: dict[str, list[dt.time]], days: list[dt.date], existing: dict, used: set[str]) -> list[dict]:
    """Pure: the slots to write. `existing` = {(date, time, kind): row} of slots already in the table; `used` = asset ids already placed.
    A slot that exists with an asset (or edited / not planned) is left alone and appears in no output row."""
    pools = {k: {p: [c for c in sort_pool(cands) if c["product"] == p and k in c["kinds"] and c["file_id"] not in used] for p in PRODUCTS} for k in KINDS}
    taken = set(used)
    counters = {k: 0 for k in KINDS}
    out = []
    for day in days:
        for kind in KINDS:
            for t in pat.get(kind, []):
                n = counters[kind]
                counters[kind] += 1
                row = existing.get((day, t, kind))
                if row is not None and (row["asset_file_id"] or row["edited"] or row["status"] != "planned"):
                    continue
                pick = None
                for off in range(len(PRODUCTS)):                                           # the product whose turn it is, else the next one with supply
                    prod = PRODUCTS[(n + off) % len(PRODUCTS)]
                    pool = pools[kind][prod]
                    while pool and pool[0]["file_id"] in taken:
                        pool.pop(0)
                    if pool:
                        pick = pool.pop(0)
                        break
                slot = {"slot_date": day, "slot_time": t, "kind": kind, "exists": row is not None}
                if pick is None and row is not None:
                    continue                                                                # an empty slot that stays empty: nothing to write
                if pick is None:
                    slot.update(asset=None, caption="", caption_source="", note="No unused asset of the right shape was left for this slot.")
                else:
                    taken.add(pick["file_id"])
                    cap, src = ("", "")
                    if kind != "story" and pick["copies"]:
                        cap, src = pick["copies"][0]
                    slot.update(asset=pick, caption=cap, caption_source=src, note="" if kind == "story" or cap else "No usable caption for this asset.")
                out.append(slot)
    return out


def write(conn, slots: list[dict]) -> dict:
    ins = upd = 0
    for s in slots:
        a = s["asset"]
        vals = {"d": s["slot_date"], "t": s["slot_time"], "k": s["kind"], "prod": a["product"] if a else None, "fid": a["file_id"] if a else None, "name": a["name"] if a else "",
                "mime": a["mime"] if a else "", "w": a["width"] if a else None, "h": a["height"] if a else None, "aid": a["assignment_id"] if a else None,
                "sp": a["spend"] if a else None, "roas": a["roas"] if a else None, "cap": s["caption"], "src": s["caption_source"], "note": s["note"]}
        if s["exists"]:
            n = conn.execute("UPDATE social_slots SET product=%(prod)s, asset_file_id=%(fid)s, asset_name=%(name)s, asset_mime=%(mime)s, asset_width=%(w)s, asset_height=%(h)s, asset_assignment_id=%(aid)s, "
                             "asset_nc_spend=%(sp)s, asset_nc_roas=%(roas)s, caption=%(cap)s, caption_source=%(src)s, note=%(note)s, updated_at=now() "
                             "WHERE slot_date=%(d)s AND slot_time=%(t)s AND kind=%(k)s AND asset_file_id IS NULL AND NOT edited AND status='planned'", vals).rowcount
            upd += n
        else:
            n = conn.execute("INSERT INTO social_slots (slot_date, slot_time, kind, product, asset_file_id, asset_name, asset_mime, asset_width, asset_height, asset_assignment_id, asset_nc_spend, asset_nc_roas, caption, caption_source, note) "
                             "VALUES (%(d)s,%(t)s,%(k)s,%(prod)s,%(fid)s,%(name)s,%(mime)s,%(w)s,%(h)s,%(aid)s,%(sp)s,%(roas)s,%(cap)s,%(src)s,%(note)s) ON CONFLICT (slot_date, slot_time, kind) DO NOTHING", vals).rowcount
            ins += n
    conn.commit()
    return {"inserted": ins, "filled": upd}


def next_best(conn, slot: dict) -> dict | None:
    """The best unused asset for an existing slot (same kind; the slot's own product first, then the others in rotation order). Reads the dims cache only. None when nothing is left."""
    cands, _ = load_candidates(conn, None, True)
    used = {r["asset_file_id"] for r in conn.execute("SELECT asset_file_id FROM social_slots WHERE asset_file_id IS NOT NULL AND status <> 'skipped'").fetchall()}
    first = slot.get("product") if slot.get("product") in PRODUCTS else PRODUCTS[0]
    order = [first] + [p for p in PRODUCTS if p != first]
    pool = sort_pool([c for c in cands if slot["kind"] in c["kinds"] and c["file_id"] not in used])
    for prod in order:
        for c in pool:
            if c["product"] == prod:
                return c
    return None


def run(conn, days: int, start: dt.date | None = None, dry_run: bool = False, session_factory=None, log=db.log) -> dict:
    start = start or (dt.datetime.now(PT).date() + dt.timedelta(days=1))
    day_list = [start + dt.timedelta(days=i) for i in range(days)]
    if session_factory is None:
        from .social_common import drive_session as session_factory
    cands, st = load_candidates(conn, session_factory, dry_run, log)
    pat = pattern(conn)
    rows = conn.execute("SELECT slot_date, slot_time, kind, asset_file_id, edited, status FROM social_slots WHERE slot_date BETWEEN %s AND %s", (day_list[0], day_list[-1])).fetchall()
    existing = {(r["slot_date"], r["slot_time"], r["kind"]): r for r in rows}
    used = {r["asset_file_id"] for r in conn.execute("SELECT asset_file_id FROM social_slots WHERE asset_file_id IS NOT NULL AND status <> 'skipped'").fetchall()}
    slots = plan(cands, pat, day_list, existing, used)
    st.update(start=str(day_list[0]), end=str(day_list[-1]), slots_to_write=len(slots), with_asset=sum(1 for s in slots if s["asset"]), empty=sum(1 for s in slots if not s["asset"]),
              with_caption=sum(1 for s in slots if s["caption"]))
    for k in KINDS:
        st[f"{k}_slots"] = sum(1 for s in slots if s["kind"] == k)
        st[f"{k}_pool"] = sum(1 for c in cands if k in c["kinds"])
    if not dry_run:
        st.update(write(conn, slots))
    return st


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--start", help="first Pacific date to plan (default: tomorrow)")
    ap.add_argument("--dry-run", action="store_true", help="work out the plan and print counts; write nothing")
    a = ap.parse_args(argv)
    start = dt.date.fromisoformat(a.start) if a.start else None
    with db.JobRun("social_plan") as job, psycopg.connect(db.database_url(), row_factory=dict_row) as conn:
        st = run(conn, a.days, start, a.dry_run)
        job.stats = st
        job.rows_written = (st.get("inserted") or 0) + (st.get("filled") or 0)
        db.log(f"  {json.dumps(st, default=str)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                                                # noqa: BLE001
        db.log("social_plan FAILED:", db.scrub(e))
        sys.exit(1)
