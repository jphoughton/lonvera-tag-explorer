-- Landing pages: checkout-started visits per page, and where each ad's visits landed (Upstack), so spend is placed by real traffic.
ALTER TABLE public.page_visits_daily ADD COLUMN IF NOT EXISTS ic_visits integer;
COMMENT ON COLUMN public.page_visits_daily.ic_visits IS 'Distinct sessions that started checkout on this address; NULL on rows loaded before migration 293.';

CREATE TABLE IF NOT EXISTS public.page_ad_visits (
    day    date    NOT NULL,
    ad_id  text    NOT NULL,
    path   text    NOT NULL,
    visits integer NOT NULL,
    PRIMARY KEY (day, ad_id, path)
);

-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.page_ad_visits IS 'Visits per Meta ad and website page per day, used to place each ad''s spend on pages (Landing pages view). Traffic only, no orders. Grain: one row per (Pacific day, ad id, page path). Source: etl/page_visits.py: Upstack /api/query, distinct sessions by utm_content and path for page_view. Refresh: nightly on the etl service, trailing 14 days replaced. Coverage: from the first backfill. Caveats: Only visits whose utm_content is a Meta ad id; checkout and account addresses are not stored.';
COMMENT ON COLUMN public.page_ad_visits.day IS 'Pacific day.';
COMMENT ON COLUMN public.page_ad_visits.ad_id IS 'Meta ad id.';
COMMENT ON COLUMN public.page_ad_visits.path IS 'Page path.';
COMMENT ON COLUMN public.page_ad_visits.visits IS 'Distinct sessions.';
