-- 303: the funnel on /landing-pages, from Upstack (etl/lp_funnel.py). Additive and idempotent. Counts and money only: no customer, order, session or visitor identifier.
CREATE TABLE IF NOT EXISTS public.lp_funnel_daily (
  day        date          NOT NULL,
  product    text          NOT NULL,
  spend      numeric(14,2) NOT NULL,
  sessions   integer       NOT NULL,
  atc        integer       NOT NULL,
  checkouts  integer       NOT NULL,
  purchases  integer       NOT NULL,
  aov        numeric(12,4),
  loaded_at  timestamptz   NOT NULL DEFAULT now(),
  PRIMARY KEY (day, product)
);
-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.landing_funnel IS 'Old person counts per date range from the earlier Landing pages view. Grain: one row per (date range, level, product, checkout, page path). Source: etl/landing_funnel.py: Upstack /api/query-funnel, funnels linked by person, 1 day window, purchase step limited to new customers. Refresh: none (no longer run; /landing-pages reads lp_funnel_daily). Coverage: ranges stored up to 2026-12-03. Caveats: Counts of people are not additive across date ranges or pages.';
COMMENT ON COLUMN public.landing_funnel.date_from IS 'First Pacific day of the range.';
COMMENT ON COLUMN public.landing_funnel.date_to IS 'Last Pacific day of the range.';
COMMENT ON COLUMN public.landing_funnel.level IS 'page, checkout (pages of one product and one checkout), product, total (all landing pages) or paid (all landing pages, orders placed on that checkout).';
COMMENT ON COLUMN public.landing_funnel.product IS 'Product slug, other when not known; empty on total and paid rows.';
COMMENT ON COLUMN public.landing_funnel.checkout IS 'Shopify, CheckoutChamp or empty.';
COMMENT ON COLUMN public.landing_funnel.path IS 'Page path on page rows; empty otherwise.';
COMMENT ON COLUMN public.landing_funnel.visitors IS 'People who viewed the page or any page of the group.';
COMMENT ON COLUMN public.landing_funnel.atc IS 'Of them, people who added to cart afterwards; NULL where not tracked (Checkout Champ pages) or not asked.';
COMMENT ON COLUMN public.landing_funnel.checkout_started IS 'Of the visitors, people who reached checkout afterwards (Shopify: checkout started; Checkout Champ: the checkout address viewed); NULL where not asked.';
COMMENT ON COLUMN public.landing_funnel.purchases IS 'Of the visitors, new customers who bought within 1 day.';
COMMENT ON COLUMN public.landing_funnel.loaded_at IS 'When the row was written.';
COMMENT ON TABLE public.lp_funnel_daily IS 'Landing page funnel per day and product, both checkouts combined, for /landing-pages. Grain: one row per (Pacific day, product). Source: etl/lp_funnel.py (Upstack only). Refresh: nightly on the etl service, last 3 days replaced; today hourly on the live service. Coverage: from the first backfill. Caveats: sessions, atc and checkouts do not add across products; purchases are new customers within 1 day of a visit, so a buyer who saw two products counts on both. | On Checkout Champ add to cart mostly records the checkout page loading.';
COMMENT ON COLUMN public.lp_funnel_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.lp_funnel_daily.product IS 'all, beef-liver, vita-bull or boneflex (all also holds Vita Belle).';
COMMENT ON COLUMN public.lp_funnel_daily.spend IS 'all: channel.spend (Meta + Google). A product: channel.spend x its share of the Meta spend whose ad set or campaign names a product.';
COMMENT ON COLUMN public.lp_funnel_daily.sessions IS 'Sessions that viewed a landing path of the product.';
COMMENT ON COLUMN public.lp_funnel_daily.atc IS 'Of those sessions, the ones that added to cart.';
COMMENT ON COLUMN public.lp_funnel_daily.checkouts IS 'Of those sessions, Shopify checkout starts plus Checkout Champ checkout page views.';
COMMENT ON COLUMN public.lp_funnel_daily.purchases IS 'New customers who bought within 1 day of viewing a landing path.';
COMMENT ON COLUMN public.lp_funnel_daily.aov IS 'Store-wide new-customer order value of the day.';
COMMENT ON COLUMN public.lp_funnel_daily.loaded_at IS 'When the row was written.';
