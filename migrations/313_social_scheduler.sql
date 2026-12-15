-- 313: organic social scheduler. One slot = one post that goes to BOTH the Lonvera Facebook Page and its linked Instagram account.
-- Three tables, additive and idempotent. etl.social_plan fills social_slots from social_slot_config; etl.social_publish (cron service `social`) publishes due slots.
CREATE TABLE IF NOT EXISTS social_slot_config (
  id          serial      PRIMARY KEY,
  kind        text        NOT NULL CHECK (kind IN ('feed','reel','story')),
  local_time  time        NOT NULL,
  active      boolean     NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (kind, local_time)
);
-- Josh 2026-12-14: 2 feed posts + 3 Stories a day, no Reels (kind 'reel' stays supported: add active rows to bring it back).
INSERT INTO social_slot_config (kind, local_time, active) VALUES
  ('feed',  '09:00', true), ('feed',  '18:00', true),
  ('story', '08:00', true), ('story', '12:30', true), ('story', '20:00', true)
ON CONFLICT (kind, local_time) DO NOTHING;

CREATE TABLE IF NOT EXISTS social_slots (
  id               bigserial   PRIMARY KEY,
  slot_date        date        NOT NULL,
  slot_time        time        NOT NULL,
  kind             text        NOT NULL CHECK (kind IN ('feed','reel','story')),
  product          text,
  asset_file_id    text,
  asset_name       text        NOT NULL DEFAULT '',
  asset_mime       text        NOT NULL DEFAULT '',
  asset_width      integer,
  asset_height     integer,
  asset_assignment_id bigint,
  asset_nc_spend   numeric(14,2),
  asset_nc_roas    numeric(8,3),
  caption          text        NOT NULL DEFAULT '',
  caption_source   text        NOT NULL DEFAULT '',
  status           text        NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','approved','skipped','published','failed')),
  edited           boolean     NOT NULL DEFAULT false,
  fb_post_id       text,
  fb_status        text        NOT NULL DEFAULT '' CHECK (fb_status IN ('','done','failed')),
  fb_attempts      integer     NOT NULL DEFAULT 0,
  fb_error         text        NOT NULL DEFAULT '',
  ig_container_id  text,
  ig_post_id       text,
  ig_status        text        NOT NULL DEFAULT '' CHECK (ig_status IN ('','done','failed')),
  ig_attempts      integer     NOT NULL DEFAULT 0,
  ig_error         text        NOT NULL DEFAULT '',
  note             text        NOT NULL DEFAULT '',
  published_at     timestamptz,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (slot_date, slot_time, kind)
);
CREATE INDEX IF NOT EXISTS social_slots_due_idx ON social_slots (slot_date, slot_time) WHERE status = 'approved';
CREATE INDEX IF NOT EXISTS social_slots_asset_idx ON social_slots (asset_file_id) WHERE asset_file_id IS NOT NULL;

-- Pixel size of a Drive asset (Drive reports it for images and videos): cached so the planner never re-reads Drive for a file it has measured.
CREATE TABLE IF NOT EXISTS social_asset_dims (
  drive_file_id text        PRIMARY KEY,
  width         integer,
  height        integer,
  duration_ms   integer,
  mime          text        NOT NULL DEFAULT '',
  size_bytes    bigint,
  name          text        NOT NULL DEFAULT '',
  checked_at    timestamptz NOT NULL DEFAULT now()
);

-- data dictionary comments (docs/schema/descriptions.py)

