# NC conversion (/nc-conversion)

New-customer conversion rate and CPA by checkout. **Every number comes from Upstack only** (owner's instruction, 2026-12-03): never add Shopify, Checkout Champ or Meta API data to this page, including as a check.
Code: `app/nc_conversion.py` (GET /api/nc-conversion), `etl/nc_funnel.py`, table `nc_funnel_values` (only rows with source `upstack` are read).

## Numbers
- Conversion rate = Upstack new customers / Upstack people who reached that checkout. Orders over people, not the same person followed through.
- CPA = Meta ad spend (`meta.spend`) / new customers. All products only.
- Checkout Champ = a shop.lonvera.com address containing "checkout"; its orders are `orders.source_name` 322223865857. Shopify checkout = an address containing /checkouts/; source `web`.
- Reached, shipping, payment, visitors: Upstack people, counted per period as asked (they do not add across days). Never use the day-by-day trend view.
- Clicks = `meta.outbound_clicks`: clicks, not unique people.
- One product: Checkout Champ only (addresses /bl/, /vb/, /bf/). New customers = people who reached that checkout and bought as a new customer within 1 day. Spend and clicks by campaign name; campaigns naming no product count in All products only.

## Not measured
Upstack records no contact-entered, address, card-typed or Pay-click event (`add_contact_info`, `begin_checkout`, `checkout_started` return nothing).
Checkout Champ `add_to_cart` and `add_payment_info` fire when the page loads. `initiate_checkout` fires on only part of checkouts, so it is not a step. Shopify shipping and payment events undercount.

## Refresh
Nightly (`etl`, `python -m etl.nc_funnel`): the last 3 days' periods; spend, clicks and orders for 14 days. Hourly (`live`, `--today`): today's day column, labelled partial. Week and month columns end at the last full day.
