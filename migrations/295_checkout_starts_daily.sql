-- People who started checkout per day, per checkout, for the Over time table of the Landing pages view. Filled by `python -m etl.landing_funnel` (etl service, nightly).
CREATE TABLE IF NOT EXISTS public.checkout_starts_daily (
    day date PRIMARY KEY,
    shopify integer NOT NULL,
    champ integer NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.checkout_starts_daily IS 'People who started checkout per day on each checkout, for the Over time table of the Landing pages view. Grain: one row per Pacific day. Source: etl/landing_funnel.py: Upstack /api/query-funnel, one day per request. Refresh: nightly on the etl service, trailing 14 days replaced; --backfill loads 120 days. Coverage: from the first backfill. Caveats: New and returning people; someone who started on two days counts on both.';
COMMENT ON COLUMN public.checkout_starts_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.checkout_starts_daily.shopify IS 'People who started a Shopify checkout (initiate_checkout on lonvera.com).';
COMMENT ON COLUMN public.checkout_starts_daily.champ IS 'People who viewed a Checkout Champ checkout address (any product or variant).';
COMMENT ON COLUMN public.checkout_starts_daily.loaded_at IS 'When the row was written.';
