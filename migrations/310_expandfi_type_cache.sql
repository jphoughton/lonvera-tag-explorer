-- 310: column types of ExpandFi statements, probed once and kept (etl/feeds/expandfi_feeds.py TypeCache). Each shape costs one of ExpandFi's 60 queries per hour to probe.
-- Additive and idempotent. A row is keyed by sha256(statement text, column names); a changed statement is a new shape. The code drops a row whose cached types fail to read the data.
CREATE TABLE IF NOT EXISTS expandfi_type_cache (
  shape      text PRIMARY KEY,
  oids       integer[] NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

-- data dictionary comments (docs/schema/descriptions.py)
COMMENT ON TABLE public.expandfi_type_cache IS 'Plumbing: the Postgres column types of each ExpandFi statement shape, probed once so the ExpandFi feeds do not spend one of ExpandFi''s 60 queries per hour on a type probe every run. Not analysis data. Grain: one row per statement shape (sha256 of the statement text and its output column names). Source: etl.feeds.expandfi_feeds (DbTypeCache). Refresh: written on a probe miss; a row whose types fail to read the data is deleted and probed again. Coverage: n/a. Caveats: A changed statement or column list is a new shape (a new row); old rows are left behind and are harmless.';
COMMENT ON COLUMN public.expandfi_type_cache.shape IS 'sha256 hex of the statement template and its column names (primary key).';
COMMENT ON COLUMN public.expandfi_type_cache.oids IS 'Postgres type OID of each output column, in order.';
COMMENT ON COLUMN public.expandfi_type_cache.created_at IS 'When the shape was probed.';
