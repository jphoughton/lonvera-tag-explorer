"""Organic social scheduler: shapes, caption rules, the signed media link, the planner (rotation, no reuse, edited slots untouched) and the publisher against a MOCKED Meta (no real call is ever made)."""
import datetime as dt
import json

import psycopg
import pytest
from psycopg.rows import dict_row

from etl import social_common as sc
from etl import social_plan as sp
from etl import social_publish as pub

D = dt.date(2026, 12, 15)
T9, T18, T8, T12, T20 = dt.time(9), dt.time(18), dt.time(8), dt.time(12, 30), dt.time(20)
PAT = {"feed": [T9, T18], "story": [T8, T12, T20], "reel": []}


# ------------------------------------------------------------------------------------------------------------ pure pieces
def test_shapes():
    assert sp.shapes("image/png", 1080, 1350, None) == {"feed"}                       # 4:5 image
    assert sp.shapes("image/png", 1080, 1920, None) == {"story"}                      # 9:16 image
    assert sp.shapes("video/mp4", 1080, 1080, 20000) == {"feed"}                      # 1:1 video
    assert sp.shapes("video/mp4", 1080, 1920, 30000) == {"story", "reel"}
    assert sp.shapes("video/mp4", 1080, 1920, 75000) == {"reel"}                      # too long for a Story
    assert sp.shapes("video/mp4", 1920, 1080, 20000) == set()                         # landscape video fits nothing
    assert sp.shapes("image/png", None, None, None) == set()


def test_caption_rules():
    assert sc.caption_ok("Real organ nutrition", "vita-bull")
    assert not sc.caption_ok("Includes beef Heart", "vita-bull") and not sc.caption_ok("kidney support", "vita-bull")
    assert sc.caption_ok("Heart health is not a Beef Liver rule", "beef-liver")      # the organ rule is Vital Bull's
    assert not sc.caption_ok("  ", "boneflex")
    long = ("Paragraph one. " * 40 + "\n\n") * 5
    cut = sc.ig_caption(long)
    assert len(cut) <= 2200 and not cut.endswith(" ")
    assert sc.ig_caption("short") == "short"


def test_signed_media_link():
    sec = b"k"
    t = sc.sign_media("1AbCdEfGhIjKlMn", now=1000, secret=sec)
    assert sc.verify_media(t, now=1100, secret=sec) == "1AbCdEfGhIjKlMn"
    assert sc.verify_media(t, now=1000 + 3601, secret=sec) is None                    # expired
    assert sc.verify_media(t, now=1100, secret=b"other") is None                      # wrong key
    body, sig = t.split(".")
    assert sc.verify_media(body + "." + sig[:-2] + "AA", now=1100, secret=sec) is None
    assert sc.verify_media("garbage", now=1100, secret=sec) is None


def test_switches():
    assert not sc.publish_enabled({}) and sc.publish_enabled({"SOCIAL_PUBLISH_ENABLED": "1"})
    assert not sc.token_present({"META_PAGE_TOKEN": " "}) and sc.token_present({"META_PAGE_TOKEN": "x"})


def cand(i, product, kinds, roas=None, copies=(), mime="image/png", concept=None, tier=None, written=None):
    t = tier if tier is not None else (0 if roas else 1)
    return {"file_id": f"F{i:09d}xx", "name": f"a{i}", "mime": mime, "assignment_id": i, "product": product, "width": 1, "height": 1, "kinds": set(kinds), "spend": 2900 if roas else None,
            "roas": roas, "copies": list(copies), "tier": t, "concept": concept if concept is not None else f"c{i}", "written": written or {}, "ad_texts": [x[0] for x in copies][:2], "src": "ticket", "family_key": None, "promo": False,
            "ctx": {}}


