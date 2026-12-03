-- 302: nc_funnel_values now holds Upstack counts only for the NC conversion page. Comments only.
COMMENT ON TABLE public.nc_funnel_values IS 'Counts for the NC conversion page (/nc-conversion): Upstack funnel counts per period, product and checkout. Grain: one row per (grain, period start, product, checkout, source, step). Source: etl/nc_funnel.py (Upstack). Refresh: nightly on the etl service; today''s day rows hourly on the live service. Coverage: from 2026-09; see docs/NC_CONVERSION.md. Caveats: People counts do not add across days: never SUM them across grains or days (purchase, spend_cents and clicks day rows do add). | Rows with source champ or shopify are an old hand load that nothing reads: do not use them.';
COMMENT ON COLUMN public.nc_funnel_values.grain IS 'day, week (Monday) or month.';
COMMENT ON COLUMN public.nc_funnel_values.period_start IS 'First day of the period.';
COMMENT ON COLUMN public.nc_funnel_values.data_to IS 'Last day the value covers.';
COMMENT ON COLUMN public.nc_funnel_values.product IS 'all, beef-liver, vita-bull or boneflex.';
COMMENT ON COLUMN public.nc_funnel_values.checkout IS 'all, champ or shopify.';
COMMENT ON COLUMN public.nc_funnel_values.source IS 'upstack (the only one read).';
COMMENT ON COLUMN public.nc_funnel_values.step IS 'visitors, reached, shipping, payment, purchase, purchase_tied, spend_cents or clicks.';
COMMENT ON COLUMN public.nc_funnel_values.value IS 'People, orders, cents or clicks, by step.';
COMMENT ON COLUMN public.nc_funnel_values.loaded_at IS 'When the row was written.';