COMMENT ON TABLE public.social_slot_config IS 'The daily posting pattern for organic social: one row per post a day (kind and Pacific clock time). Change it here and the next etl.social_plan run uses it; no code change. Grain: one row per (kind, local_time). Source: seeded by migration 313, edited by hand. Refresh: static. Coverage: n/a. Caveats: Josh 2026-12-14: 2 feed + 3 story slots a day, no Reels; kind reel is supported but has no active row. | Turning a row off does not delete slots already planned.';
COMMENT ON COLUMN public.social_slot_config.id IS 'Primary key.';
COMMENT ON COLUMN public.social_slot_config.kind IS 'feed | reel | story.';
COMMENT ON COLUMN public.social_slot_config.local_time IS 'Pacific clock time of the post.';
COMMENT ON COLUMN public.social_slot_config.active IS 'false = the planner ignores this row.';
COMMENT ON COLUMN public.social_slot_config.created_at IS 'When the row was added.';
COMMENT ON TABLE public.social_slots IS 'Organic social calendar: one row per post, published to both the Lonvera Facebook Page and its linked Instagram account. Grain: one row per (slot_date, slot_time, kind), Pacific. Source: etl.social_plan fills it; the /social page edits it; etl.social_publish publishes it. Refresh: planner on demand; publisher every 15 minutes (cron service social). Coverage: from 2026-12-15. Caveats: Nothing is published unless the Railway variable SOCIAL_PUBLISH_ENABLED is on AND a slot is approved. | asset_nc_roas is the Upstack new-customer return of the ad the asset ran in (lifetime, only when spend >= $500), NULL = never ranked. | fb_post_id / ig_post_id set means that platform is done: a retry never posts twice.';
COMMENT ON COLUMN public.social_slots.id IS 'Primary key.';
COMMENT ON COLUMN public.social_slots.slot_date IS 'Pacific date of the post.';
COMMENT ON COLUMN public.social_slots.slot_time IS 'Pacific clock time of the post.';
COMMENT ON COLUMN public.social_slots.kind IS 'feed | reel | story.';
COMMENT ON COLUMN public.social_slots.product IS 'vita-bull | beef-liver | boneflex (rotated evenly), NULL when no asset was found.';
COMMENT ON COLUMN public.social_slots.asset_file_id IS 'Drive file id in the folder Lonvera - Assets.';
COMMENT ON COLUMN public.social_slots.asset_name IS 'File name of the asset.';
COMMENT ON COLUMN public.social_slots.asset_mime IS 'Mime type of the asset (image/* or video/*).';
COMMENT ON COLUMN public.social_slots.asset_width IS 'Pixel width reported by Drive.';
COMMENT ON COLUMN public.social_slots.asset_height IS 'Pixel height reported by Drive.';
COMMENT ON COLUMN public.social_slots.asset_assignment_id IS 'creative_priorities_assignments.id of the ticket the file came from.';
COMMENT ON COLUMN public.social_slots.asset_nc_spend IS 'Lifetime Meta spend of the ticket''s launched ads (Upstack new-customer basis), NULL when none launched.';
COMMENT ON COLUMN public.social_slots.asset_nc_roas IS 'Lifetime Upstack new-customer revenue / spend of those ads; set only when spend >= 500.';
COMMENT ON COLUMN public.social_slots.caption IS 'Post text (the ad''s own primary text). Empty for Stories.';
COMMENT ON COLUMN public.social_slots.caption_source IS 'ticket_ad_copy | family_content | manual | empty.';
COMMENT ON COLUMN public.social_slots.status IS 'planned | approved | skipped | published | failed. Only approved slots are published.';
COMMENT ON COLUMN public.social_slots.edited IS 'true once a person changed the slot (asset, caption, status): the planner never touches it again.';
COMMENT ON COLUMN public.social_slots.fb_post_id IS 'Facebook post / photo / video / story id once published.';
COMMENT ON COLUMN public.social_slots.fb_status IS 'empty = not tried | done | failed.';
COMMENT ON COLUMN public.social_slots.fb_attempts IS 'Publish attempts on Facebook (3 at most).';
COMMENT ON COLUMN public.social_slots.fb_error IS 'Last Facebook error text, no tokens.';
COMMENT ON COLUMN public.social_slots.ig_container_id IS 'Instagram media container id, kept so a retry resumes instead of creating a second container.';
COMMENT ON COLUMN public.social_slots.ig_post_id IS 'Instagram media id once published.';
COMMENT ON COLUMN public.social_slots.ig_status IS 'empty = not tried | done | failed.';
COMMENT ON COLUMN public.social_slots.ig_attempts IS 'Publish attempts on Instagram (3 at most).';
COMMENT ON COLUMN public.social_slots.ig_error IS 'Last Instagram error text, no tokens.';
COMMENT ON COLUMN public.social_slots.note IS 'Plain-English note: why the slot is empty, why it failed.';
COMMENT ON COLUMN public.social_slots.published_at IS 'When both platforms were done.';
COMMENT ON COLUMN public.social_slots.created_at IS 'When the planner created the slot.';
COMMENT ON COLUMN public.social_slots.updated_at IS 'Last change.';
COMMENT ON TABLE public.social_asset_dims IS 'Plumbing: pixel size and length of Drive files in Lonvera - Assets, read once from Drive so the social planner can tell feed shapes (1:1, 4:5) from 9:16. Grain: one row per Drive file id. Source: etl.social_plan (Drive files.get). Refresh: on demand, never re-read. Coverage: files tied to Production tickets. Caveats: width and height are NULL when Drive has not processed the file yet.';
COMMENT ON COLUMN public.social_asset_dims.drive_file_id IS 'Drive file id (primary key).';
COMMENT ON COLUMN public.social_asset_dims.width IS 'Pixel width, NULL if unknown.';
COMMENT ON COLUMN public.social_asset_dims.height IS 'Pixel height, NULL if unknown.';
COMMENT ON COLUMN public.social_asset_dims.duration_ms IS 'Video length in milliseconds, NULL for images.';
COMMENT ON COLUMN public.social_asset_dims.mime IS 'Mime type.';
COMMENT ON COLUMN public.social_asset_dims.size_bytes IS 'File size in bytes.';
COMMENT ON COLUMN public.social_asset_dims.name IS 'File name.';
COMMENT ON COLUMN public.social_asset_dims.checked_at IS 'When Drive was asked.';