def test_plan_rotates_ranks_and_never_reuses():
    cands = []
    for p, base in (("vita-bull", 0), ("beef-liver", 100), ("boneflex", 200)):
        cands += [cand(base + i, p, {"feed"}, roas=(2.0 - i * 0.1 if i < 3 else None), copies=[("cap " + p, "ticket_ad_copy")]) for i in range(12)]
        cands += [cand(base + 50 + i, p, {"story"}, mime="video/mp4") for i in range(12)]
    days = [D + dt.timedelta(days=i) for i in range(6)]
    out = sp.plan(cands, PAT, days, {}, set())
    assert len(out) == 6 * 5
    assert len({s["asset"]["file_id"] for s in out}) == 30                           # no asset twice
    feed = [s for s in out if s["kind"] == "feed"]
    assert {p: sum(1 for s in feed if s["asset"]["product"] == p) for p in sc.PRODUCTS} == {"vita-bull": 4, "beef-liver": 4, "boneflex": 4}
    first_vb = next(s for s in feed if s["asset"]["product"] == "vita-bull")
    assert first_vb["asset"]["roas"] == 2.0                                          # the best-ranked one goes first
    assert all(s["caption"] == "" for s in out if s["kind"] == "story")              # Stories never carry a caption
    assert all(s["caption"] for s in feed)


def test_plan_falls_back_when_a_product_runs_dry_and_reports_empty():
    cands = [cand(i, "boneflex", {"feed"}, copies=[("c", "ticket_ad_copy")]) for i in range(3)]
    out = sp.plan(cands, {"feed": [T9, T18], "story": [], "reel": []}, [D, D + dt.timedelta(days=1)], {}, set())
    assert [bool(s["asset"]) for s in out] == [True, True, True, False]
    assert "No unused asset" in out[-1]["note"]


def test_plan_leaves_edited_and_filled_slots_alone():
    cands = [cand(i, "boneflex", {"feed"}) for i in range(4)]
    ex = {(D, T9, "feed"): {"asset_file_id": "KEEP", "edited": False, "status": "planned"},
          (D, T18, "feed"): {"asset_file_id": None, "edited": True, "status": "planned"},
          (D + dt.timedelta(days=1), T9, "feed"): {"asset_file_id": None, "edited": False, "status": "skipped"},
          (D + dt.timedelta(days=1), T18, "feed"): {"asset_file_id": None, "edited": False, "status": "planned"}}
    out = sp.plan(cands, {"feed": [T9, T18], "story": [], "reel": []}, [D, D + dt.timedelta(days=1)], ex, {"KEEP"})
    assert [(s["slot_date"], s["slot_time"]) for s in out] == [(D + dt.timedelta(days=1), T18)] and out[0]["exists"]


def test_tiers_order_ranked_then_untested_then_weak():
    a, b, c, d = cand(1, "boneflex", {"feed"}, roas=0.8), cand(2, "boneflex", {"feed"}, roas=1.5), cand(3, "boneflex", {"feed"}), cand(4, "boneflex", {"feed"}, roas=0.3, tier=2)
    assert [x["file_id"] for x in sp.sort_pool([d, c, a, b])] == [b["file_id"], a["file_id"], c["file_id"], d["file_id"]]


def test_one_variant_of_a_concept_per_seven_days():
    cands = [cand(i, "boneflex", {"feed"}, roas=2.0 - i * 0.1, concept="same" if i < 4 else f"x{i}", copies=[("c", "ticket_ad_copy")]) for i in range(8)]
    out = sp.plan(cands, {"feed": [T9], "story": [], "reel": []}, [D + dt.timedelta(days=i) for i in range(9)], {}, set())
    same = sorted(s["slot_date"] for s in out if s["asset"] and s["asset"]["concept"] == "same")
    assert same and all((b - a).days >= 7 for a, b in zip(same, same[1:]))
    assert sum(1 for s in out if s['asset']) >= 6


def test_written_caption_is_used_and_marked_when_the_ad_has_none():
    out = sp.plan([cand(1, "beef-liver", {"feed"}, written={1: "I take this daily.\nLink in bio."})], {"feed": [T9], "story": [], "reel": []}, [D], {}, set())
    assert (out[0]["caption"], out[0]["caption_source"]) == ("I take this daily.\nLink in bio.", "written")
    out = sp.plan([cand(1, "beef-liver", {"feed"})], {"feed": [T9], "story": [], "reel": []}, [D], {}, set())
    assert out[0]["caption"] == "" and "caption" in out[0]["note"]


