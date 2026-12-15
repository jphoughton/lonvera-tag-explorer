"""Social planner: fill the organic social calendar (social_slots) from the posting pattern (social_slot_config).

    python -m etl.social_plan --days 90 [--start 2026-12-15] [--dry-run] [--replan] [--refresh-launched]
    python -m etl.social_plan --days 90 --needs-captions out.json      # feed slots whose ad has no usable text, with the hook / transcript to write from
    python -m etl.social_plan --store-captions written.json            # {"<drive file id>": "caption", ...} into social_written_captions

Only EMPTY future slots are filled: a slot that already holds an asset, or that a person edited, approved or skipped, is never touched. New slots are inserted as `planned`
(nothing is published until a person approves it and SOCIAL_PUBLISH_ENABLED is on).

Assets: the media files of Production tickets that asset_sync already copied into the Drive folder Lonvera - Assets (asset_sync_files; Drive is NOT re-scanned). Drive is asked only for the
pixel size of a file it has not measured before (cached in social_asset_dims). Shapes: feed = images (4:5 up to 1.91:1) and 1:1 / 4:5 videos; reel = 9:16 videos of 3 to 90 seconds;
story = 9:16 videos (up to 60 seconds) and 9:16 images.
Pools: (1) ticket assets above and (2) media files of the Drive folder Launched Ads (social_launched_files) whose name matches a Meta ad name, so they carry that ad family's spend and return.
Ranking: lifetime Upstack new-customer return (revenue / spend) of the ad family. Tier 0 = ranked: spend >= $1,000 AND return >= 0.50x, best first. Tier 1 = untested (no family, or under $1,000 spend), newest
ticket first. Tier 2 = tested and weak (>= $1,000 spend, under 0.50x): used only after tiers 0 and 1 run out.
Never scheduled: dated or promo assets (sale, bumper, BFCM, Black Friday, Cyber, El Nino, holiday, Christmas, countdown, % off, "ends in", limited time, price points) judged on the file name, the ad name,
the hook and the ad text; files named Internal-* (mockups) unless ranked; a second variant of one concept (hook A / B ...) within 7 days of the first.
Rotation: Vital Bull, Beef Liver and Boneflex take turns inside each kind, so they get the same number of slots. An asset is used in one slot only.
Caption (feed and reel only, never a Story; the Graph API cannot attach one to a Story): a Reel gets its own WRITTEN caption (social_written_captions, one per use of the asset, so a repeat differs; the ad text stays on the slot
as reference); feed = the ad's own primary text (ticket ad copy, tracker primary text, else the Meta body of the ad's family), source ticket_ad_copy / family_content. When the ad has no
usable text, a caption written from its hook / transcript (social_written_captions), source `written`. Vital Bull captions that name heart or kidney are skipped."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.rows import dict_row

from . import db
from .social_common import CONCEPT_GAP_DAYS, KINDS, PRODUCTS, PT, RANK_MIN_ROAS, RANK_MIN_SPEND, caption_ok, concept_key, is_internal, is_promo, nk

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
LAUNCHED_ROOT = "1ccRQbskaoDnVwDqt26ELfpW3cFepvRWG"                                       # Drive folder Launched Ads
LAUNCHED_PRODUCTS = {"vita bull": "vita-bull", "beef liver": "beef-liver", "boneflex": "boneflex"}

CAND_SQL = """
SELECT DISTINCT ON (f.dest_file_id) f.dest_file_id AS file_id, f.source_name AS name, f.mime, f.md5, f.assignment_id, a.product, a.launched_ad_ids, a.ad_copy,
       a.concept_name, a.pain_point, a.story, a.cluster, a.icp, a.tracker_concept_ids
FROM asset_sync_files f JOIN creative_priorities_assignments a ON a.id = f.assignment_id
WHERE f.status IN ('synced','duplicate') AND COALESCE(f.dest_file_id,'') <> '' AND a.product = ANY(%s)
  AND (f.mime LIKE 'image/%%' OR f.mime LIKE 'video/%%')
