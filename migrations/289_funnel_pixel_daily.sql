-- 289: Upstack pixel funnel steps by ad source (Meta Ads, Google Ads), one row per Pacific day x source from 2026-01-01. Feeds the Google and Meta + Google views of the Story funnel (/daily).
-- Filled by `python -m etl.funnel_daily` (nightly, non-fatal; --pixel-only backfills). Additive and idempotent.
CREATE TABLE IF NOT EXISTS funnel_pixel_daily (
  day                 date        NOT NULL,
  source              text        NOT NULL,            -- 'Meta Ads' | 'Google Ads' (the session's utm_source)
  sessions            numeric(18,0) NOT NULL,
  page_views          numeric(18,0) NOT NULL,
  add_to_carts        numeric(18,0) NOT NULL,
  initiate_checkouts  numeric(18,0) NOT NULL,
  loaded_at           timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (day, source)
);

COMMENT ON TABLE public.funnel_pixel_daily IS 'Upstack pixel funnel steps by ad source (Meta Ads, Google Ads): sessions, page views, adds to cart and checkouts started per day. Feeds the Google and Meta + Google views of the Story funnel. Grain: one row per (day, source). Source: etl.funnel_daily: Upstack /api/query, measures tracked.sessions, tracked.page_views, tracked.add_to_carts, tracked.initiate_checkouts, dimension utm_source. Refresh: nightly in the etl service (non-fatal step), trailing 35 days replaced; gaps since 2026-01-01 are refilled (python -m etl.funnel_daily --pixel-only backfills). Coverage: 2026-01-01 through yesterday (Pacific). Caveats: This is Upstack''s own site pixel, one definition for both platforms, NOT Meta''s reported landing page views or adds to cart (funnel_daily): never mix the two in one ratio. | The pixel records no reliable purchase event here (purchases come from orders), so purchases are not stored. | Google reports no landing page views or adds to cart of its own in this database; these pixel steps are the only add-to-cart figure for Google. | A quiet day of a source is stored as zero only when the source has other days in the window; a source with no rows at all fails the job.';
COMMENT ON COLUMN public.funnel_pixel_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.funnel_pixel_daily.source IS '''Meta Ads'' | ''Google Ads'': the utm_source of the session.';
COMMENT ON COLUMN public.funnel_pixel_daily.sessions IS 'Upstack pixel sessions from this source.';
COMMENT ON COLUMN public.funnel_pixel_daily.page_views IS 'Upstack pixel page views.';
COMMENT ON COLUMN public.funnel_pixel_daily.add_to_carts IS 'Upstack pixel add-to-cart events.';
COMMENT ON COLUMN public.funnel_pixel_daily.initiate_checkouts IS 'Upstack pixel checkouts started.';
COMMENT ON COLUMN public.funnel_pixel_daily.loaded_at IS 'When the row was last written.';
