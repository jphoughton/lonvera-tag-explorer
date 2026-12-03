# NC conversion (/nc-conversion)

New-customer funnel, steps down, days / weeks / months across, by product and checkout. Code: `app/nc_conversion.py` (GET /api/nc-conversion), `etl/nc_funnel.py`, `etl/nc_funnel_load.py`, table `nc_funnel_values` (migration 301).

## Sources
| Row | Source | How it gets in |
|---|---|---|
| Ad spend | Upstack Meta feed (`upstack_channel_daily`); Meta's own beside it | nightly |
| Unique outbound clicks | Meta (`proj_feed_meta_reach`, `proj_feed_product_reach`) | nightly |
| Visitors, checkout reached, shipping, Shopify payment, Upstack new customers | Upstack | nightly, `etl.nc_funnel` |
| Actual new customers (anchor) | `shopify_orders`: first order, not test / cancelled / rebill / gift, total above 0 | nightly |
| Checkout Champ steps | Checkout Champ warehouse | by hand, `etl.nc_funnel_load` (the app has no login) |
| Shopify sessions reached / completed checkout | ShopifyQL `FROM sessions SHOW sessions_that_reached_checkout, sessions_that_completed_checkout TIMESERIES day` | by hand (no login) |

## Definitions
- Checkout Champ: tenant 6673, NEW_SALE orders by order_id, Eastern days, test cards excluded, first buyers only: no approved sale on an EARLIER, DIFFERENT order of the customer id (returning buyers known only to Shopify are not visible). The same order's own charge must not count as earlier: that mistake dropped about a third of the approved buyers on the first load (fixed 2026-12-03), distinct customers. Product as described below. Orders whose address moved to /upsell and express PayPal are kept.
  Contact = order record exists; address = city stored; ZIP = postal code stored; charge tried = offer sale, billing cycle 1; approved = success; upsell tried / approved = upsale among approved.
  Own "reached" = distinct IP + browser with a checkout page, all products only.
- Upstack people are counted per period as asked (they do not add across days), Pacific. "Reached" = a checkout page view. Never use the day-by-day trend view: it counts a person only on their first day of the range.
- Coverage: source count / actual orders over the same days, flagged when more than 10 points under the middle of earlier columns (20 orders or more).

Checkout Champ product of an order: the checkout address of sales_url (/bl/, /vb/, /bf/), else (address moved to an upsell page, or empty) the product bought; never funnel_name, which was "Beef Liver" for all three products until Sep 21. Orders with neither (about 1% of September) are in All products only.

## Not recorded
Pay button click and card entry (both checkouts); a contact-submitted event of its own; Checkout Champ payment info (the Upstack event fires at page load); address and ZIP on Shopify. Shopify shipping and payment events undercount.

## Hand load
`<dir>/champ.csv` and `<dir>/shopify_sessions.csv`, header `grain,period_start,data_to,product,checkout,source,step,value`; each load replaces that source.
`railway run -s etl -- python -m etl.nc_funnel_load --dir <dir>`