ORDER BY f.dest_file_id, (jsonb_array_length(a.launched_ad_ids) > 0) DESC, f.assignment_id DESC"""
FAMILY_SQL = "SELECT meta_family_key AS fk, sum(spend) AS spend, sum(conv_value) AS rev FROM meta_ad_lifetime_upstack_nc GROUP BY meta_family_key"
TICKET_FAMILY_SQL = """
SELECT a.id AS assignment_id, m.meta_family_key AS fk
FROM creative_priorities_assignments a
CROSS JOIN LATERAL jsonb_array_elements_text(a.launched_ad_ids) AS x(ad_id)
JOIN meta_ads m ON m.ad_id = x.ad_id
WHERE a.id = ANY(%s) AND m.meta_family_key IS NOT NULL"""
ADS_SQL = "SELECT ad_name, meta_family_key AS fk FROM meta_ads WHERE ad_name IS NOT NULL"
CONTEXT_SQL = """
WITH k AS (SELECT m.meta_family_key AS fk, COALESCE(fm.tracker_family_key, m.meta_family_key) AS tk FROM (SELECT unnest(%s::text[]) AS meta_family_key) m
           LEFT JOIN meta_family_map fm ON fm.meta_family_key = m.meta_family_key)
SELECT k.fk, fc.meta_body, fc.transcript AS fc_transcript, tr.primary_text, tr.concept_name, tr.ad_family, tr.ad_description,
       (SELECT h.hook FROM ad_hooks h JOIN tracker_rows t ON t.id = h.tracker_row_id WHERE t.family_key = k.tk ORDER BY h.extracted_at DESC LIMIT 1) AS hook,
       (SELECT h.on_screen FROM ad_hooks h JOIN tracker_rows t ON t.id = h.tracker_row_id WHERE t.family_key = k.tk ORDER BY h.extracted_at DESC LIMIT 1) AS on_screen,
       (SELECT h.spoken FROM ad_hooks h JOIN tracker_rows t ON t.id = h.tracker_row_id WHERE t.family_key = k.tk ORDER BY h.extracted_at DESC LIMIT 1) AS spoken,
       (SELECT x.transcript FROM ad_transcript x WHERE x.family_key IN (k.fk, k.tk) LIMIT 1) AS transcript
