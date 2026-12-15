-- Social scheduler, second pass: winners from the Launched Ads folder as an asset pool, written captions, concept keys (max one variant of a concept per 7 days).
CREATE TABLE IF NOT EXISTS social_launched_files (
    drive_file_id text PRIMARY KEY,
    name          text NOT NULL,
    mime          text NOT NULL DEFAULT '',
    md5           text NOT NULL DEFAULT '',
    product       text NOT NULL,
    folder_path   text NOT NULL DEFAULT '',
    listed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS social_written_captions (
    asset_file_id text PRIMARY KEY,
    caption       text NOT NULL,
    product       text,
    written_at    timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE social_slots ADD COLUMN IF NOT EXISTS asset_source     text NOT NULL DEFAULT 'ticket';
ALTER TABLE social_slots ADD COLUMN IF NOT EXISTS asset_family_key text;
ALTER TABLE social_slots ADD COLUMN IF NOT EXISTS concept_key      text NOT NULL DEFAULT '';

COMMENT ON TABLE public.social_slots IS 'Organic social calendar: one row per post, published to both the Lonvera Facebook Page and its linked Instagram account. Grain: one row per (slot_date, slot_time, kind), Pacific. Source: etl.social_plan fills it; the /social page edits it; etl.social_publish publishes it. Refresh: planner on demand; publisher every 15 minutes (cron service social). Coverage: from 2026-12-15. Caveats: Nothing is published unless the Railway variable SOCIAL_PUBLISH_ENABLED is on AND a slot is approved. | asset_nc_roas is the Upstack new-customer return of the ad the asset ran in (lifetime, only with spend >= $1,000); an asset counts as ranked only at 0.50x or better, NULL = never ranked. | fb_post_id / ig_post_id set means that platform is done: a retry never posts twice.';
COMMENT ON COLUMN public.social_slots.asset_assignment_id IS 'creative_priorities_assignments.id of the ticket the file came from (NULL for a Launched Ads file).';
COMMENT ON COLUMN public.social_slots.asset_nc_roas IS 'Lifetime Upstack new-customer revenue / spend of the ad family; set only when spend >= 1000.';
COMMENT ON COLUMN public.social_slots.caption_source IS 'ticket_ad_copy | family_content (both = the ad own primary text) | written (generated from the ad hook / transcript) | manual | empty.';
COMMENT ON COLUMN public.social_slots.asset_source IS 'ticket = a Production ticket file in Lonvera - Assets; launched = a file of the Drive folder Launched Ads matched to its Meta ad.';
COMMENT ON COLUMN public.social_slots.asset_family_key IS 'Meta ad family the asset was ranked on (launched assets), else NULL.';
COMMENT ON COLUMN public.social_slots.concept_key IS 'The concept the asset belongs to, hook / variation markers removed; the planner uses one variant of a concept per 7 days.';
COMMENT ON TABLE public.social_launched_files IS 'Plumbing: the media files of the Drive folder Launched Ads (Vita Bull, Beef Liver, Boneflex) that the social planner uses as its pool of proven creative. Grain: one row per Drive file id. Source: etl.social_plan --refresh-launched (Drive files.list). Refresh: on demand. Coverage: the Launched Ads folder as of listed_at. Caveats: Files under Other, Vital Flow, 7DC Rebuild and Backup2 Copy folders are not listed. | A file is usable only when its name matches a Meta ad name (then it carries that ad family''s spend and return).';
COMMENT ON COLUMN public.social_launched_files.drive_file_id IS 'Drive file id (primary key).';
COMMENT ON COLUMN public.social_launched_files.name IS 'File name (the Meta ad name plus extension).';
COMMENT ON COLUMN public.social_launched_files.mime IS 'Mime type.';
COMMENT ON COLUMN public.social_launched_files.md5 IS 'Drive md5 checksum.';
COMMENT ON COLUMN public.social_launched_files.product IS 'vita-bull | beef-liver | boneflex, from the top folder.';
COMMENT ON COLUMN public.social_launched_files.folder_path IS 'Folder path below Launched Ads.';
COMMENT ON COLUMN public.social_launched_files.listed_at IS 'When the folder was listed.';
COMMENT ON TABLE public.social_written_captions IS 'Captions written for social assets whose ad has no usable primary text (first-person, ends with a link in bio line). The planner reuses them on every re-plan. Grain: one row per Drive file id. Source: written from the ad hook / transcript, stored by etl.social_plan --store-captions. Refresh: on demand. Coverage: assets that needed one. Caveats: Vital Bull captions name testicle, liver, prostate or bone marrow only.';
COMMENT ON COLUMN public.social_written_captions.asset_file_id IS 'Drive file id of the asset (primary key).';
COMMENT ON COLUMN public.social_written_captions.caption IS 'The caption text.';
COMMENT ON COLUMN public.social_written_captions.product IS 'Product of the asset.';
COMMENT ON COLUMN public.social_written_captions.written_at IS 'When it was written.';