def test_promo_internal_and_concept_rules():
    from etl import social_common as c
    for t in ("Lonvera Bone Flex Ad 49 - Goodbye El Nino Sale Bumper", "Black Friday", "Cyber Monday", "Christmas gift", "40% off today", "Only $29 now", "Sale ends tonight", "limited time", "countdown"):
        assert c.is_promo(t), t
    for t in ("What ends the cycle of fatigue", "Liver for hair", "Real organ nutrition"):
        assert not c.is_promo(t), t
    assert c.is_internal("Internal-charcoal-review-square.jpg") and not c.is_internal("VB-07.mp4")
    assert c.concept_key("VB-07-HOOK3.mp4") == c.concept_key("VB-07-HOOK4.mp4") == "vb07"
    assert c.concept_key("Liver-150 - Copy 4 - BL-MERGE") == "liver150"
    assert c.concept_key("Bull-498-Hook2") == c.concept_key("bull-498-hook3")


def test_captions_skip_heart_and_kidney_for_vital_bull():
    ac = {"v1": {"primary_texts": ["Contains beef heart", "Liver and bone marrow"]}}
    got = sp.captions_for(ac, ["Kidney body", "Prostate body"], "vita-bull")
    assert got == [("Liver and bone marrow", "ticket_ad_copy"), ("Prostate body", "family_content")]


# ------------------------------------------------------------------------------------------------------------ database parts
@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.delenv("SOCIAL_MEDIA_BASE_URL", raising=False)


@pytest.fixture
def pgc(dburl):
    c = psycopg.connect(dburl, row_factory=dict_row)
    c.execute("TRUNCATE social_slots RESTART IDENTITY")
    c.commit()
    yield c
    c.close()


def add_slot(c, when, kind="feed", status="approved", mime="image/png", fid="FILE00000001", **kw):
    r = c.execute("INSERT INTO social_slots (slot_date, slot_time, kind, product, asset_file_id, asset_mime, caption, status) VALUES (%s,%s,%s,'boneflex',%s,%s,'Hello',%s) RETURNING id",
                  (when.date(), when.time(), kind, fid, mime, status)).fetchone()
    c.commit()
    return r["id"]


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._b, self.text = status, body if body is not None else {}, json.dumps(body or {})

    def json(self):
        return self._b


class FakeHttp:
    """Records every request; `script` maps (METHOD, path-suffix) -> a list of responses or a function."""

    def __init__(self, script=None):
        self.calls, self.script = [], script or {}

    def request(self, method, url, data=None, params=None, headers=None, timeout=None):
        self.calls.append({"method": method, "url": url, "data": data, "params": params, "headers": headers})
        for (m, suffix), resp in self.script.items():
            if m == method and url.split("?")[0].endswith(suffix):
                if isinstance(resp, list):
                    return resp.pop(0) if len(resp) > 1 else resp[0]
                return resp
        return Resp(200, {"id": "X1"})


ENV = {"SOCIAL_PUBLISH_ENABLED": "1", "META_PAGE_TOKEN": "TOKEN-SECRET-VALUE", "SECRET_KEY": "s"}
NOW = dt.datetime(2026, 12, 15, 9, 5, tzinfo=sc.PT)


def ig_script(extra=None):
    s = {("GET", "161085663758792"): Resp(200, {"instagram_business_account": {"id": "IG9"}, "access_token": "PAGE-TOKEN-VALUE"}),
         ("GET", "IG9/content_publishing_limit"): Resp(200, {"data": [{"quota_usage": 1, "config": {"quota_total": 50}}]}),
         ("POST", "IG9/media"): Resp(200, {"id": "CONT1"}), ("GET", "CONT1"): Resp(200, {"status_code": "FINISHED"}),
         ("POST", "IG9/media_publish"): Resp(200, {"id": "IGPOST"}), ("POST", "161085663758792/photos"): Resp(200, {"id": "P1", "post_id": "PG_P1"})}
    s.update(extra or {})
    return s