FROM k
LEFT JOIN LATERAL (SELECT meta_body, transcript FROM family_content WHERE family_key IN (k.fk, k.tk) AND COALESCE(meta_body,'') <> '' ORDER BY (family_key = k.fk) DESC LIMIT 1) fc ON true
LEFT JOIN LATERAL (SELECT primary_text, concept_name, ad_family, ad_description FROM tracker_rows WHERE family_key = k.tk AND deleted_at IS NULL LIMIT 1) tr ON true"""


def list_launched(session) -> list[dict]:
    """Every media file under the Launched Ads folder with its product (from the top folder). Drive files.list, read only."""
    out, stack = [], [(LAUNCHED_ROOT, "")]
    while stack:
        folder, path = stack.pop()
        tok = None
        while True:
            params = {"q": f"'{folder}' in parents and trashed=false", "fields": "nextPageToken,files(id,name,mimeType,md5Checksum)", "pageSize": 1000,
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if tok:
                params["pageToken"] = tok
            r = session.get(f"{DRIVE}/files", params=params, timeout=60)
            r.raise_for_status()
            j = r.json()
            for x in j.get("files", []):
                if x["mimeType"].endswith("folder"):
                    stack.append((x["id"], path + "/" + x["name"]))
                else:
                    top = path.split("/")[1].strip().lower() if path.count("/") else ""
                    prod = LAUNCHED_PRODUCTS.get(top)
                    if prod and x["mimeType"].startswith(("image/", "video/")):
                        out.append({"drive_file_id": x["id"], "name": x["name"], "mime": x["mimeType"], "md5": x.get("md5Checksum") or "", "product": prod, "folder_path": path})
            tok = j.get("nextPageToken")
            if not tok:
                break
    return out


def refresh_launched(conn, session, log=db.log) -> int:
    rows = list_launched(session)
    for r in rows:
        conn.execute("INSERT INTO social_launched_files (drive_file_id, name, mime, md5, product, folder_path, listed_at) VALUES (%(drive_file_id)s,%(name)s,%(mime)s,%(md5)s,%(product)s,%(folder_path)s, now()) "
                     "ON CONFLICT (drive_file_id) DO UPDATE SET name=EXCLUDED.name, mime=EXCLUDED.mime, md5=EXCLUDED.md5, product=EXCLUDED.product, folder_path=EXCLUDED.folder_path, listed_at=now()", r)
    conn.execute("DELETE FROM social_launched_files WHERE listed_at < now() - interval '1 minute'")
    conn.commit()
    log(f"  social_plan: listed {len(rows)} Launched Ads files")
    return len(rows)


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


def load_candidates(conn, session_factory, dry_run: bool, log=db.log, refresh: bool = False) -> tuple[list[dict], dict]:
    """Every usable asset with its shape, tier, return and captions. session_factory None = cache only (no Drive call; files never measured are left out)."""
    trows = conn.execute(CAND_SQL, (list(PRODUCTS),)).fetchall()
    if session_factory is not None and (refresh or not conn.execute("SELECT 1 FROM social_launched_files LIMIT 1").fetchone()):
        refresh_launched(conn, session_factory(), log)
    lrows = conn.execute("SELECT drive_file_id AS file_id, name, mime, md5, product FROM social_launched_files").fetchall()
    fam = {r["fk"]: (float(r["spend"] or 0), float(r["rev"] or 0)) for r in conn.execute(FAMILY_SQL).fetchall()}
    by_ad: dict[str, set[str]] = {}
    for r in conn.execute(ADS_SQL).fetchall():
        by_ad.setdefault(nk(r["ad_name"]), set()).add(r["fk"])
    # launched files: the ad family whose ad name equals the file name (the one with the most spend when copies exist)
    lmatch: dict[str, str] = {}
    for r in lrows:
        key = nk(r["name"])
        fks = [f for f in by_ad.get(key, ()) if f in fam] if len(key) > 6 else []
        if fks:
            lmatch[r["file_id"]] = max(fks, key=lambda f: fam[f][0])
    ids = [r["file_id"] for r in trows] + list(lmatch)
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
    aids = sorted({r["assignment_id"] for r in trows})
    tfam: dict[int, set[str]] = {}
    for r in conn.execute(TICKET_FAMILY_SQL, (aids,)).fetchall():
        tfam.setdefault(r["assignment_id"], set()).add(r["fk"])
    fks = sorted({f for s in tfam.values() for f in s} | set(lmatch.values()))
    ctx = {r["fk"]: r for r in conn.execute(CONTEXT_SQL, (fks,)).fetchall()}
    written: dict[str, dict[int, str]] = {}
    for r in conn.execute("SELECT asset_file_id, variant, caption FROM social_written_captions").fetchall():
        written.setdefault(r["asset_file_id"], {})[r["variant"]] = r["caption"]
    launched_md5 = {r["md5"] for r in lrows if r["file_id"] in lmatch and r["md5"]}
    out, dropped = [], {"promo": 0, "internal": 0, "dup": 0}

    def build(file_id, name, mime, md5, product, src, aid, fkeys, extra):
        d = dims.get(file_id) or {}
        mime = mime or d.get("mime") or ""
        ks = shapes(mime, d.get("width"), d.get("height"), d.get("duration_ms"))
        best = max((f for f in fkeys if f in fam), key=lambda f: fam[f][0], default=None)
        spend, rev = (fam[best] if best else (None, None))
        has = spend is not None and spend >= RANK_MIN_SPEND
        roas = round(rev / spend, 3) if has else None
        tier = (0 if roas >= RANK_MIN_ROAS else 2) if has else 1
        c = ctx.get(best) or {}
        bodies = [t for t in ([c.get("meta_body")] + list(c.get("primary_text") or [])) if t]
        texts = [name, c.get("concept_name"), c.get("ad_family"), c.get("hook"), c.get("on_screen"), extra.get("concept_name"), *(extra.get("all_headlines") or [])]
        copies = captions_for(extra.get("ad_copy"), bodies, product)
        return {"file_id": file_id, "name": name, "mime": mime, "md5": md5, "assignment_id": aid, "product": product, "src": src, "family_key": best, "width": d.get("width"), "height": d.get("height"),
                "kinds": ks, "spend": spend if has else None, "roas": roas, "tier": tier, "concept": concept_key(name) if src == "ticket" else concept_key(best or name),
                "promo": is_promo(*texts, *[a for a in (list(extra.get("ad_names") or []))]), "copies": [x for x in copies if not is_promo(x[0])], "written": written.get(file_id, {}), "ad_texts": [x[0] for x in copies if not is_promo(x[0])][:2],
                "ctx": {"hook": c.get("hook") or "", "on_screen": c.get("on_screen") or "", "spoken": c.get("spoken") or "", "transcript": (c.get("transcript") or c.get("fc_transcript") or "")[:900],
                        "concept": extra.get("concept_name") or c.get("concept_name") or "", "pain": extra.get("pain_point") or "", "story": extra.get("story") or "", "icp": extra.get("icp") or "",
                        "headlines": extra.get("headlines") or []}}

    for r in lrows:
        if r["file_id"] not in lmatch:
            continue
        c = build(r["file_id"], r["name"], r["mime"], r["md5"], r["product"], "launched", None, [lmatch[r["file_id"]]], {})
        out.append(c)
    for r in trows:
        if r["md5"] and r["md5"] in launched_md5:
            dropped["dup"] += 1
            continue
        ac = r["ad_copy"] if isinstance(r["ad_copy"], dict) else (json.loads(r["ad_copy"]) if isinstance(r["ad_copy"], str) and r["ad_copy"] else {})
        hl = [h for v in ac.values() for h in ((v or {}).get("headlines") or []) if isinstance(h, str)][:4]
        out.append(build(r["file_id"], r["name"] or "", r["mime"], r["md5"], r["product"], "ticket", r["assignment_id"], tfam.get(r["assignment_id"], ()),
                         {"ad_copy": r["ad_copy"], "all_headlines": [h for v in ac.values() for h in ((v or {}).get("headlines") or []) if isinstance(h, str)], "concept_name": r["concept_name"], "pain_point": r["pain_point"], "story": r["story"], "icp": r["icp"], "headlines": hl}))
    keep = []
    for c in out:
        if c["promo"]:
            dropped["promo"] += 1
        elif is_internal(c["name"]) and c["tier"] != 0:
            dropped["internal"] += 1
        else:
            keep.append(c)
    stats = {"candidates": len(keep), "sized": sum(1 for c in keep if c["width"]), "ranked": sum(1 for c in keep if c["tier"] == 0), "weak": sum(1 for c in keep if c["tier"] == 2),
             "launched_pool": sum(1 for c in keep if c["src"] == "launched"), "dropped_promo": dropped["promo"], "dropped_internal": dropped["internal"], "dropped_duplicate_md5": dropped["dup"]}
    return keep, stats


def captions_for(ad_copy, bodies: list[str], product: str) -> list[tuple[str, str]]:
    """Usable captions of one ad in preference order: (text, source). Ticket ad copy first, then the ad's own Meta / tracker primary text."""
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
    """Tier 0 (ranked) best return first, then tier 1 (untested) newest ticket first, then tier 2 (weak) best first; a stable order."""
    def key(c):
        t = c["tier"]
        return (t, -(c["roas"] or 0) if t != 1 else 0, -(c["spend"] or 0) if t == 0 else 0, -(c["assignment_id"] or 0), c["name"], c["file_id"])
    return sorted(cands, key=key)


