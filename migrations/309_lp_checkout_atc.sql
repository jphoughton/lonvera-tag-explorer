-- 309: /landing-pages per-checkout funnel gains add to carts (etl/lp_funnel.py). Additive and idempotent. NULL on days loaded before this column existed until they are re-pulled.
ALTER TABLE public.lp_checkout_daily ADD COLUMN IF NOT EXISTS atc integer;
COMMENT ON COLUMN public.lp_checkout_daily.atc IS 'Of the sessions on the checkout''s own landing pages, the ones that added to cart (on Checkout Champ this mostly records the checkout page loading). NULL for days loaded before migration 309.';
