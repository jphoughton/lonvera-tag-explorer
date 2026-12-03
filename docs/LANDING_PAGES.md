# Landing pages: copy store and top ads per page

What it is: every page a Meta ad sends people to, the copy on that page (kept as versions), and which ads drive each page. Migration `207_landing_pages.sql`, job `python -m etl.landing_pages` (`etl/landing_pages.py`), read-only API `GET /api/landing-pages` and `GET /api/landing-pages/<id>` (`app/landing_pages.py`). The copy store has no page in the UI; the performance view `/landing-pages` is described at the end of this file.

## Tables

| Table | Holds |
|---|---|
| `landing_pages` | one row per normalised page address (https, lower-case host, tracking parameters and `#` part removed, no trailing slash), first/last seen, last read, last HTTP status, last error, `current_version_id` |
| `landing_page_versions` | the copy: title, meta description, ordered text `blocks` (tag, heading level, text), `ctas` (button and link text), `prices`, `guarantees`, `reviews`, image alt text, `full_text`; a new row only when the text hash changes |
| `landing_page_ads` | ad id to page, how the link was found (`creative`, `post`, `preview`), first and last seen |
| `landing_page_ad_checks` | ads already looked at, so an ad with no link is not asked about every night (looked at again after 14 days) |
| view `landing_page_top_ads` | per page, window (7 or 30 days) and ad: spend, Meta-reported purchases, revenue, ROAS, rank by spend |

## How ads are tied to pages

For each ad with spend in the last 30 days (`ad_daily`), in this order:

1. The ad creative's own links (Graph `creative.object_story_spec` link, call to action link, carousel cards; `asset_feed_spec.link_urls`).
2. Ads that reuse an existing Page post carry no link on the creative. The post's call to action link is read, which works for posts of other Pages but not for our own Page (Meta answers error 10, the token lacks the `pages_read_engagement` permission).
3. For those, the ad preview (`/<ad id>/previews`) is fetched and its Facebook link shim (`l.facebook.com/l.php?u=...`) is decoded. This is one Graph call plus one web request per ad (about 3.5 seconds), so a run reads at most `--max-previews` (default 150) of them, biggest spenders first. Ads left over are picked up on later runs, because only unchecked ads are tried.

Only Facebook link shims count in a preview; the rest of that page holds unrelated Facebook links.

## How page copy is read

Plain public GET (one request per second, browser-like User-Agent, 20 second timeout), parsed with the Python standard library. The pages checked so far (`shop.lonvera.com/bl/sp`, `lonvera.com/pages/...`) are rendered on the server, so the plain read gets the full copy. If a page's server HTML holds under 120 words it is read again with headless Chromium (Playwright, already used by `etl.competitor_ads`) and `rendered_in_browser` is set; `--no-render` turns that off. Text that only appears after a click, or inside an iframe, is not captured. The hash covers text only, so a changed picture with the same alt text is not a new version. One page failing never stops the run (`landing_pages.last_error`).

## Run it

```
python -m etl.landing_pages --dry-run               # reads and parses, writes nothing
python -m etl.landing_pages                          # ads of the last 30 days, then every page not read in the last 20 hours
python -m etl.landing_pages --no-pages               # only map ads to pages
python -m etl.landing_pages --no-ads --max-pages 5   # only read pages
python -m etl.landing_pages --refresh-ads            # look at every ad again (creatives rarely change)
```

Needs `DATABASE_URL`, and a Meta token (`META_ACCESS_TOKEN`) for the ad step. Runs are logged in `etl_runs` (job `landing_pages`).

**Nightly:** `scripts/deploy/run_etl.sh` runs `python -m etl.landing_pages --no-pages` (maps ads to pages only, non-fatal). Reading the page copy is still not scheduled. Preview reads are capped at 150 a night (`--max-previews`), so a backlog of ads on our own Page's posts is worked through over several nights.

## Top ads per landing page (SQL)

```sql
-- top 5 ads by spend per page over the last 30 days
SELECT url, rank_by_spend, ad_id, ad_name, round(spend) AS spend, purchases, round(revenue) AS revenue, roas
FROM landing_page_top_ads WHERE window_days = 30 AND rank_by_spend <= 5 ORDER BY url, rank_by_spend;

-- copy of the current version of one page
SELECT p.url, v.title, v.word_count, v.prices, v.guarantees, v.full_text
FROM landing_pages p JOIN landing_page_versions v ON v.id = p.current_version_id WHERE p.url = 'https://shop.lonvera.com/bl/sp';

-- what changed on a page: every version in order
SELECT v.id, v.fetched_at AS first_seen, v.word_count, v.prices FROM landing_page_versions v JOIN landing_pages p ON p.id = v.landing_page_id
WHERE p.url = 'https://shop.lonvera.com/bl/sp' ORDER BY v.fetched_at;
```

API: `GET /api/landing-pages?window=7|30&top=5` (pages ordered by spend, each with title, word count, price count and top ads) and `GET /api/landing-pages/<id>` (full copy of the current version, all versions, top ads). Login or a read key, like every other GET.

## Caveats

- Spend, purchases and revenue are what Meta reports (all customers). For Upstack new-customer numbers join `analytics.meta_ad_daily` on `ad_id`.
- An ad whose creative lists several links appears under each page with its full spend; do not add spend across pages.
- Variants of one page by query string are separate rows only when the parameter changes which page loads; tracking parameters (`utm_*`, `fbclid`, `trybe`, and others listed in `TRACKING_PARAMS`) are dropped. Two addresses that redirect to one page (for example `lonvera.com/pages/lonvera-grassfed-beef-liver-landing-a`, which redirects to `try-beef-liver`) stay two rows, with `final_url` showing the redirect.
- The window is the last N Pacific calendar days including today, which is a partial day.

