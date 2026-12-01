-- 288: the Meta funnel by product (/daily). One row per day x Meta ad account x product (by campaign name; 'mixed' = a campaign naming no single product).
-- Filled by `python -m etl.funnel_daily` with funnel_daily, in the same transaction. Additive and idempotent.
CREATE TABLE IF NOT EXISTS funnel_product_daily (
  day                date        NOT NULL,
  account            text        NOT NULL,
  product            text        NOT NULL,            -- 'vita-bull' | 'beef-liver' | 'boneflex' | 'mixed'
  spend              numeric(18,2) NOT NULL,
  impressions        numeric(18,0) NOT NULL,
  link_clicks        numeric(18,0) NOT NULL,
  landing_page_views numeric(18,0) NOT NULL,
  add_to_carts       numeric(18,0) NOT NULL,
  nc_purchases       numeric(18,2),                   -- NULL = the feed did not cover the day
  nc_revenue         numeric(18,2),
  loaded_at          timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (day, account, product)
);

COMMENT ON TABLE public.funnel_product_daily IS 'The Meta funnel by product: per day, Meta ad account and product, the same figures as funnel_daily, summed from campaign rows. Grain: one row per (day, account, product). Source: etl.funnel_daily: Graph campaign insights (time_increment=1) + Upstack ad platform feed campaign rows; product read from the campaign name. Refresh: nightly with funnel_daily, same transaction. Coverage: 2026-01-01 through yesterday. Caveats: ''mixed'' holds campaigns whose name names no single product (multi-product testing and scaling campaigns); the feed reports by campaign, so they cannot be split by product. | Product is by CURRENT campaign name, not by ad or tracker tag, so it can differ from meta_ad_daily.product_slug. | Same bases as funnel_daily (Meta funnel, ad platform feed new-customer purchases); not the any-click basis.';
COMMENT ON COLUMN public.funnel_product_daily.day IS 'Calendar day.';
COMMENT ON COLUMN public.funnel_product_daily.account IS '''Lonvera Main'' | ''Lonvera BackUp''.';
COMMENT ON COLUMN public.funnel_product_daily.product IS '''vita-bull'' | ''beef-liver'' | ''boneflex'' | ''mixed''.';
COMMENT ON COLUMN public.funnel_product_daily.spend IS 'Meta spend, dollars.';
COMMENT ON COLUMN public.funnel_product_daily.impressions IS 'Meta impressions.';
COMMENT ON COLUMN public.funnel_product_daily.link_clicks IS 'Meta link clicks.';
COMMENT ON COLUMN public.funnel_product_daily.landing_page_views IS 'Meta landing page views.';
COMMENT ON COLUMN public.funnel_product_daily.add_to_carts IS 'Meta adds to cart.';
COMMENT ON COLUMN public.funnel_product_daily.nc_purchases IS 'Ad platform feed new-customer purchases; NULL = day not covered.';
COMMENT ON COLUMN public.funnel_product_daily.nc_revenue IS 'Their purchase value, dollars; NULL = not covered.';
COMMENT ON COLUMN public.funnel_product_daily.loaded_at IS 'When the row was last written.';