# ---------------------------------------------------------------------------------------------------------------- planning
def pattern(conn) -> dict[str, list[dt.time]]:
    out: dict[str, list[dt.time]] = {k: [] for k in KINDS}
    for r in conn.execute("SELECT kind, local_time FROM social_slot_config WHERE active ORDER BY local_time").fetchall():
        out[r["kind"]].append(r["local_time"])
    return out


REPEAT_AFTER_DAYS = 30                                                                   # a ranked winner may run again as a Reel this many days after its last use


def plan(cands: list[dict], pat: dict[str, list[dt.time]], days: list[dt.date], existing: dict, used: set[str], concept_days: dict[str, list[dt.date]] | None = None,
         asset_days: dict[str, list[dt.date]] | None = None) -> list[dict]:
    """Pure: the slots to write. `existing` = {(date, time, kind): row} of slots already in the table; `used` = asset ids already placed (with their dates in `asset_days`);
    `concept_days` = {concept: [dates]} of slots already placed. A slot that exists with an asset (or edited / not planned) is left alone and appears in no output row.
    Reels are planned first: ranked winners (best return first, products in turn), a ranked winner again once 30 days passed since its last use, then untested 9:16 video.
    Stories and feed posts take what is left, an asset once. A Reel caption is written (variant n = the n-th use of the asset); the ad's own text is kept as reference."""
    ordered = sort_pool(cands)
    pools = {k: {p: [c for c in ordered if c["product"] == p and k in c["kinds"]] for p in PRODUCTS} for k in KINDS}
    uses: dict[str, list[dt.date]] = {f: list((asset_days or {}).get(f, [])) for f in used}
    cdays = {k: list(v) for k, v in (concept_days or {}).items()}
    counters = {k: 0 for k in KINDS}
    out = []

    def concept_clear(c, day):
        return not (c["concept"] and any(abs((day - d).days) < CONCEPT_GAP_DAYS for d in cdays.get(c["concept"], ())))

    def choose(kind, prod, day):
        pool = pools[kind][prod]
        unused = [c for c in pool if c["file_id"] not in uses]
        for c in (x for x in unused if x["tier"] == 0):
            if concept_clear(c, day):
                return c
        if kind == "reel":
            for c in pool:                                                                  # a ranked winner again after 30 days (best return first)
                ds = uses.get(c["file_id"])
                if c["tier"] == 0 and ds and (day - max(ds)).days >= REPEAT_AFTER_DAYS and concept_clear(c, day):
                    return c
        for c in (x for x in unused if x["tier"] != 0):
            if concept_clear(c, day):
                return c
        return None

    for kind in ("reel", "feed", "story"):
        for day in days:
            for t in pat.get(kind, []):
                n = counters[kind]
                counters[kind] += 1
                row = existing.get((day, t, kind))
                if row is not None and (row["asset_file_id"] or row["edited"] or row["status"] != "planned"):
                    continue
                pick = None
                for off in range(len(PRODUCTS)):                                           # the product whose turn it is, else the next one with supply
                    pick = choose(kind, PRODUCTS[(n + off) % len(PRODUCTS)], day)
                    if pick:
                        break
                slot = {"slot_date": day, "slot_time": t, "kind": kind, "exists": row is not None, "ad_text": ""}
                if pick is None and row is not None:
                    continue                                                                # an empty slot that stays empty: nothing to write
                if pick is None:
                    slot.update(asset=None, caption="", caption_source="", note="No unused asset of the right shape was left for this slot.", variant=0)
                else:
                    uses.setdefault(pick["file_id"], []).append(day)
                    variant = len(uses[pick["file_id"]])
                    if pick["concept"]:
                        cdays.setdefault(pick["concept"], []).append(day)
                    cap, src = ("", "")
                    if kind == "reel":
                        w = (pick["written"] or {}).get(variant, "")
                        if w and caption_ok(w, pick["product"]):
                            cap, src = w, "written"
                        slot["ad_text"] = pick["ad_texts"][0] if pick.get("ad_texts") else ""
                    elif kind == "feed":
                        if pick["copies"]:
                            cap, src = pick["copies"][0]
                        elif (pick["written"] or {}).get(1) and caption_ok(pick["written"][1], pick["product"]):
                            cap, src = pick["written"][1], "written"
                        slot["ad_text"] = pick["ad_texts"][0] if pick.get("ad_texts") else ""
                    slot.update(asset=pick, caption=cap, caption_source=src, variant=variant, note="" if kind == "story" or cap else "No caption yet for this asset.")
                out.append(slot)
    return out


