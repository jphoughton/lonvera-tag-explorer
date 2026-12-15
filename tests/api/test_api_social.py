"""/api/social/* and /social-media/<token>: the calendar reads and edits, the signed media link, sign-in gates. Nothing here calls Meta or Drive for real."""
import datetime as dt
import json

import pytest

from app import social as S
from etl import social_common as sc

D = "2026-12-20"


@pytest.fixture
def slots(pg, app):
    pg.execute("TRUNCATE social_slots, social_asset_dims RESTART IDENTITY")
    pg.execute("TRUNCATE asset_sync_files, creative_priorities_assignments RESTART IDENTITY CASCADE")
    rows = [(D, "09:00", "feed", "boneflex", "FILEAAAAAAAA1", "image/png", "Cap one", "planned"), (D, "18:00", "feed", "vita-bull", "FILEAAAAAAAA2", "image/png", "Cap two", "planned"),
            (D, "08:00", "story", "beef-liver", "FILEAAAAAAAA3", "video/mp4", "", "planned"), (D, "12:30", "story", None, None, "", "", "planned"),
            ("2026-12-21", "09:00", "feed", "boneflex", "FILEAAAAAAAA4", "image/png", "Old", "published")]
    for r in rows:
        pg.execute("INSERT INTO social_slots (slot_date, slot_time, kind, product, asset_file_id, asset_mime, caption, status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", r)
    pg.commit()


def ids(pg):
    return [r[0] for r in pg.execute("SELECT id FROM social_slots ORDER BY id").fetchall()]


def test_signed_in_only(anon, slots):
    assert anon.get("/api/social/slots").status_code == 401
    assert anon.get("/api/social/status").status_code == 401
    assert anon.post("/api/social/approve", json={"from": D, "to": D}).status_code == 401


