-- 286: Funnel view (/funnel): one row per Pacific day x Meta ad account, from 2026-01-01. Filled by `python -m etl.funnel_daily` (nightly, non-fatal).
-- Meta columns are the account-level numbers of Ads Manager; nc_purchases / nc_revenue are Upstack's ad platform feed (new-customer purchases). Additive and idempotent.
CREATE TABLE IF NOT EXISTS funnel_daily (
  day                date        NOT NULL,
  account            text        NOT NULL,            -- 'Lonvera Main' | 'Lonvera BackUp'
  spend              numeric(18,2) NOT NULL,
  impressions        numeric(18,0) NOT NULL,
  link_clicks        numeric(18,0) NOT NULL,
  landing_page_views numeric(18,0) NOT NULL,
  add_to_carts       numeric(18,0) NOT NULL,
  nc_purchases       numeric(18,2),                   -- NULL = the feed did not cover the day (never 0 for unknown)
  nc_revenue         numeric(18,2),
  loaded_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (day, account)
);

COMMENT ON TABLE public.funnel_daily IS 'Funnel view (/funnel): per day and Meta ad account from 2026-01-01, Meta''s account-level spend, impressions, link clicks, landing page views and adds to cart beside Upstack''s ad platform feed new-customer purchases and revenue. Grain: one row per (day, account). Source: etl.funnel_daily: Graph account insights (time_increment=1) + Upstack /api/query-channel-details (channel.new_customer_purchases, channel.new_customer_purchases_value). Refresh: nightly in the etl service (non-fatal step; etl_runs job funnel_daily): trailing 35 days replaced; any gap since 2026-01-01 is refilled. Coverage: 2026-01-01 through yesterday. Caveats: nc_purchases / nc_revenue are the ad platform feed basis, NOT the any-click 30-day upstack_new_customers of meta_ad_daily: the two differ a lot in older months and must not be mixed. | add_to_carts is Meta-reported and includes returning customers, so nc_purchases / add_to_carts and spend / nc_purchases cross two bases. | Meta days are each ad account''s own calendar day (Main = Los Angeles, BackUp = New York); feed days are Pacific. NULL is not zero.';
COMMENT ON COLUMN public.funnel_daily.day IS 'Calendar day.';
COMMENT ON COLUMN public.funnel_daily.account IS '''Lonvera Main'' | ''Lonvera BackUp''.';
COMMENT ON COLUMN public.funnel_daily.spend IS 'Meta spend, dollars.';
COMMENT ON COLUMN public.funnel_daily.impressions IS 'Meta impressions.';
COMMENT ON COLUMN public.funnel_daily.link_clicks IS 'Meta link clicks.';
COMMENT ON COLUMN public.funnel_daily.landing_page_views IS 'Meta landing page views.';
COMMENT ON COLUMN public.funnel_daily.add_to_carts IS 'Meta adds to cart.';
COMMENT ON COLUMN public.funnel_daily.nc_purchases IS 'Upstack ad platform feed new-customer purchases; NULL = the feed did not cover the day.';
COMMENT ON COLUMN public.funnel_daily.nc_revenue IS 'Their purchase value, dollars; NULL = not covered.';
COMMENT ON COLUMN public.funnel_daily.loaded_at IS 'When the row was last written.';