def test_publisher_is_off_without_switch_or_token_and_makes_no_call(pgc):
    add_slot(pgc, NOW.replace(minute=0))
    for env in ({}, {"SOCIAL_PUBLISH_ENABLED": "1"}, {"META_PAGE_TOKEN": "x"}):
        http = FakeHttp()
        r = pub.run(pgc, env=env, http=http, now=NOW)
        assert r["attempted"] == 0 and http.calls == []
    hb = json.loads(pgc.execute("SELECT value FROM app_meta WHERE key='social_publish_status'").fetchone()["value"])
    assert hb["token_present"] is True and hb["enabled"] is False
    assert pgc.execute("SELECT status FROM social_slots").fetchone()["status"] == "approved"


def test_publishes_feed_image_to_both_and_never_twice(pgc):
    sid = add_slot(pgc, NOW.replace(minute=0))
    http = FakeHttp(ig_script())
    r = pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    assert r["fb_done"] == 1 and r["ig_done"] == 1
    s = pgc.execute("SELECT * FROM social_slots WHERE id=%s", (sid,)).fetchone()
    assert (s["status"], s["fb_post_id"], s["ig_post_id"]) == ("published", "PG_P1", "IGPOST")
    n = len(http.calls)
    pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    assert len(http.calls) == n                                                       # a published slot is never touched again
    fb = [c for c in http.calls if c["url"].endswith("161085663758792/photos")][0]
    assert fb["data"]["url"].startswith("https://web-production-358da.up.railway.app/social-media/") and fb["data"]["caption"] == "Hello"
    assert all("TOKEN-SECRET-VALUE" not in c["url"] for c in http.calls)              # the token only travels in a header
    assert http.calls[0]["headers"]["Authorization"] == "Bearer TOKEN-SECRET-VALUE"


def test_instagram_media_types(pgc):
    add_slot(pgc, NOW.replace(minute=0), kind="story", mime="video/mp4", fid="FILE00000002")
    add_slot(pgc, NOW.replace(minute=1), kind="feed", mime="video/mp4", fid="FILE00000003")
    add_slot(pgc, NOW.replace(minute=2), kind="story", mime="image/png", fid="FILE00000004")
    http = FakeHttp(ig_script({("POST", "161085663758792/video_stories"): Resp(200, {"video_id": "V1", "upload_url": "https://rupload.example/up"}),
                               ("POST", "https://rupload.example/up"): Resp(200, {"success": True}), ("POST", "161085663758792/videos"): Resp(200, {"id": "VID"}),
                               ("POST", "161085663758792/photo_stories"): Resp(200, {"post_id": "ST1"})}))
    pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    created = [c["data"] for c in http.calls if c["url"].endswith("IG9/media")]
    assert [d["media_type"] for d in created] == ["STORIES", "REELS", "STORIES"]
    assert "video_url" in created[0] and "image_url" in created[2] and "caption" not in created[0] and created[1]["share_to_feed"] == "true"
    assert any(c["url"].endswith("161085663758792/video_stories") for c in http.calls) and any(c["url"].endswith("photo_stories") for c in http.calls)
    assert pgc.execute("SELECT count(*) AS n FROM social_slots WHERE status='published'").fetchone()["n"] == 3


def test_three_tries_then_failed_and_one_platform_failure_does_not_repost_the_other(pgc):
    sid = add_slot(pgc, NOW.replace(minute=0))
    bad = Resp(400, {"error": {"message": "nope TOKEN-SECRET-VALUE", "code": 100}})
    for _ in range(3):
        http = FakeHttp(ig_script({("POST", "IG9/media"): bad}))
        pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    s = pgc.execute("SELECT * FROM social_slots WHERE id=%s", (sid,)).fetchone()
    assert (s["fb_status"], s["ig_status"], s["ig_attempts"], s["status"]) == ("done", "failed", 3, "failed")
    assert s["fb_attempts"] == 0 and "TOKEN-SECRET-VALUE" not in s["ig_error"] and "Instagram failed" in s["note"]
    assert sum(1 for c in http.calls if c["url"].endswith("/photos")) == 0            # run 2 and 3 did not post to Facebook again