---

# The Landing pages view (`/landing-pages`)

New customers only. No customer, order or revenue is traced to an ad. Navigation: Performance, then Landing pages.

The page: a date picker (opens on 7 days); headline spend, new customers, CPA, cost per visitor, revenue, ROAS; one collapsible table product, checkout (actual orders); a Pages table product, checkout, page (Upstack people); a day-by-day table (days as columns); a checkout test card per product; link routing behind "Where traffic goes".

| Section | API | Code |
|---|---|---|
| Headline, table, by day | `GET /api/landing-pages/summary?window=\|from&to` | `app/landing_view.py` |
| Checkout test (from 2026-12-02 17:36 Pacific) | `GET /api/landing-pages/test` | `app/landing_test.py` |
| Routing map | `GET /api/landing-pages/routing` | `app/landing_test.py` |

## Sources and rules

| Figure | Source |
|---|---|
| Headline new customers and revenue | `analytics.orders_daily` |
| Headline spend | `analytics.meta_ad_daily` plus `google_daily` |
| Product and checkout orders and revenue | `landing_new_orders` (by product bought, by checkout used) |
| Page results (Pages table) | `landing_funnel`: Upstack person-linked funnels (below). The summary payload still carries the older page rows (store orders by first page); the view no longer shows them |
| Visits, add to cart, checkout started | `page_visits_daily` (Upstack distinct sessions by path), `etl.page_visits` |
| Spend by page | each ad's Meta spend split by where its visits landed, `page_ad_visits` (same job); ads with no such visit are "Spend not matched to a page"; Google is its own row |

CPA = spend / new customers; ROAS = new-customer revenue / spend; cost per visitor = spend / visits. A session on two pages counts on both. Blank means unknown; the reason is on hover. Visit totals are blank when visits are not loaded for every day of the range.

Checkout of a page = observed, per day: `page_checkout_daily` (`etl.landing_funnel`) holds how many of the page's visitors went on to a Checkout Champ checkout address and to a Shopify `initiate_checkout` on lonvera.com (asked one page and one day at a time; Upstack's day-by-day trend view counts a person only once per range). Nightly the last 3 days; `python -m etl.landing_funnel --checkouts-only` re-pulls history and resumes. 70% on one side with 5 or more starters names the day, otherwise it is mixed or filled from a named day within 7 days; no buy-button list is kept. The Breakdown card divides each page's visits and spend between the checkouts by day. The projection card works on any range: a product's day counts when at most 10% of its visits are unclear, a checkout counts on a day when it had 10% or more of them, and each row prints the days it used.

## Page results (Upstack people), `etl.landing_funnel`, migration 294

One source for both checkouts: Upstack `/api/query-funnel`, same visitor, 1 day window, purchase step limited to new customers (`orders.customer_type in [new_customer]`; the `equals` operator is rejected by the API). Visitors = people who viewed the page. Checkout started = `initiate_checkout` (Shopify pages) or a view of `/<bl|vb|bf>/checkout(-a|-b)` (Checkout Champ pages, which send no checkout event). Add to cart: Shopify pages only. A page that used both checkouts in a range gets no add to cart or checkout started, and sits outside the checkout groups. No revenue per funnel exists in the API, so no AOV or ROAS per page.

Person counts are not additive, so only set ranges are stored (1, 7, 14, 30, 60, 90 days, month to date, whole weeks and months); group rows are their own funnels (unique people). 90 days is the API limit for person-linked funnels; 30 queries a minute (the job paces at 25). Pages under 50 sessions in a range get no row of their own. A buyer who saw two pages counts on both.

CPA = the page's placed ad spend / new-customer purchases. Coverage line = Upstack buyers reached from any landing page, split by `orders.source_name` (web = Shopify), against actual new-customer orders per checkout. No order is traced to an ad.

## Checkout test rules

Whole Pacific days from 2026-12-03 up to the last day complete in both orders and spend. Visitors: `ccnew` k / s for the two sides, `new` a / b / c for pages under a page split. Orders: Checkout Champ side = every Checkout Champ first order of the product (other pages feed it too; the page shows how many); Shopify side = online store first orders whose landing path is a test page and carry its `lvr` tag. Verdict "Too early" until each side has 50 orders and 7 whole days; then a two-proportion z-test at 5%. Also shown: 95% confidence interval, Welch test on revenue per visitor, sample-ratio check, visitors needed for 80% power at a 15% relative difference.

## Backfill (run once after deploy; safe to repeat)

Page results: `railway run -s etl sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.landing_funnel --backfill'` (after `page_visits`; about an hour or more).

From a laptop in the linked repository, after the deploy has applied migrations 292 and 293:

```
railway run -s etl sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.page_visits --days 120'
railway run -s etl sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.landing_pages --no-pages'    # ad to page map
DATABASE_PUBLIC_URL="$(railway run -s etl printenv DATABASE_PUBLIC_URL)" railway run -s feeds sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.landing_orders --days 120'
```

The orders pull needs the `feeds` service's ExpandFi login, and `feeds` has no public database address, hence the third form. If it is not run by hand, the first nightly `feeds` run pulls the 120 days itself.

Until these have run the page shows blanks. `--dry-run` on each writes no data.
