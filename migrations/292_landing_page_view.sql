-- 292: the Landing pages view (/landing-pages): visits and add-to-cart visits per page from Upstack, and one row per Shopify order with what ties it to a page. Additive and idempotent.
-- page_visits_daily is filled by `python -m etl.page_visits` (etl service, nightly, non-fatal); landing_new_orders by `python -m etl.landing_orders` (feeds service, non-fatal).
-- New customers only: one row per FIRST order of a customer. No personal data: no customer id, email, name or address. Of an order: its time, total, product, the path of the first page
-- of the visit, the shop.lonvera.com redirect tag and (Meta tags or numeric ids only) utm_content / utm_term. Checkout, order, account and cart addresses are never stored.
CREATE TABLE IF NOT EXISTS page_visits_daily (
  day        date        NOT NULL,
  path       text        NOT NULL,
  visits     integer     NOT NULL,
  atc_visits integer     NOT NULL DEFAULT 0,
  loaded_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (day, path)
);

CREATE TABLE IF NOT EXISTS landing_new_orders (
  order_id      bigint        PRIMARY KEY,
  processed_at  timestamptz   NOT NULL,
  order_date    date          NOT NULL,
  checkout      text          NOT NULL,
  product       text,
  total_price   numeric(12,2) NOT NULL,
  landing_path  text,
  redirect_tag  text,
  utm_content   text,
  utm_term      text,
  loaded_at     timestamptz   NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS landing_new_orders_day_idx ON landing_new_orders (order_date);

-- ---------------------------------------------------------------- comments
COMMENT ON TABLE public.page_visits_daily IS 'Visits and add-to-cart visits per website page per day, for the Landing pages view (new customer conversion rate by page). Grain: one row per (Pacific day, page path). Source: etl/page_visits.py: Upstack /api/query, distinct sessions by path for the page_view and add_to_cart events. Refresh: nightly on the etl service, trailing 14 days replaced; python -m etl.page_visits --days 120 backfills. Coverage: from the first backfill (up to 120 days back). Caveats: Both lonvera.com and shop.lonvera.com report paths without a website name. A session that viewed two pages counts once on each, so do not add pages together to count sessions. | Checkout, order, account and cart addresses are not stored.';
COMMENT ON COLUMN public.page_visits_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.page_visits_daily.path IS 'Page path, lower case, without query string.';
COMMENT ON COLUMN public.page_visits_daily.visits IS 'Distinct sessions that viewed the page.';
COMMENT ON COLUMN public.page_visits_daily.atc_visits IS 'Distinct sessions that added to cart on the page.';
COMMENT ON COLUMN public.page_visits_daily.loaded_at IS 'When the row was written.';
COMMENT ON TABLE public.landing_new_orders IS 'One row per new customer''s first Shopify order with what ties it to a landing page, for the Landing pages view. No customer data. Grain: one row per order (order_id is the primary key); only a customer''s first order ever. Source: etl/landing_orders.py: ExpandFi warehouse, merchant 1452, table shopify_orders (read-only). Refresh: nightly on the feeds service, trailing 14 Pacific days replaced; python -m etl.landing_orders --days 120 backfills. Coverage: from the first backfill (up to 120 days back). Caveats: Online store orders and Checkout Champ orders only; cancelled, test, zero-value, sample, replacement and rebill orders are left out, and returning customers are not here. | Checkout Champ orders carry no landing page: landing_path is empty for them and utm_content / utm_term name the ad.';
COMMENT ON COLUMN public.landing_new_orders.order_id IS 'Shopify order id.';
COMMENT ON COLUMN public.landing_new_orders.processed_at IS 'When the order was placed (timestamptz).';
COMMENT ON COLUMN public.landing_new_orders.order_date IS 'Pacific day of processed_at.';
COMMENT ON COLUMN public.landing_new_orders.checkout IS 'Shopify (online store) or CheckoutChamp.';
COMMENT ON COLUMN public.landing_new_orders.product IS 'Product of the largest line (VitaBull, BeefLiver, Boneflex, VitaBelle); NULL when no line is one of them.';
COMMENT ON COLUMN public.landing_new_orders.total_price IS 'Order total, dollars: tax and shipping in, before refunds.';
COMMENT ON COLUMN public.landing_new_orders.landing_path IS 'Path of the first page of the visit (online store orders); NULL when not recorded.';
COMMENT ON COLUMN public.landing_new_orders.redirect_tag IS 'The lvr tag the shop.lonvera.com redirect put on the landing address; NULL when none.';
COMMENT ON COLUMN public.landing_new_orders.utm_content IS 'utm_content note attribute, kept only for Meta sources or numeric ad ids; else NULL.';
COMMENT ON COLUMN public.landing_new_orders.utm_term IS 'utm_term note attribute, same rule.';
COMMENT ON COLUMN public.landing_new_orders.loaded_at IS 'When the row was written.';
