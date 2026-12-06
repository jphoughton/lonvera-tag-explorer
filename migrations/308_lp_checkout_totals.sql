-- 308: /landing-pages: one funnel per checkout with true totals (etl/lp_funnel.py). Additive and idempotent. Counts and money only.
CREATE TABLE IF NOT EXISTS public.lp_checkout_daily (
  day        date          NOT NULL,
  checkout   text          NOT NULL,
  product    text          NOT NULL,
  sessions   integer       NOT NULL,
  starts     integer       NOT NULL,
  purchases  integer       NOT NULL,
  nc_revenue numeric(14,2),
  loaded_at  timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (day, checkout, product)
);
COMMENT ON TABLE public.lp_checkout_daily IS 'The /landing-pages funnel per checkout. Grain: one row per (Pacific day, checkout, product). Source: etl/lp_funnel.py (Upstack only). all = sessions on that checkout''s own landing pages, those sessions'' starts of that checkout, and ALL new customers whose order came through that checkout (order source web = shopify, else champ); the two checkouts'' purchases add to the store''s new customers. beef-liver / vita-bull / boneflex = the same for sessions that landed on that product''s pages of that checkout (purchases are session-linked); other = all minus the products. Refresh: with lp_funnel_daily. Coverage: from 2026-11-01.';
COMMENT ON COLUMN public.lp_checkout_daily.checkout IS 'shopify or champ.';
COMMENT ON COLUMN public.lp_checkout_daily.product IS 'all, beef-liver, vita-bull, boneflex or other.';
COMMENT ON COLUMN public.lp_checkout_daily.sessions IS 'Sessions that landed on the checkout''s landing pages (all: every product''s pages of that checkout; other: 0).';
COMMENT ON COLUMN public.lp_checkout_daily.starts IS 'Of those sessions, the ones that started that checkout.';
COMMENT ON COLUMN public.lp_checkout_daily.purchases IS 'New customers. all: every new customer through that checkout; product rows: from sessions that landed on the product''s pages; other: all minus products.';
COMMENT ON COLUMN public.lp_checkout_daily.nc_revenue IS 'New-customer revenue of the all row (order source); null on product rows.';
