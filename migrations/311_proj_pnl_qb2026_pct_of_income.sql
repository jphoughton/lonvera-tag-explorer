-- Projection module `pnl`, chart qb2026: the plan is a percent of total income.
-- 1. Five more accounts (5500 Payment Processing, 6036 Axon Ads, 6040 Marketing Services, 6130 Insurance, 6500 Other Business Expenses) map to lines of the chart.
-- 2. Every driven line gets a second driver step from 2026-12-01: a typed percent of `total_income` (shipping income and refunds and discounts: a typed percent
--    of gross sales, which is what makes total income = gross sales + shipping income + refunds and discounts). Facebook and Google ads have no driver (the
--    typed spend plan feeds them; new-customer revenue = spend / CPA x AOV, so a percent of revenue would be circular).
-- Rates: Google Sheet 1ETv4kJ6e90hWINJ0t-irrRK_Zi3oTzI-Vv-FJgFbyak, tab 'Dec 2026 % of Rev Plan', column D 'Avg (next month)' (mean of Oct-26 and Nov-26 QuickBooks,
--    Nov less the 3PL and Adyen credits), read 2026-12-10, full precision. Shipping and refunds rates = column D / column D 'Total for 4000 Sales'.
-- Idempotent: the earlier step(s) of each line are kept as they are; any step starting on or after 2026-12-01 is replaced by this one.

INSERT INTO proj_pnl_qb_map (chart, account, line_key, note) VALUES
  ('qb2026', '5500 payment processing', 'pay_processing', 'Account 5500'),
  ('qb2026', '6036 axon ads', 'axon_ads', 'Account 6036'),
  ('qb2026', '6040 marketing services', 'marketing_svcs', 'Account 6040'),
  ('qb2026', '6130 insurance', 'insurance_exp', 'Account 6130'),
  ('qb2026', '6500 other business expenses', 'other_business', 'Account 6500')
ON CONFLICT (chart, account) DO NOTHING;

-- Lines the chart did not have: structure only (first step); the percent step below applies from 2026-12-01.
INSERT INTO proj_pnl_drivers (chart, line_key, segments, note, source) VALUES
  ('qb2026', 'pay_processing', '[{"base": "dtc_sales", "from": null, "mode": "rate", "rate_kind": "window"}]', 'Share of DTC sales over the trailing books months', 'Account 5500'),
  ('qb2026', 'axon_ads', '[{"from": null, "mode": "books_mean"}]', 'Mean of the trailing books months', 'Account 6036'),
  ('qb2026', 'marketing_svcs', '[{"from": null, "mode": "books_mean"}]', 'Mean of the trailing books months', 'Account 6040'),
  ('qb2026', 'insurance_exp', '[{"from": null, "mode": "books_mean"}]', 'Mean of the trailing books months', 'Account 6130'),
  ('qb2026', 'other_business', '[{"from": null, "mode": "books_mean"}]', 'Mean of the trailing books months', 'Account 6500')
ON CONFLICT (chart, line_key) DO NOTHING;

-- The percent step. A line keeps every step that starts before 2026-12-01.
UPDATE proj_pnl_drivers d SET
  segments = COALESCE((SELECT jsonb_agg(e ORDER BY o) FROM jsonb_array_elements(d.segments) WITH ORDINALITY t(e, o) WHERE e->>'from' IS NULL OR e->>'from' < '2026-12-01'), '[]'::jsonb)
             || jsonb_build_array(jsonb_build_object('from', '2026-12-01', 'mode', 'rate', 'base', v.base, 'rate_kind', 'typed', 'rate', v.rate)),
  note = v.note
FROM (VALUES
  ('shipping_income', 'gross_sales', 0.008005380184217127::numeric, 'Typed percent of gross sales from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('refunds_discounts', 'gross_sales', -0.17158694167334546::numeric, 'Typed percent of gross sales from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('cogs_amazon', 'total_income', 0.012694678815721038::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('cogs_shopify', 'total_income', 0.08996270735857065::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('cogs_tiktok', 'total_income', 0.0001084203251871955::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('threepl_services', 'total_income', 0.11209347366365613::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('fba_fees', 'total_income', 0.015740273869921842::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('adyen_fees', 'total_income', 0.02587968835605621::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('amazon_fees', 'total_income', 0.022330811196135416::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('paypal_fees', 'total_income', 0.016601661863517077::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('shopify_fees', 'total_income', 0.011511243257565348::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('tiktok_fees', 'total_income', 5.5652648249946095e-05::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('pay_processing', 'total_income', 0::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('creative_agency', 'total_income', 0.0345319438153999::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('email_agency', 'total_income', 0.00860524254650177::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('amazon_ads', 'total_income', 0.02604022185650439::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('tiktok_ads', 'total_income', 0.00013501734729103165::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('axon_ads', 'total_income', 0.0011321881613486327::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('marketing_svcs', 'total_income', 0.007118975825320978::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('accounting', 'total_income', 0.0019861321658879794::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('chargeback_management', 'total_income', 0.005234984399034505::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('consulting', 'total_income', 0.01679740729363007::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('customer_service', 'total_income', 0.009081061840249514::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('insurance_exp', 'total_income', 0.0012558844402165324::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('legal', 'total_income', 0.0015043741449146711::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('office_supplies', 'total_income', 0.0029263296193371945::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('software_marketing', 'total_income', 0.011869966404417946::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('software_operations', 'total_income', 0.006516472851367809::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('bank_fees', 'total_income', 0.0002209012402940357::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('other_business', 'total_income', 0.0028733832707298888::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('other_income', 'total_income', 0.00021010273994059256::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)'),
  ('interest_expense', 'total_income', 0.035362632522143916::numeric, 'Typed percent of total income from Dec 2026 (Dec 2026 % of Rev Plan)')
) AS v(line_key, base, rate, note)
WHERE d.chart = 'qb2026' AND d.line_key = v.line_key;