def write(conn, slots: list[dict]) -> dict:
    ins = upd = 0
    for s in slots:
        a = s["asset"]
        vals = {"d": s["slot_date"], "t": s["slot_time"], "k": s["kind"], "prod": a["product"] if a else None, "fid": a["file_id"] if a else None, "name": a["name"] if a else "",
                "mime": a["mime"] if a else "", "w": a["width"] if a else None, "h": a["height"] if a else None, "aid": a["assignment_id"] if a else None,
                "sp": a["spend"] if a else None, "roas": a["roas"] if a else None, "cap": s["caption"], "src": s["caption_source"], "note": s["note"],
                "asrc": a["src"] if a else "ticket", "adt": s.get("ad_text", ""), "fk": a["family_key"] if a else None, "ck": a["concept"] if a else ""}
        if s["exists"]:
            n = conn.execute("UPDATE social_slots SET product=%(prod)s, asset_file_id=%(fid)s, asset_name=%(name)s, asset_mime=%(mime)s, asset_width=%(w)s, asset_height=%(h)s, asset_assignment_id=%(aid)s, "
                             "asset_nc_spend=%(sp)s, asset_nc_roas=%(roas)s, caption=%(cap)s, caption_source=%(src)s, note=%(note)s, asset_source=%(asrc)s, asset_family_key=%(fk)s, concept_key=%(ck)s, ad_text=%(adt)s, updated_at=now() "
                             "WHERE slot_date=%(d)s AND slot_time=%(t)s AND kind=%(k)s AND asset_file_id IS NULL AND NOT edited AND status='planned'", vals).rowcount
            upd += n
        else:
            n = conn.execute("INSERT INTO social_slots (slot_date, slot_time, kind, product, asset_file_id, asset_name, asset_mime, asset_width, asset_height, asset_assignment_id, asset_nc_spend, asset_nc_roas, caption, caption_source, note, "
                             "asset_source, asset_family_key, concept_key, ad_text) "
                             "VALUES (%(d)s,%(t)s,%(k)s,%(prod)s,%(fid)s,%(name)s,%(mime)s,%(w)s,%(h)s,%(aid)s,%(sp)s,%(roas)s,%(cap)s,%(src)s,%(note)s,%(asrc)s,%(fk)s,%(ck)s,%(adt)s) ON CONFLICT (slot_date, slot_time, kind) DO NOTHING", vals).rowcount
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


