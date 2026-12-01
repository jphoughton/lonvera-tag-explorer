-- 287: weekly and monthly stories (/daily, Weekly and Monthly). One row per period: its facts and the story written from them. Filled by etl.daily_story. Additive and idempotent.
CREATE TABLE IF NOT EXISTS daily_story_periods (
  kind       text        NOT NULL CHECK (kind IN ('week', 'month')),
  start_day  date        NOT NULL,
  end_day    date        NOT NULL,                     -- last day the facts cover (before the calendar end while the period is open)
  facts      jsonb       NOT NULL,
  headline   text        NOT NULL,
  story      text        NOT NULL,
  confidence jsonb       NOT NULL DEFAULT '{}'::jsonb,
  cannot_see jsonb       NOT NULL DEFAULT '[]'::jsonb,
  model      text,
  source     text        NOT NULL DEFAULT 'template' CHECK (source IN ('llm', 'template')),
  note       text        NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, start_day)
);

COMMENT ON TABLE public.daily_story_periods IS 'Weekly and monthly stories of the Story page: per ISO week and calendar month, the facts (headline NC ROAS = actual new-customer revenue / (Meta + Google spend), exact decomposition, cuts) and the story written from them. Grain: one row per (kind, start_day). Source: etl.daily_story (etl/daily_story_periods.py), the same panel as the daily story; text by claude-fable-5-2 or the deterministic template. Refresh: nightly with the daily story: the week and month holding yesterday are rewritten until they close. Coverage: weeks and months from 2026-05; a period with no earlier period to compare with says so. Caveats: Not the Meta NC-ROAS of funnel_daily (a different basis). | An open period compares like for like (same weekdays, or the same number of days of the previous month). Which step moved, not why: no cause is established.';
COMMENT ON COLUMN public.daily_story_periods.kind IS '''week'' | ''month''.';
COMMENT ON COLUMN public.daily_story_periods.start_day IS 'Monday of the week or first of the month.';
COMMENT ON COLUMN public.daily_story_periods.end_day IS 'Last day the facts cover.';
COMMENT ON COLUMN public.daily_story_periods.facts IS 'Facts the story was written from.';
COMMENT ON COLUMN public.daily_story_periods.headline IS 'One sentence.';
COMMENT ON COLUMN public.daily_story_periods.story IS 'The story text.';
COMMENT ON COLUMN public.daily_story_periods.confidence IS 'Confidence per claim.';
COMMENT ON COLUMN public.daily_story_periods.cannot_see IS 'What the database cannot show.';
COMMENT ON COLUMN public.daily_story_periods.model IS 'Model that wrote the text, NULL for the template.';
COMMENT ON COLUMN public.daily_story_periods.source IS '''llm'' | ''template''.';
COMMENT ON COLUMN public.daily_story_periods.note IS 'Why the template was used, if it was.';
COMMENT ON COLUMN public.daily_story_periods.created_at IS 'When written.';
