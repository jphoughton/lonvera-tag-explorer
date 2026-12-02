# Daily story

Every morning one very concise explanation (170 words or fewer) of why yesterday's performance was what it was, built from every daily metric in the database, plus a pattern memory that judges patterns over time. Page `/daily` (tab "Story"), API `/api/daily-story?day=YYYY-MM-DD`, analytics views `daily_story`, `daily_story_facts`, `daily_story_patterns`, `daily_story_pattern_scoreboard`, `daily_story_metric_registry` (domain `story`).

## Definitions (Josh's rules)

- Headline = new-customer return on ad spend (NC ROAS) = `orders_daily.new_customer_revenue / (Meta + Google spend)` of the same Pacific day. Ad-attributed ROAS (sum of `meta_ad_daily.upstack_new_customer_revenue`) is only a cut for comparing ads, products and structures. Meta-reported ROAS is a side data point.
- Baseline = the same weekday in the previous four weeks (fewer early on; `n_baseline` says how many). The metric table shows the median and the pooled value; the exact decomposition uses the pooled value. Noise = sample standard deviation of the previous 28 days; flag at |z| >= 2.
- Decomposition (exact, in logs): NC ROAS = AOV x Meta share of spend x (1000 / CPM) x CTR x click-to-page-view x page-view-to-cart x cart-to-new-customer (cart-to-initiated-checkout and initiated-checkout-to-new-customer when the column exists in `meta_ad_daily`). Conversion = all new customers / Meta link clicks.
- Mix vs rate (exact): over product, stage, campaign structure (tROAS vs cost cap, 7-day vs 1-day click, read from the campaign name), market cluster, ICP, pain point, trigger, line, video vs image, format, vendor, concept age and ad family, on the ad-attributed ROAS.
- Creative: ad families are `coalesce(tracker_family_key, family_key, ad_id)`, counted with count(distinct); age = days since the first day of Meta spend; tags, format, vendor and hook come from the Creative Tracker's first row of each family.
- Klaviyo revenue is Klaviyo-attributed and Amazon is a separate channel: neither is added to NC revenue. Google spend is in the headline denominator.

## Pieces

`etl/daily_story_math.py` (arithmetic), `_registry.py` (metric registry), `_panel.py` (loads the data), `_facts.py` (metrics, decomposition, cuts, source sections), `_events.py` (change ledger; reads `meta_change_ledger` when it exists, else detects changes from the daily tables), `_narrative.py` (template, model step, number validation), `_patterns.py` (pattern memory), `daily_story.py` (job). Nightly: `scripts/deploy/run_etl.sh` runs `python -m etl.daily_story` after Klaviyo (non-fatal, etl_runs job `daily_story`). `deliver(story)` is an empty hook: Slack or email is not chosen yet.

## Weekly and monthly

`etl/daily_story_periods.py`, table `daily_story_periods`, `/api/daily-story?view=week|month&day=D`. Week = ISO week against the same weekdays of the previous four weeks; month = calendar month against the full previous month once closed, else the same number of days of it. Totals are per day. A noise range is given only for a closed week with six or more full weeks before it. The nightly job rewrites the week and month holding yesterday. Backfill: `python -m etl.daily_story --periods --llm-weeks 8 --llm-months`; `--rewrite D1,D2` writes day stories again from their stored facts. The page also carries the Meta funnel (`/api/funnel`, `app/funnel.py`) with what moved its NC-ROAS per column: a different NC-ROAS basis from the story headline.

The top chart on the page is not the stored decomposition: it measures the period's total NC ROAS against the funnel's target month (`vs_target`, `app/daily_story.py`), with cart to new customer as one step. The written story and the tiles still compare with the same weekdays or the previous period.

## Outside context

`etl/story_context.py`, stored as `facts.context`: the calendar (holidays, shopping days, US election day, in the period and in the comparison days), our own account on the same event a year earlier (for a month: that month a year earlier against the month before), and up to three published reports from a web search run by the writer model (`claude -p` with only the WebSearch tool; the prompt holds dates and event names only; a report is kept only when its link is in the search results). The story names the day, reads it against last year, and may quote one report as "consistent with". `--rewrite` adds context to the stored facts without recomputing any number.