def run(conn, days: int, start: dt.date | None = None, dry_run: bool = False, session_factory=None, log=db.log, replan: bool = False, refresh: bool = False) -> dict:
    start = start or (dt.datetime.now(PT).date() + dt.timedelta(days=1))
    day_list = [start + dt.timedelta(days=i) for i in range(days)]
    if session_factory is None:
        from .social_common import drive_session as session_factory
    cands, st = load_candidates(conn, session_factory, dry_run, log, refresh)
    pat = pattern(conn)
    rows = conn.execute("SELECT id, slot_date, slot_time, kind, asset_file_id, edited, status, fb_post_id, ig_post_id, fb_status, ig_status, concept_key FROM social_slots WHERE slot_date BETWEEN %s AND %s", (day_list[0], day_list[-1])).fetchall()
    redo = {r["id"] for r in rows if replan and r["status"] == "planned" and not r["edited"] and not r["fb_post_id"] and not r["ig_post_id"]}
    existing = {(r["slot_date"], r["slot_time"], r["kind"]): r for r in rows if r["id"] not in redo}
    adays: dict[str, list[dt.date]] = {}
    for r in conn.execute("SELECT id, asset_file_id, slot_date FROM social_slots WHERE asset_file_id IS NOT NULL AND status <> 'skipped'").fetchall():
        if r["id"] not in redo:
            adays.setdefault(r["asset_file_id"], []).append(r["slot_date"])
    used = set(adays)
    cdays: dict[str, list[dt.date]] = {}
    for r in conn.execute("SELECT id, slot_date, concept_key FROM social_slots WHERE concept_key <> '' AND status <> 'skipped'").fetchall():
        if r["id"] not in redo:
            cdays.setdefault(r["concept_key"], []).append(r["slot_date"])
    slots = plan(cands, pat, day_list, existing, used, cdays, adays)
    st.update(start=str(day_list[0]), end=str(day_list[-1]), slots_to_write=len(slots), with_asset=sum(1 for s in slots if s["asset"]), empty=sum(1 for s in slots if not s["asset"]),
              with_caption=sum(1 for s in slots if s["caption"]), replanned=len(redo))
    for k in KINDS:
        st[f"{k}_slots"] = sum(1 for s in slots if s["kind"] == k)
        st[f"{k}_pool"] = sum(1 for c in cands if k in c["kinds"])
    st["feed_without_caption"] = sum(1 for s in slots if s["kind"] != "story" and s["asset"] and not s["caption"])
    st["ranked_slots"] = sum(1 for s in slots if s["asset"] and s["asset"]["tier"] == 0)
    st["ranked_reels"] = sum(1 for s in slots if s["kind"] == "reel" and s["asset"] and s["asset"]["tier"] == 0)
    st["repeat_reels"] = sum(1 for s in slots if s["kind"] == "reel" and s.get("variant", 1) > 1)
    st["needs_captions"] = [{"key": f'{s["asset"]["file_id"]}:{s["variant"]}', "variant": s["variant"], "product": s["asset"]["product"], "name": s["asset"]["name"], "kind": s["kind"],
                             "ad_text": s["ad_text"], **s["asset"]["ctx"]} for s in slots if s["kind"] != "story" and s["asset"] and not s["caption"]]
    if not dry_run:
        if redo:
            conn.execute("DELETE FROM social_slots WHERE id = ANY(%s)", (sorted(redo),))
            for s in slots:
                s["exists"] = False
        st.update(write(conn, slots))
    return st