def test_late_slots_fail_and_recent_ones_catch_up(pgc):
    old = add_slot(pgc, NOW - dt.timedelta(hours=3), fid="FILE00000005")
    late = add_slot(pgc, NOW - dt.timedelta(minutes=100), fid="FILE00000006")
    future = add_slot(pgc, NOW + dt.timedelta(hours=1), fid="FILE00000007")
    pub.run(pgc, env=ENV, http=FakeHttp(ig_script()), now=NOW, sleep=lambda s: None)
    st = {r["id"]: r["status"] for r in pgc.execute("SELECT id, status FROM social_slots").fetchall()}
    assert (st[old], st[late], st[future]) == ("failed", "published", "approved")


def test_instagram_daily_limit_defers_without_burning_an_attempt(pgc):
    sid = add_slot(pgc, NOW.replace(minute=0))
    http = FakeHttp(ig_script({("GET", "IG9/content_publishing_limit"): Resp(200, {"data": [{"quota_usage": 50, "config": {"quota_total": 50}}]})}))
    pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    s = pgc.execute("SELECT * FROM social_slots WHERE id=%s", (sid,)).fetchone()
    assert (s["fb_status"], s["ig_status"], s["ig_attempts"], s["status"]) == ("done", "", 0, "approved")
    assert not any(c["url"].endswith("IG9/media") for c in http.calls)


def test_planner_writes_only_empty_slots(pgc, monkeypatch):
    pgc.execute("TRUNCATE social_launched_files, social_written_captions")
    pgc.execute("DELETE FROM social_slot_config")
    pgc.execute("INSERT INTO social_slot_config (kind, local_time) VALUES ('feed','09:00'), ('story','08:00')")
    pgc.execute("INSERT INTO social_launched_files (drive_file_id, name, mime, product) VALUES ('NOMATCHFILE01', 'nothing.mp4', 'video/mp4', 'boneflex')")
    pgc.execute("TRUNCATE asset_sync_files, creative_priorities_assignments RESTART IDENTITY CASCADE")
    pgc.execute("INSERT INTO creative_priorities_assignments (concept_key, text_key, product, vendor, for_week, launched_ad_ids, ad_copy) VALUES ('c','t','boneflex','v','2026-12-14','[]', %s)",
                (json.dumps({"v": {"primary_texts": ["Hello caption"]}}),))
    for i, (mime, w, h_) in enumerate((("image/png", 1080, 1350), ("video/mp4", 1080, 1920), ("image/png", 1080, 1920))):
        pgc.execute("INSERT INTO asset_sync_files (assignment_id, url, source_key, source_name, mime, status, dest_file_id) VALUES (1,'u',%s,%s,%s,'synced',%s)", (f"s{i}", f"n{i}", mime, f"DRIVEFILE{i:03d}xx"))
        pgc.execute("INSERT INTO social_asset_dims (drive_file_id, width, height, duration_ms, mime) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", (f"DRIVEFILE{i:03d}xx", w, h_, 20000 if mime.startswith("video") else None, mime))
    pgc.commit()
    st = sp.run(pgc, 2, start=D, dry_run=False, session_factory=lambda: (_ for _ in ()).throw(AssertionError("Drive must not be read for cached files")))
    assert st["inserted"] == 4 and st["with_asset"] == 3 and st["empty"] == 1 and st["feed_slots"] == 2 and st["story_slots"] == 2
    rows = pgc.execute("SELECT kind, asset_file_id, caption FROM social_slots ORDER BY slot_date, kind").fetchall()
    assert all(r["caption"] == "" for r in rows if r["kind"] == "story")
    pgc.execute("UPDATE social_slots SET edited=true WHERE slot_date=%s AND kind='feed'", (D,))
    pgc.commit()
    again = sp.run(pgc, 2, start=D)
    assert again["inserted"] == 0 and again["filled"] == 0                           # nothing new to place, edited and filled slots untouched


