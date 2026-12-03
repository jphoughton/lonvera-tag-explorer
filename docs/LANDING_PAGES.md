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

New customers only: orders, revenue, average order value, conversion rate, cost per new customer (CPA) and return on ad spend (ROAS) count a customer's first order. Navigation: Performance, then Landing pages.

| Section | API | Code |
|---|---|---|
| Routing map | `GET /api/landing-pages/routing` | `app/landing_test.py` |
| Checkout test (Checkout Champ against Shopify, from 2026-12-02 17:36 Pacific) | `GET /api/landing-pages/test?product=&spend=` | `app/landing_test.py` |
| Page table | `GET /api/landing-pages/performance?window=\|from&to&product=` | `app/landing_view.py` |
| Conversion rate, previous period, trends | `GET /api/landing-pages/conversion?by=&grain=&row=&product=` | `app/landing_conversion.py` |

## Sources

| Figure | Source | Table / address | Job (service) |
|---|---|---|---|
| Visits, add-to-cart visits | Upstack pixel, distinct sessions by path | `page_visits_daily` | `etl.page_visits` (etl, nightly, trailing 14 days) |
| New customers' orders, revenue, page, redirect tag, ad tags | ExpandFi warehouse `shopify_orders`, first order per customer | `landing_new_orders` | `etl.landing_orders` (feeds, nightly, trailing 14 days) |
| Which page each ad links to | Meta ad creatives, posts, previews | `landing_page_ads`, `landing_pages` | `etl.landing_pages --no-pages` (etl, nightly) |
| Meta spend, Upstack new-customer revenue and new customers | existing | `analytics.meta_ad_daily` | existing |
| Redirect shares | `shop.lonvera.com/__routes` | read when the page is opened | none |
| New visitors per split variant | `shop.lonvera.com/__visitors` (from 2026-12-02 only) | read when the page is opened | none |

`REDIRECT_BASE_URL` (default `https://shop.lonvera.com`) moves both redirect reads. Both are cached for a minute; when one does not answer the page says so and shows no numbers in its place.

## How things are attributed

* **Spend** goes to the page an ad links to. Ads with no known link, or linking to more than one page, are their own rows. Nothing is spread across pages. The only allocation is in the checkout test, where spend is split by the randomised redirect share and labelled as a projection.
* **Online store orders** go to the first page of the visit (Shopify's landing address). Orders that started elsewhere or have no address are their own rows.
* **Checkout Champ orders** carry no page. The page table places them by the destination of the ad named in `utm_content` / `utm_term`; the conversion section leaves them unplaced.
* **Visits** have no checkout, so there is no conversion rate by checkout. A lonvera.com page that also sold through Checkout Champ ads in a period has a blank rate for that period.
* **ROAS** is Upstack new-customer revenue divided by Meta spend, except in the checkout test, where it is Shopify first-order revenue per visitor divided by cost per visitor (labelled there).

## Checkout test rules

Whole Pacific days from 2026-12-03 up to the last day complete in both orders and spend. Visitors: `ccnew` k / s for the two sides, `new` a / b / c for pages under a page split. Orders: Checkout Champ side = every Checkout Champ first order of the product (other pages feed it too; the page shows how many); Shopify side = online store first orders whose landing path is a test page and carry its `lvr` tag. Verdict "Too early" until each side has 50 orders and 7 whole days; then a two-proportion z-test at 5%. Also shown: 95% confidence interval, Welch test on revenue per visitor, sample-ratio check, visitors needed for 80% power at a 15% relative difference.

## Backfill (run once after deploy; safe to repeat)

From a laptop in the linked repository, after the deploy has applied migration 292:

```
railway run -s etl sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.page_visits --days 120'
railway run -s etl sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.landing_pages --no-pages'    # ad to page map
DATABASE_PUBLIC_URL="$(railway run -s etl printenv DATABASE_PUBLIC_URL)" railway run -s feeds sh -c 'DATABASE_URL="$DATABASE_PUBLIC_URL" .venv/bin/python -m etl.landing_orders --days 120'
```

The orders pull needs the `feeds` service's ExpandFi login, and `feeds` has no public database address, hence the third form. If it is not run by hand, the first nightly `feeds` run pulls the 120 days itself.

Until these have run the page shows blanks. `--dry-run` on each writes no data.
