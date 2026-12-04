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

One funnel table for all products and one each for Beef Liver, Vital Bull and Boneflex (Vita Belle counts in the total only). Metrics are rows, Pacific days are columns, then a window total (counts and money summed first, ratios from the sums). Upstack only: no Shopify or Checkout Champ database. The page reads `lp_funnel_daily` (migration 303) and never calls Upstack; `app/lp_funnel_view.py` builds the payload for `GET /api/landing-pages/summary?window=|from&to`.

Rows: Spend, Sessions, Cost per session, Add to carts, Add to cart rate (ATC / sessions), Cost per add to cart, Checkout starts, Session to checkout, Add to cart to checkout, Purchases, Checkout to purchase, Session to purchase, CPA, ROAS.

## Definitions (`etl/lp_funnel.py`)

* **Spend.** All products: `channel.spend`. A product: that day's `channel.spend` x the product's named Meta spend / all named Meta spend, from `meta.spend` by campaign and ad set. The product is read from the ad set name, then the campaign name. Google and mixed-product ad sets are therefore shared out in proportion.
* **Sessions.** `/api/query-funnel`, `link=session`, page_view on the product's landing paths, all in one query (`landing_funnel.plan` product and total levels, checkout addresses excluded).
* **Add to carts.** Session-linked, then `add_to_cart`. On Checkout Champ this mostly records the checkout page loading.
* **Checkout starts.** Session-linked, then Shopify `initiate_checkout` on lonvera.com, plus (asked separately) the Checkout Champ checkout page view.
* **Purchases.** New customers only, visitor link, 1 day window.
* **CPA** = spend / purchases. **ROAS** = purchases x the day's store-wide `orders.new_customer_total_aov` / spend.

## By checkout and same day (migration 304)

* **By checkout** (`lp_funnel_checkout_daily`): each funnel table is repeated for Shopify, Checkout Champ and No checkout identified. A page's checkout is `landing_view.Checkouts(page_checkout_daily).over(path, day, day)` (5 or more starters, 70% on one side, else filled from a named day within 7). A product's daily spend is split over its page groups by share of sessions; all products = the union of paths, spend = the products' added up. **From Dec 1 2026 a page with no checkout identified counts as Shopify and there is no third group** (Josh’s read, not verified from the pages). Before Dec 1, a page still unnamed is looked at again by session: its checkout starts within the same session over the last 7 days (3 or more, 70% on one side). Pages that send very few people to any checkout, or both, stay in the third group.
* **Order value by checkout**: Upstack can filter new-customer order value by order source (web = Shopify checkout), not by product within it, so every product’s Shopify (or Checkout Champ) table carries the same value, and its ROAS uses it. "Both" tables use the store-wide value.
* **All traffic, same day** (`lp_store_daily`): spend; landing, other and all sessions; cost per landing page session and per session; new customers, their revenue, new customers per session, order value, CPA, ROAS. Orders are not linked to sessions.

## Columns

`?group=day|week|month` (the Days / Weeks / Months control): Monday weeks or calendar months, counts summed and ratios taken from the sums; a short one shows its day count. Today stays its own column.

## Pull latest now

`POST /api/landing-pages/refresh` starts one pull of today in a background thread of the web service (app/lp_refresh.py, about 2 minutes, one at a time, not within 3 minutes of the last good one); `GET` says whether it runs. Job `lp_funnel_today` in etl_runs.

## Runs

Nightly on the etl service: the last 3 days. Hourly on the live service: `--today` (shown as its own column, not in the total). Backfill, one day per set of requests (Upstack allows 30 funnel queries a minute): `python -m etl.lp_funnel --since 2026-11-01`.

The checkout test and routing endpoints (`/api/landing-pages/test`, `/routing`, `app/landing_test.py`) remain; the page no longer shows the routing map. Its top card, Where traffic goes, is the share for all products together (its own counted sessions, a session once per checkout) and each product's share of landing page sessions by checkout (today so far, and the selected range). `etl.landing_funnel` is no longer scheduled; its tables keep what they hold.


## Own pages only (Josh 2026-12-04)

In the Where traffic goes card and the funnel tables a product counts only landing pages whose address names it and whose checkout is determined (observed that day, else the page's starts of the last 7 days, else the redirect's setting, else 90% of every checkout start ever seen from the page). The home page, ad-assigned shared pages, pages using both checkouts and undetermined pages are not counted. Spend is counted in full. The store table still counts all landing pages. This replaces the Dec 1 rule that sent unidentified pages to Shopify.

From Dec 1 2026 a page the redirect sends to takes the redirect's checkout, even if its visitors reached both.