def test_buy_get_offers_and_static_codes():
    from etl import social_common as c
    assert c.is_promo("Five-Month Stack (Buy 3 Get 2 Free)") and c.is_promo("B2G2 deal") and c.is_promo("Free shipping today")
    assert c.concept_key("VB-322-20 The 5-Month Iron-Commitment Stack A.png") == c.concept_key("VB-322-20 The 5-Month Iron-Commitment Stack C.png") == "vb32220"
    assert c.concept_key("Lonvera-BoneFlex-Static-8.4.1.jpeg") == c.concept_key("Lonvera-BoneFlex-Static-8.4.3.jpeg")
    assert c.concept_key("BF-S15-V1@2x.png") == "bfs15"


def test_store_captions_rejects_bad_text(pgc):
    pgc.execute("TRUNCATE social_launched_files, social_written_captions")
    pgc.execute("INSERT INTO social_launched_files (drive_file_id, name, mime, product) VALUES ('LAUNCHEDFILE1','x.png','image/png','vita-bull')")
    pgc.commit()
    assert sp.store_captions(pgc, {"LAUNCHEDFILE1": "I take it daily.\nLink in bio."}) == 1
    for bad in ("Includes beef heart. Link in bio.", "50% off today", "a #b #c #d #e", "1\n2\n3\n4\n5\n6"):
        with pytest.raises(ValueError):
            sp.store_captions(pgc, {"LAUNCHEDFILE1": bad})
    pgc.execute("TRUNCATE social_written_captions")
    pgc.commit()


PATR = {"reel": [T9, T18], "story": [T8, T12, T20], "feed": []}


def vid(i, product, roas=None, written=None, tier=None):
    return cand(i, product, {"reel", "story"}, roas=roas, mime="video/mp4", copies=[("Ad text " + str(i), "ticket_ad_copy")], written=written, tier=tier)


def test_reels_take_ranked_winners_first_best_first_and_stories_the_rest():
    c = [vid(i, "vita-bull", roas=3.0 - i * 0.1) for i in range(4)] + [vid(10 + i, "beef-liver", roas=2.0 - i * 0.1) for i in range(4)] + [vid(20 + i, "boneflex", roas=1.5 - i * 0.1) for i in range(4)]
    c += [vid(30 + i, p, tier=1) for i in range(6) for p in ("vita-bull", "beef-liver", "boneflex")]
    out = sp.plan(c, PATR, [D + dt.timedelta(days=i) for i in range(2)], {}, set())
    reels = [s for s in out if s["kind"] == "reel"]
    assert len(reels) == 4 and all(s["asset"]["tier"] == 0 for s in reels)
    assert [s["asset"]["product"] for s in reels[:3]] == ["vita-bull", "beef-liver", "boneflex"]
    assert reels[0]["asset"]["roas"] == 3.0 and reels[0]["ad_text"].startswith("Ad text")
    stories = [s for s in out if s["kind"] == "story"]
    assert stories and all(s["caption"] == "" for s in stories)


def test_a_winner_repeats_as_a_reel_only_after_30_days_with_its_own_caption():
    w = vid(1, "boneflex", roas=2.0, written={1: "First caption.\nLink in bio.", 2: "Second caption.\nLink in bio."})
    days = [D + dt.timedelta(days=i) for i in (0, 10, 29, 30, 31)]
    out = sp.plan([w], {"reel": [T9], "story": [], "feed": []}, days, {}, set())
    got = {s["slot_date"]: s for s in out if s["asset"]}
    assert sorted(got) == [D, D + dt.timedelta(days=30)]
    assert got[D]["caption"].startswith("First") and got[D + dt.timedelta(days=30)]["caption"].startswith("Second")
    assert got[D + dt.timedelta(days=30)]["variant"] == 2 and got[D]["caption_source"] == "written"


def test_reel_without_a_written_caption_is_reported_and_untested_fills_after_winners():
    c = [vid(1, "boneflex", roas=2.0), vid(2, "boneflex", tier=1)]
    out = sp.plan(c, {"reel": [T9], "story": [], "feed": []}, [D, D + dt.timedelta(days=1), D + dt.timedelta(days=2)], {}, set())
    assert [s["asset"]["tier"] for s in out if s["asset"]] == [0, 1] and all(s["caption"] == "" for s in out)