def test_status_reports_off_until_the_service_says_otherwise(client, pg, slots):
    pg.execute("DELETE FROM app_meta WHERE key='social_publish_status'")
    pg.commit()
    j = client.get("/api/social/status").get_json()
    assert j["publishing_on"] is False and j["token_present"] is False and j["totals"]["slots"] == 5 and j["totals"]["published"] == 1
    pg.execute("INSERT INTO app_meta (key, value) VALUES ('social_publish_status', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (json.dumps({"enabled": True, "token_present": True, "at": "2026-12-15T10:00:00+00:00"}),))
    pg.commit()
    j = client.get("/api/social/status").get_json()
    assert j["publishing_on"] is True and j["token_present"] is True


def test_slots_list_filters_and_counts(client, slots):
    j = client.get(f"/api/social/slots?from={D}&to=2026-12-21").get_json()
    assert j["total"] == 5 and j["counts"]["kind"] == {"feed": 3, "story": 2} and j["counts"]["with_caption"] == 3
    assert j["counts"]["product"]["none"] == 1 and j["counts"]["product"]["boneflex"] == 2
    assert [s["slot_time"] for s in j["slots"][:2]] == ["08:00", "09:00"]
    k = client.get(f"/api/social/slots?from={D}&to=2026-12-21&kind=story&product=none").get_json()
    assert k["shown"] == 1 and k["total"] == 5
    assert client.get("/api/social/slots?from=bad").status_code == 400
    assert j["slots"][0]["thumb"].startswith("/api/social/thumb/") and j["slots"][0]["is_video"] is True


def test_edits_and_locks(client, pg, slots):
    a, b, story, empty, pub = ids(pg)
    assert client.post(f"/api/social/slots/{a}/approve").status_code == 200
    assert client.post(f"/api/social/slots/{empty}/approve").status_code == 409                    # no asset
    assert client.post(f"/api/social/slots/{a}/caption", json={"caption": " New text "}).status_code == 200
    assert client.post(f"/api/social/slots/{story}/caption", json={"caption": "x"}).status_code == 409
    assert client.post(f"/api/social/slots/{a}/caption", json={"caption": 5}).status_code == 400
    assert client.post(f"/api/social/slots/{b}/skip").status_code == 200
    assert client.post(f"/api/social/slots/{pub}/skip").status_code == 409                          # published: locked
    assert client.post("/api/social/slots/99999/approve").status_code == 404
    r = {x[0]: x[1:] for x in pg.execute("SELECT id, status, caption, caption_source, edited FROM social_slots").fetchall()}
    pg.rollback()
    assert r[a] == ("approved", "New text", "manual", True) and r[b][0] == "skipped" and r[b][3] is True
    assert client.post(f"/api/social/slots/{b}/unskip").status_code == 200


def test_approve_range(client, pg, slots):
    j = client.post("/api/social/approve", json={"from": D, "to": "2026-12-21", "kind": "feed"}).get_json()
    assert j["approved"] == 2                                                                      # the two planned feed slots with assets; the empty story slot and the published one stay
    assert client.post("/api/social/approve", json={"from": "x", "to": D}).status_code == 400
    assert client.post("/api/social/approve", json={"from": D, "to": "2026-12-01"}).status_code == 400


def test_swap_takes_next_unused_asset_of_the_right_shape(client, pg, slots):
    a = ids(pg)[0]
    pg.execute("INSERT INTO creative_priorities_assignments (concept_key, text_key, product, vendor, for_week, ad_copy) VALUES ('c','t','boneflex','v','2026-12-14', %s)", (json.dumps({"v": {"primary_texts": ["Swapped caption"]}}),))
    for fid, mime, w, h in (("FILEAAAAAAAA1", "image/png", 1080, 1350), ("NEWASSET00001", "image/png", 1080, 1350), ("NEWASSET00002", "image/png", 1080, 1920)):
        pg.execute("INSERT INTO asset_sync_files (assignment_id, url, source_key, source_name, mime, status, dest_file_id) VALUES (1,'u',%s,%s,%s,'synced',%s)", (fid + "s", "new.png", mime, fid))
        pg.execute("INSERT INTO social_asset_dims (drive_file_id, width, height, mime) VALUES (%s,%s,%s,%s)", (fid, w, h, mime))
    pg.commit()
    r = client.post(f"/api/social/slots/{a}/swap")
    assert r.status_code == 200
    row = pg.execute("SELECT asset_file_id, caption, caption_source, edited, status FROM social_slots WHERE id=%s", (a,)).fetchone()
    pg.rollback()
    assert row == ("NEWASSET00001", "Swapped caption", "ticket_ad_copy", True, "planned")        # a 9:16 image is not a feed shape; the current file is not offered again
    assert client.post(f"/api/social/slots/{a}/swap").status_code == 200                          # the file it left is free again, and it is the only other feed shape
    assert pg.execute("SELECT asset_file_id FROM social_slots WHERE id=%s", (a,)).fetchone()[0] == "FILEAAAAAAAA1"
    pg.rollback()
    pg.execute("UPDATE social_slots SET asset_file_id='NEWASSET00001' WHERE id=%s", (ids(pg)[1],))
    pg.commit()
    assert client.post(f"/api/social/slots/{a}/swap").status_code == 409                          # both feed-shaped files are now in use


def test_media_route_is_public_signed_and_streams_with_range(app, anon, monkeypatch):
    class Up:
        def __init__(self, status=206):
            self.status_code = status
            self.headers = {"Content-Type": "video/mp4", "Content-Length": "4", "Content-Range": "bytes 0-3/10", "Accept-Ranges": "bytes"}

        def iter_content(self, n):
            yield b"abcd"

        def close(self):
            pass

    seen = {}

    class Sess:
        def get(self, url, params=None, headers=None, stream=None, timeout=None):
            seen.update(url=url, headers=headers, params=params)
            return Up()

    monkeypatch.setattr(S, "_drive", lambda: Sess())
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    with app.app_context():
        tok = sc.sign_media("FILEAAAAAAAA1")
    r = anon.get(f"/social-media/{tok}", headers={"Range": "bytes=0-3"})
    assert r.status_code == 206 and r.data == b"abcd" and r.headers["Content-Range"] == "bytes 0-3/10"
    assert seen["headers"]["Range"] == "bytes=0-3" and seen["url"].endswith("/files/FILEAAAAAAAA1") and seen["params"]["alt"] == "media"
    assert anon.head(f"/social-media/{tok}").status_code == 206
    assert anon.get("/social-media/not-a-token").status_code == 404
    with app.app_context():
        old = sc.sign_media("FILEAAAAAAAA1", now=1)
    assert anon.get(f"/social-media/{old}").status_code == 404
    assert anon.get("/robots.txt").status_code == 200


def test_page_shell_and_nav(client):
    assert client.get("/social").status_code == 200
