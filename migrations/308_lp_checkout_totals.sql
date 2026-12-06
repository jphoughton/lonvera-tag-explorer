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
COMMENT ON TABLE public.lp_checkout_daily IS 'The /landing-pages funnel per checkout with true totals: sessions on its own landing pages, their starts of that checkout, and all new customers through it. Grain: one row per (Pacific day, checkout, product). Source: etl/lp_funnel.py (Upstack only). Refresh: with lp_funnel_daily. Coverage: from 2026-11-01. Caveats: all purchases = every new customer whose order came through that checkout (order source web = shopify, else champ), so shopify + champ add to the store''s new customers; product rows are session-linked and other = all minus the products. | Sessions and starts do not add across products.';
COMMENT ON COLUMN public.lp_checkout_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.lp_checkout_daily.checkout IS 'shopify or champ.';
COMMENT ON COLUMN public.lp_checkout_daily.product IS 'all, beef-liver, vita-bull, boneflex or other.';
COMMENT ON COLUMN public.lp_checkout_daily.sessions IS 'Sessions that landed on the checkout''s own landing pages (other: 0).';
COMMENT ON COLUMN public.lp_checkout_daily.starts IS 'Of those sessions, the ones that started that checkout.';
COMMENT ON COLUMN public.lp_checkout_daily.purchases IS 'New customers (see caveats).';
COMMENT ON COLUMN public.lp_checkout_daily.nc_revenue IS 'New-customer revenue of the all row; NULL on product rows.';
COMMENT ON COLUMN public.lp_checkout_daily.loaded_at IS 'When the row was written.';
