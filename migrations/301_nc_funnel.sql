-- 301: counts behind the new-customer conversion view (/nc-conversion). Additive and idempotent. Counts only: no customer, order, session or visitor identifier.
CREATE TABLE IF NOT EXISTS public.nc_funnel_values (
  grain        text        NOT NULL CHECK (grain IN ('day','week','month')),
  period_start date        NOT NULL,
  data_to      date        NOT NULL,
  product      text        NOT NULL,
  checkout     text        NOT NULL,
  source       text        NOT NULL,
  step         text        NOT NULL,
  value        integer     NOT NULL,
  loaded_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (grain, period_start, product, checkout, source, step)
);
-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.page_checkout_daily IS 'Which checkout the visitors of a landing page were seen to reach, per day. Grain: one row per (Pacific day, page path). Source: etl/landing_funnel.py: Upstack /api/query-funnel, same visitor, one page and one day per request. Refresh: nightly on the etl service, last 3 days replaced; --checkouts-only re-pulls 120 days and resumes. Coverage: page-days with 5 or more sessions. Caveats: A person who also saw another page can be counted for its checkout. Rows written before 2026-12-02 and not yet re-pulled undercount (trend view).';
COMMENT ON COLUMN public.page_checkout_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.page_checkout_daily.path IS 'Page path.';
COMMENT ON COLUMN public.page_checkout_daily.champ IS 'People who went on to a Checkout Champ checkout address.';
COMMENT ON COLUMN public.page_checkout_daily.shopify IS 'People who went on to start a Shopify checkout.';
COMMENT ON TABLE public.nc_funnel_values IS 'Counts for the NC conversion page (/nc-conversion): funnel steps per period, product, checkout and source. Grain: one row per (grain, period start, product, checkout, source, step). Source: etl/nc_funnel.py (Upstack); etl/nc_funnel_load.py (Checkout Champ and Shopify sessions, loaded by hand). Refresh: Upstack nightly; the other two only when loaded by hand. Coverage: from 2026-09; see docs/NC_CONVERSION.md. Caveats: People counts do not add across days or sources: never SUM across grains or sources (purchase day rows are orders and do add). | Checkout Champ days are Eastern; the rest Pacific.';
COMMENT ON COLUMN public.nc_funnel_values.grain IS 'day, week (Monday) or month.';
COMMENT ON COLUMN public.nc_funnel_values.period_start IS 'First day of the period.';
COMMENT ON COLUMN public.nc_funnel_values.data_to IS 'Last day the value covers.';
COMMENT ON COLUMN public.nc_funnel_values.product IS 'all, beef-liver, vita-bull or boneflex.';
COMMENT ON COLUMN public.nc_funnel_values.checkout IS 'all, champ or shopify.';
COMMENT ON COLUMN public.nc_funnel_values.source IS 'upstack, champ or shopify.';
COMMENT ON COLUMN public.nc_funnel_values.step IS 'Funnel step key.';
COMMENT ON COLUMN public.nc_funnel_values.value IS 'People, customers or orders.';
COMMENT ON COLUMN public.nc_funnel_values.loaded_at IS 'When the row was written.';
