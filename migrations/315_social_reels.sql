-- Josh 2026-12-14 (third pass): the two daily feed slots become Reels (same times); every Reel gets its own written caption, a repeat of a winner gets a different one.
UPDATE social_slot_config SET kind = 'reel' WHERE kind = 'feed' AND NOT EXISTS (SELECT 1 FROM social_slot_config c2 WHERE c2.kind = 'reel');
ALTER TABLE social_written_captions ADD COLUMN IF NOT EXISTS variant integer NOT NULL DEFAULT 1;
ALTER TABLE social_written_captions DROP CONSTRAINT IF EXISTS social_written_captions_pkey;
ALTER TABLE social_written_captions ADD PRIMARY KEY (asset_file_id, variant);
ALTER TABLE social_slots ADD COLUMN IF NOT EXISTS ad_text text NOT NULL DEFAULT '';

COMMENT ON TABLE public.social_slot_config IS 'The daily posting pattern for organic social: one row per post a day (kind and Pacific clock time). Change it here and the next etl.social_plan run uses it; no code change. Grain: one row per (kind, local_time). Source: seeded by migration 313, edited by hand. Refresh: static. Coverage: n/a. Caveats: Josh 2026-12-14: 2 Reels + 3 Stories a day (the two Reel times were the feed times); kind feed is still supported but has no active row. | Turning a row off does not delete slots already planned.';
COMMENT ON COLUMN public.social_slots.ad_text IS 'The ad''s own primary text, kept as reference when the caption is written (empty for Stories).';
COMMENT ON TABLE public.social_written_captions IS 'Captions written for social posts (first-person, 2 to 4 short lines, ends with a link in bio line): one per Reel and occurrence of an asset, so a winner that repeats gets a different caption. The planner reuses them on every re-plan. Grain: one row per (Drive file id, variant); variant 1 = first use, 2 = the repeat 30+ days later. Source: written from the ad hook / transcript / ad text, stored by etl.social_plan --store-captions. Refresh: on demand. Coverage: assets that needed one. Caveats: Vital Bull captions name testicle, liver, prostate or bone marrow only.';
COMMENT ON COLUMN public.social_written_captions.asset_file_id IS 'Drive file id of the asset (primary key with variant).';
COMMENT ON COLUMN public.social_written_captions.variant IS 'Which use of the asset: 1 first, 2 repeat, 3 second repeat.';
