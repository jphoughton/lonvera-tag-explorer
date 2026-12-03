-- 294: page-level results on /landing-pages from Upstack person-linked funnels (python -m etl.landing_funnel, etl service, nightly, non-fatal). Additive and idempotent.
-- Counts only: no customer, order or visitor identifier. Person counts do not add across days or pages, so every row is Upstack's own count for exactly its date range.
CREATE TABLE IF NOT EXISTS public.landing_funnel (
  date_from        date        NOT NULL,
  date_to          date        NOT NULL,
  level            text        NOT NULL,
  product          text        NOT NULL DEFAULT '',
  checkout         text        NOT NULL DEFAULT '',
  path             text        NOT NULL DEFAULT '',
  visitors         integer     NOT NULL,
  atc              integer,
  checkout_started integer,
  purchases        integer     NOT NULL,
  loaded_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (date_from, date_to, level, product, checkout, path)
);

CREATE TABLE IF NOT EXISTS public.page_checkout_daily (
  day     date    NOT NULL,
  path    text    NOT NULL,
  champ   integer NOT NULL DEFAULT 0,
  shopify integer NOT NULL DEFAULT 0,
  PRIMARY KEY (day, path)
);

-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.page_checkout_daily IS 'Which checkout the visitors of a landing page were seen to reach, per day. Grain: one row per (Pacific day, page path). Source: etl/landing_funnel.py: Upstack /api/query-funnel trend, same visitor, 1 day. Refresh: nightly on the etl service, trailing 14 days replaced; --backfill loads 120 days. Coverage: pages with 20 or more sessions in the pulled range. Caveats: A person is counted on their first day of the pulled range; one who also saw another page can be counted for its checkout.';
COMMENT ON COLUMN public.page_checkout_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.page_checkout_daily.path IS 'Page path.';
COMMENT ON COLUMN public.page_checkout_daily.champ IS 'People who went on to a Checkout Champ checkout address.';
COMMENT ON COLUMN public.page_checkout_daily.shopify IS 'People who went on to start a Shopify checkout.';
COMMENT ON TABLE public.landing_funnel IS 'People who viewed a landing page, how far they got and how many bought as new customers, for the Landing pages view. Grain: one row per (date range, level, product, checkout, page path). Source: etl/landing_funnel.py: Upstack /api/query-funnel, funnels linked by person, 1 day window, purchase step limited to new customers. Refresh: nightly on the etl service (trailing 1, 7, 14, 30, 60, 90 days, month to date, last whole week and month); python -m etl.landing_funnel --backfill adds past whole weeks and months. Coverage: only the date ranges stored. Caveats: Counts of people are not additive across date ranges or pages: never SUM rows. A person who viewed two pages is counted on both. | Upstack tracks only part of actual orders.';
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
