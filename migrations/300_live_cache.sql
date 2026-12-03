-- 300: the Live page (/live). live_cache holds the last good answer of each outside source (Upstack, the checkout redirect's visitor counts), shared by every
-- web worker and every viewer, so source calls happen at a fixed rate however many people watch. live_calls counts the calls actually made, per hour and source.
-- Aggregates only: no names, emails, addresses, IP addresses or order rows. Both tables are disposable (they refill by themselves). Additive and idempotent.
CREATE TABLE IF NOT EXISTS live_cache (
  key          text        PRIMARY KEY,
  data         jsonb       NOT NULL DEFAULT '{}'::jsonb,
  attempted_at timestamptz,
  next_after   timestamptz NOT NULL DEFAULT '-infinity',
  fails        integer     NOT NULL DEFAULT 0,
  error        text
);
CREATE TABLE IF NOT EXISTS live_calls (
  hour   timestamptz NOT NULL,
  source text        NOT NULL,
  calls  integer     NOT NULL DEFAULT 0,
  errors integer     NOT NULL DEFAULT 0,
  PRIMARY KEY (hour, source)
);
COMMENT ON TABLE public.live_cache IS 'Live page cache of outside sources (aggregates only). Disposable.';
COMMENT ON TABLE public.live_calls IS 'Live page: outside calls made per hour and source.';
