-- Projection module `pnl`, chart qb2026: three Dec-2026+ percent-of-total-income rates revised after Josh revised the November QuickBooks export.
-- Source: Google Sheet 1ETv4kJ6e90hWINJ0t-irrRK_Zi3oTzI-Vv-FJgFbyak, tab 'Dec 2026 % of Rev Plan', column D 'Avg (next month)', read 2026-12-11, full precision.
--   5410 Adyen Fees      0.02587968835605621   -> 0.018762041895254423   (adyen_fees)
--   6166 Software, Marketing 0.011869966404417946 -> 0.00849861081229954 (software_marketing)
--   6036 Axon Ads        0.0011321881613486327 -> 0                      (axon_ads)
-- Every other line is unchanged. Only the typed step starting 2026-12-01 is replaced; earlier steps stay as they are. Idempotent.

UPDATE proj_pnl_drivers d SET
  segments = COALESCE((SELECT jsonb_agg(e ORDER BY o) FROM jsonb_array_elements(d.segments) WITH ORDINALITY t(e, o) WHERE e->>'from' IS NULL OR e->>'from' < '2026-12-01'), '[]'::jsonb)
             || jsonb_build_array(jsonb_build_object('from', '2026-12-01', 'mode', 'rate', 'base', 'total_income', 'rate_kind', 'typed', 'rate', v.rate))
FROM (VALUES
  ('adyen_fees', 0.018762041895254423::numeric),
  ('software_marketing', 0.00849861081229954::numeric),
  ('axon_ads', 0::numeric)
) AS v(line_key, rate)
WHERE d.chart = 'qb2026' AND d.line_key = v.line_key;
