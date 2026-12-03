-- 304: /landing-pages: the funnel split by checkout, and the same-day all-traffic table (etl/lp_funnel.py). Additive and idempotent. Counts and money only.
CREATE TABLE IF NOT EXISTS public.lp_funnel_checkout_daily (
  day        date          NOT NULL,
  product    text          NOT NULL,
  checkout   text          NOT NULL,
  spend      numeric(14,2) NOT NULL,
  sessions   integer       NOT NULL,
  atc        integer       NOT NULL,
  checkouts  integer       NOT NULL,
  purchases  integer       NOT NULL,
  aov        numeric(12,4),
  loaded_at  timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (day, product, checkout)
);
CREATE TABLE IF NOT EXISTS public.lp_store_daily (
  day              date          PRIMARY KEY,
  sessions_all     integer       NOT NULL,
  sessions_landing integer       NOT NULL,
  new_customers    integer       NOT NULL,
  nc_revenue       numeric(14,2) NOT NULL,
  spend            numeric(14,2) NOT NULL,
  aov              numeric(12,4),
  loaded_at        timestamptz   NOT NULL DEFAULT now()
);
-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.lp_funnel_checkout_daily IS 'The /landing-pages funnel split by the checkout each landing page used. Grain: one row per (Pacific day, product, checkout). Source: etl/lp_funnel.py (Upstack only); the checkout per page from page_checkout_daily. Refresh: with lp_funnel_daily. Coverage: from the first backfill. Caveats: sessions, atc, checkouts and purchases do not add across checkouts or products: one person can count in several. spend adds. | none = pages whose checkout could not be seen, also by session over 7 days (fewer than 3 session-linked checkout starts, or both checkouts).';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.product IS 'all, beef-liver, vita-bull or boneflex.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.checkout IS 'shopify, champ or none.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.spend IS 'The product''s spend of the day times this group''s share of its sessions; all: the products'' added up (Vita Belle in).';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.sessions IS 'Sessions that viewed a path of the group.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.atc IS 'Of them, the ones that added to cart.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.checkouts IS 'Of them, Shopify checkout starts plus Checkout Champ checkout page views.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.purchases IS 'New customers who bought within 1 day of viewing a path of the group.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.aov IS 'Store-wide new-customer order value of the day.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.loaded_at IS 'When the row was written.';
COMMENT ON TABLE public.lp_store_daily IS 'All traffic and all new customers of one day, not linked to each other, for the same-day table of /landing-pages. Grain: one row per Pacific day. Source: etl/lp_funnel.py (Upstack only). Refresh: with lp_funnel_daily. Coverage: from the first backfill. Caveats: A new customer counts on the day of the order, whenever they first visited.';
COMMENT ON COLUMN public.lp_store_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.lp_store_daily.sessions_all IS 'tracked.sessions.';
COMMENT ON COLUMN public.lp_store_daily.sessions_landing IS 'Sessions that viewed any landing path (the funnel''s all-products sessions).';
COMMENT ON COLUMN public.lp_store_daily.new_customers IS 'orders.new_customers.';
COMMENT ON COLUMN public.lp_store_daily.nc_revenue IS 'orders.new_customer_total_revenue.';
COMMENT ON COLUMN public.lp_store_daily.spend IS 'channel.spend.';
COMMENT ON COLUMN public.lp_store_daily.aov IS 'orders.new_customer_total_aov.';
COMMENT ON COLUMN public.lp_store_daily.loaded_at IS 'When the row was written.';