def store_captions(conn, items: dict[str, str]) -> int:
    """Validate and store written captions: not empty, no heart / kidney for Vital Bull, no promo, at most 3 hashtags, at most 5 lines."""
    prod = {r["file_id"]: r["product"] for r in conn.execute("SELECT drive_file_id AS file_id, product FROM social_launched_files").fetchall()}
    prod.update({r["file_id"]: r["product"] for r in conn.execute("SELECT dest_file_id AS file_id, a.product FROM asset_sync_files f JOIN creative_priorities_assignments a ON a.id = f.assignment_id WHERE COALESCE(dest_file_id,'') <> ''").fetchall()})
    n = 0
    for key, cap in items.items():
        fid, _, v = key.partition(":")
        variant = int(v or 1)
        cap = cap.strip()
        p = prod.get(fid)
        lines = [x for x in cap.splitlines() if x.strip()]
        if (not p or not caption_ok(cap, p) or is_promo(cap) or cap.count("#") > 3 or not 2 <= len(lines) <= 5 or "link in bio" not in cap.lower()):
            raise ValueError(f"caption for {key} is not allowed: {cap[:80]!r}")
        conn.execute("INSERT INTO social_written_captions (asset_file_id, variant, caption, product) VALUES (%s,%s,%s,%s) ON CONFLICT (asset_file_id, variant) DO UPDATE SET caption=EXCLUDED.caption, written_at=now()", (fid, variant, cap, p))
        n += 1
    conn.commit()
    return n


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--start", help="first Pacific date to plan (default: tomorrow)")
    ap.add_argument("--dry-run", action="store_true", help="work out the plan and print counts; write nothing")
    ap.add_argument("--replan", action="store_true", help="also re-pick slots that are still planned (not edited, approved, skipped or posted)")
    ap.add_argument("--refresh-launched", action="store_true", help="list the Launched Ads Drive folder again")
    ap.add_argument("--needs-captions", metavar="FILE", help="dry run; write the feed slots that still need a written caption to FILE")
    ap.add_argument("--store-captions", metavar="FILE", help="store {file id: caption} from FILE into social_written_captions and exit")
    a = ap.parse_args(argv)
    start = dt.date.fromisoformat(a.start) if a.start else None
    with db.JobRun("social_plan") as job, psycopg.connect(db.database_url(), row_factory=dict_row) as conn:
        if a.store_captions:
            n = store_captions(conn, json.load(open(a.store_captions)))
            job.stats = {"stored": n}
            db.log(f"  stored {n} written captions")
            return
        st = run(conn, a.days, start, a.dry_run or bool(a.needs_captions), replan=a.replan, refresh=a.refresh_launched)
        need = st.pop("needs_captions")
        if a.needs_captions:
            json.dump(need, open(a.needs_captions, "w"), indent=1)
        job.stats = st
        job.rows_written = (st.get("inserted") or 0) + (st.get("filled") or 0)
        db.log(f"  {json.dumps(st, default=str)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                                                                # noqa: BLE001
        db.log("social_plan FAILED:", db.scrub(e))
        sys.exit(1)
