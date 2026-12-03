-- 306: lp_funnel_checkout_daily.aov is now the checkout's own order value. Comments only.
COMMENT ON TABLE public.lp_funnel_checkout_daily IS 'The /landing-pages funnel split by the checkout each landing page used. Grain: one row per (Pacific day, product, checkout). Source: etl/lp_funnel.py (Upstack only); the checkout per page from page_checkout_daily. Refresh: with lp_funnel_daily. Coverage: from the first backfill. Caveats: sessions, atc, checkouts and purchases do not add across checkouts or products: one person can count in several. spend adds. | From 2026-12-01 there are no none rows: unidentified pages count as shopify. | none (before then) = pages whose checkout could not be seen, also by session over 7 days (fewer than 3 session-linked checkout starts, or both checkouts).';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.day IS 'Pacific day.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.product IS 'all, beef-liver, vita-bull or boneflex.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.checkout IS 'shopify, champ or none.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.spend IS 'The product''s spend of the day times this group''s share of its sessions; all: the products'' added up (Vita Belle in).';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.sessions IS 'Sessions that viewed a path of the group.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.atc IS 'Of them, the ones that added to cart.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.checkouts IS 'Of them, Shopify checkout starts plus Checkout Champ checkout page views.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.purchases IS 'New customers who bought within 1 day of viewing a path of the group.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.aov IS 'New-customer order value of the day for this checkout, all products (order source web = shopify, else champ); store-wide when that checkout had none.';
COMMENT ON COLUMN public.lp_funnel_checkout_daily.loaded_at IS 'When the row was written.';
