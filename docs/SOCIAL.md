# Organic social scheduler (/social)

Schedules Lonvera organic posts to the Lonvera Facebook Page (id 161085663758792) and its linked Instagram business account. One slot publishes to BOTH platforms. Built 2026-12-14 (PR feat/social-scheduler, migration 313).

## Pieces

| Piece | Where |
|---|---|
| Tables | `social_slot_config` (kind, Pacific time, active), `social_slots` (one row per post), `social_asset_dims` (pixel size cache) |
| Planner | `python -m etl.social_plan --days 90 [--start YYYY-MM-DD] [--dry-run]` |
| Publisher | `python -m etl.social_publish`, run by the Railway cron service `social` every 15 minutes (`scripts/deploy/run_social.sh`, `scripts/deploy/apply_social_service.py`) |
| Page and routes | `/social`, `/api/social/{status,slots,thumb/<id>}`, edits `POST /api/social/slots/<id>/{approve,skip,unskip,caption,swap}`, `POST /api/social/approve`, signed media `/social-media/<token>` (`app/social.py`) |
| Shared rules | `etl/social_common.py` |

## Posting pattern

`social_slot_config` is the pattern; edit it without code. Josh 2026-12-14: per day 2 feed posts (09:00, 18:00) and 3 Stories (08:00, 12:30, 20:00), Pacific, no Reels. Kind `reel` is supported: add active rows to bring it back. 90 days from 2026-12-15 = 450 slots.

## How the planner fills slots

- `--replan` also re-picks slots that are still planned (never edited, approved, skipped or posted). Otherwise only EMPTY future slots are filled. A slot with an asset, one a person edited, or one that is approved, skipped, published or failed is never touched. Re-running is safe.
- Pools: (1) media files of Production tickets already synced into Lonvera - Assets; (2) media files of the Drive folder Launched Ads (Vita Bull, Beef Liver, Boneflex; table `social_launched_files`, listed with `--refresh-launched`) whose name matches a Meta ad name, so each carries its ad family's lifetime spend and Upstack new-customer return. Pixel size comes from Drive once per file (`social_asset_dims`).
- Shapes: feed = images 4:5 up to 1.91:1 and 1:1 / 4:5 videos; Story = 9:16 videos up to 60 s and 9:16 images; Reel = 9:16 videos 3 to 90 s (no active Reel slots). Almost every winner is a 9:16 video, so winners fill Stories and only a few fit feed.
- Ranking: tier 0 = ranked = spend >= $1,000 and Upstack NC return >= 0.50x (best first); tier 1 = untested (no family or under $1,000), newest ticket first; tier 2 = weak (>= $1,000 spend, under 0.50x), used only after the others run out.
- Never scheduled: promo or dated assets (name, ad name, hook, concept, headlines: sale, bumper, BFCM, Black Friday, Cyber, El Nino, holiday, Christmas, countdown, % off, "ends in", limited time, Buy x Get y, free shipping, price points); `Internal-*` mockups unless ranked; a second variant of one concept (name without hook / variation / copy markers, or the static code like VB-322-20) within 7 days.
- Rotation: Vital Bull, Beef Liver and Boneflex take turns inside each kind. No asset is used twice. When a product runs out the next one fills in; when nothing of the right shape is left the slot stays empty with a note.
- Caption (feed and Reels, never Stories): the ad's own primary text (ticket ad copy, tracker primary text, else the Meta body of the family; promo text skipped), shown as 'from the ad'. When the ad has none, a caption written from its hook / transcript / pain point (2 to 4 short lines, first person, ends with a link-in-bio line, at most 3 hashtags), stored in `social_written_captions`, source `written`. Workflow: `python -m etl.social_plan --needs-captions out.json` lists the gaps, `--store-captions file.json` stores {drive file id: caption} (validated), then `--replan`. Vital Bull captions naming heart or kidney are skipped (organs are testicle, liver, prostate, bone marrow). Instagram takes 2,200 characters: the publisher cuts longer captions on a paragraph boundary for Instagram only.

## Publishing (OFF by default)

The publisher makes no Meta call unless BOTH are set on the `social` service: `SOCIAL_PUBLISH_ENABLED=1` and `META_PAGE_TOKEN` (a Page access token with pages_manage_posts, pages_read_engagement, instagram_basic and instagram_content_publish). Even then only slots with status `approved` publish.

- Due: approved, Pacific slot time reached, not older than 2 hours. Older approved slots are marked failed ("Missed the 2 hour window").
- Per platform at most 3 attempts; a stored post id means done and is never posted again. Instagram's container id is stored so a retry resumes. The Instagram 24 hour publishing quota is checked first; when it is used up the slot waits for the next run.
- Instagram: media container (`image_url` / `video_url`; Stories `media_type=STORIES`; Reels and feed videos `media_type=REELS`, feed videos with `share_to_feed`), poll `status_code`, then `media_publish`. The Instagram account id is read from the Page's `instagram_business_account`.
- Facebook: `/photos` and `/videos` for feed, `/video_reels` for Reels, `/photo_stories` and `/video_stories` for Stories.
- Media: Meta fetches a short-lived signed link served by the web app (`/social-media/<token>`: HMAC with SECRET_KEY, one Drive file, about 1 hour, Range requests supported, no listing). The `social` service must have the same `SECRET_KEY` as `web` (the apply script sets it by reference).
- Each run writes a heartbeat (`app_meta` key `social_publish_status`); the /social banner shows it, so "publishing OFF" there means the social service reported the switch off or the token missing, or has not run.
- No `etl_runs` row (every 15 minutes would bury the nightly jobs).

## Variables Josh sets (Railway, service `social`)

`SOCIAL_PUBLISH_ENABLED` (leave unset until ready), `META_PAGE_TOKEN`. Optional: `SOCIAL_MEDIA_BASE_URL` (default the web URL). Nothing is ever printed or stored in the repo.

## Tests

`tests/etl/test_social.py` (planner, publisher against a mocked Meta, signing) and `tests/api/test_api_social.py` (page API, edits, media route). No test and no code path used while building this called Meta.
