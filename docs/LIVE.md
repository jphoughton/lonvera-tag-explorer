# Live page (/live)

Today so far (Pacific days), aggregates only. Code: `app/live.py`, `app/static/js/pages/live.js`, migration 300.

| Tile | Source | How fresh (measured 2026-12-02, about 7:25 pm Pacific) |
|---|---|---|
| Visitors right now (last 10 minutes), sessions | Upstack pixel | events 1 to 2 minutes behind; pulled every 5 minutes |
| Sales, orders, new and returning customers, funnel | Upstack orders and pixel | order count equalled Shopify (417 = 417); an order was present at most 13 minutes after it was placed; pulled every 5 minutes |
| Orders by checkout (`orders.source_name`), hourly lines | Upstack | pulled every 10 minutes |
| Cities, order types | Upstack | pulled every 20 minutes |
| Meta spend, new customer ROAS | Upstack | spend trails about an hour (the 6 pm hour was still partial at 7:38 pm) |
| New visitors per checkout arm | shop.lonvera.com/__visitors | real time; pulled at most every 60 seconds |
| Sales by product | app tables `shopify_orders` (ExpandFi) | NOT live: loaded once a day; the page says so |

## Call budget

Nothing runs on a timer: a refresh starts only when `/api/live` is requested (the page asks every 45 seconds while open and visible).
Upstack: one refresh per 5 minutes at most, 4 queries at most, no retries, shared by all viewers and workers, so at most 48 calls an hour while watched and 0 otherwise.
Errors and rate limits stop the cycle and back off (5, 10, 20, 30 minutes, or Retry-After). Visitor counts: 60 calls an hour at most. Actual counts are in `live_calls` and at the foot of the page.

Partner keys cannot read `/api/live` (it is on `PARTNER_READ_BLOCKED`).

## Setup

The web service needs `UPSTACK_API_KEY` and `UPSTACK_PIXEL_ID` (Railway reference variables to the values the `etl` service holds). Without them the Upstack tiles are empty and the page says so.

## Not available

- Direct Shopify polling: no Shopify token exists on any service. A read-only `read_orders` token would give per-order timing and a live product split.
- A live split by product: Upstack has no product measure.
- A map.