def test_story_never_reuses_an_asset():
    out = sp.plan([vid(1, "boneflex", roas=2.0)], {"reel": [], "story": [T8, T12], "feed": []}, [D, D + dt.timedelta(days=40)], {}, set())
    assert sum(1 for s in out if s["asset"]) == 1


def test_reel_goes_to_instagram_as_reels_and_facebook_video_reels(pgc):
    add_slot(pgc, NOW.replace(minute=0), kind="reel", mime="video/mp4", fid="FILE00000009")
    http = FakeHttp(ig_script({("POST", "161085663758792/video_reels"): Resp(200, {"video_id": "R1", "upload_url": "https://rupload.example/r"}),
                               ("POST", "https://rupload.example/r"): Resp(200, {"success": True})}))
    pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    d = [c["data"] for c in http.calls if c["url"].endswith("IG9/media")][0]
    assert d["media_type"] == "REELS" and d["share_to_feed"] == "true" and d["caption"] == "Hello"
    assert any(c["url"].endswith("161085663758792/video_reels") for c in http.calls)
    assert pgc.execute("SELECT status FROM social_slots").fetchone()["status"] == "published"


def test_facebook_uses_the_page_token_and_instagram_the_system_user_token(pgc):
    add_slot(pgc, NOW.replace(minute=0), kind="reel", mime="video/mp4", fid="FILE00000010")
    http = FakeHttp(ig_script({("POST", "161085663758792/video_reels"): Resp(200, {"video_id": "R2", "upload_url": "https://rupload.example/r2"}),
                               ("POST", "https://rupload.example/r2"): Resp(200, {"success": True})}))
    pub.run(pgc, env=ENV, http=http, now=NOW, sleep=lambda s: None)
    fb = [c for c in http.calls if "video_reels" in c["url"] or "rupload" in c["url"]]
    ig = [c for c in http.calls if "IG9/" in c["url"]]
    assert fb and all(c["headers"]["Authorization"] == "Bearer PAGE-TOKEN-VALUE" for c in fb)
    assert ig and all(c["headers"]["Authorization"] == "Bearer TOKEN-SECRET-VALUE" for c in ig)
    assert sum(1 for c in http.calls if (c["params"] or {}).get("fields") == "access_token") == 1      # fetched once per run
    assert all("PAGE-TOKEN-VALUE" not in c["url"] for c in http.calls)
    assert pgc.execute("SELECT status FROM social_slots").fetchone()["status"] == "published"


def test_facebook_errors_hide_both_tokens_and_a_missing_page_token_is_an_attempt(pgc):
    sid = add_slot(pgc, NOW.replace(minute=0), kind="reel", mime="video/mp4", fid="FILE00000011")
    bad = Resp(403, {"error": {"message": "no PAGE-TOKEN-VALUE TOKEN-SECRET-VALUE", "code": 200}})
    pub.run(pgc, env=ENV, http=FakeHttp(ig_script({("POST", "161085663758792/video_reels"): bad})), now=NOW, sleep=lambda s: None)
    s = pgc.execute("SELECT * FROM social_slots WHERE id=%s", (sid,)).fetchone()
    assert s["fb_attempts"] == 1 and "PAGE-TOKEN-VALUE" not in s["fb_error"] and "TOKEN-SECRET-VALUE" not in s["fb_error"]
    sid2 = add_slot(pgc, NOW.replace(minute=2), kind="reel", mime="video/mp4", fid="FILE00000012")
    pub.run(pgc, env=ENV, http=FakeHttp(ig_script({("GET", "161085663758792"): Resp(200, {"instagram_business_account": {"id": "IG9"}})})), now=NOW, sleep=lambda s: None)
    s2 = pgc.execute("SELECT * FROM social_slots WHERE id=%s", (sid2,)).fetchone()
    assert s2["fb_attempts"] == 1 and "no Page token" in s2["fb_error"] and s2["ig_status"] == "done"