## Model step

Order: `ANTHROPIC_API_KEY` (Messages API, `claude-fable-5-2`), else the headless `claude -p` CLI on `CLAUDE_CODE_OAUTH_TOKEN` (the route `etl.auto_tag` uses), else the deterministic template. `DAILY_STORY_LLM=0` turns it off. The model sees a condensed copy of the facts only; every number in its answer must be found in the facts or the template is stored instead (daily_story.note says why).

## Commands

- `python -m etl.daily_story` yesterday; `--day D` one day; `--backfill [--since 2026-05-06] [--llm-days D1,D2]`; `--dry-run --day D` prints, writes nothing.
- A day whose core source (Meta ads, Upstack orders, Google, Upstack Meta attribution) is not loaded gets a "data not ready" row naming it.

## Limits

No Meta change log (unless the feed exists), no checkout or payment events, no promotions or price changes, no site changes except landing page content hashes (history from 2026-11-11). Order mix starts 2026-07-16, placement 2026-10-12, Klaviyo 2026-07-13. Patterns are correlation, not cause.

Funnel table rows (Meta view; every Story column is a ratio of the column's sums): Spend, CPM, Impressions, CTRs, Clicks, Clicks To Page View, Page Views, Cost Per Page View, ATC Rate, ATC Total, CP ATC, ATC / Purchase, **NC Sessions**, Purchases, **Clicks To Purchase** (new-customer purchases / Clicks, the `conv_rate` ratio in `app/funnel.py`; 2 decimals, green is higher), **NC Conv Rate**, **Meta Conv Rate**, CPA, AOV, NC-ROAS. Clicks To Purchase is not an Impact factor (NC-ROAS = AOV x conversion x clicks / spend already uses the other rows) and is omitted from the Google and Meta + Google views, which have no link clicks. A day the feed does not cover shows a dash.

**NC Sessions and NC Conv Rate (added 2026-12-01).** NC Sessions = Upstack first-time visitors (`tracked.new_visitors`; there is no new-sessions measure), limited to the platform's traffic by `utm_source`: Meta view 'Meta Ads', Google view 'Google Ads', Meta + Google the sum of both. Caption: "First-time visitors (Upstack), the closest measure of new-customer sessions." It is stored in `funnel_pixel_daily.new_visitors` (migration 290), filled by the nightly `etl.funnel_daily` pixel step (same 35-day settle window as the other pixel columns) and back-filled once by `python -m etl.backfill_new_visitors` (history starts 2025-05-08; earlier days are NULL, never 0). **NC Conv Rate** = the Purchases row (new-customer purchases, ad platform feed) / NC Sessions, Meta view only (Google has no new-customer purchases feed, so no rate there); 2 decimals, green is higher. Both are ratios of the column's sums (an unfilled day anywhere in a column shows a dash for these two rows only). The pixel has no ad account or product, so both rows are hidden on the Main-account-only and the per-product Meta views (`hide_rows` in the payload). Neither is an Impact factor; the Impact numbers are unchanged (pinned by tests).

**Meta Conv Rate (added 2026-12-01, migration 291).** = Meta-reported purchases / Clicks (link clicks), Meta view only, between NC Conv Rate and CPA; caption "Meta-reported purchases per link click (Meta attribution, includes returning customers)". `meta_purchases` (nullable) sits on `funnel_daily` and `funnel_product_daily`, written by the nightly Graph pull with `etl.resolver.pick(actions)` (omni_purchase, else purchase, else pixel purchase: the same priority as `meta_ad_daily.meta_purchases`) and back-filled once by `python -m etl.backfill_meta_purchases` (existing rows only). It needs no pixel, so unlike NC Sessions it shows on the Main-only and per-product variants. A day or account not loaded makes the column a dash for this row only. Not an Impact factor. It counts returning customers, so it is higher than NC Conv Rate's purchases basis: never compare the two as one number.
