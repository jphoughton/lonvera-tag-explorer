"""ExpandFi warehouse feeds (merchant 1452, read-only): Amazon sales and Ads by day, new-customer revenue by product (Shopify first orders), and Amazon
units by product. Server-side ports of the desktop jobs: `amazon_daily.py` (lonvera-sync-main: tabs `Amazon - Daily` and `Amazon - Product Daily`) and
`product_daily_sync.py` + `nc_core.py` (lonvera_nc_product: tab `NC Rev - By Product`). Same SQL, same rules, same columns; only the window is explicit
(since..until) instead of "the last 1,100 days".

Transport (since 2026-12-10): ExpandFi retired the MCP tool `readonly_db_connection` (a 30-minute Postgres login) and runs the SQL itself. `Warehouse.query(stmt,
params)` keeps its old contract (list of tuples with the Python types psycopg would have returned) but now:
  1. renders the psycopg-style statement (`%(since)s`, `= ANY(%(channels)s)`) into ONE literal SQL string client-side (`render_sql`);
  2. sends it with the MCP tool `run_query`, polls `get_query` (never re-running a queued or running statement) and reads the rows from the inline preview
     (`complete_inline`) or from the single-use csv.gz behind `download_query_result`;
  3. types the values: the MCP returns text only (column NAMES, no types), so after a non-empty result one cheap probe statement asks Postgres for the type OID of
     every output column (`pg_typeof` over a join that is constant-false, so the statement body is not executed again) and each value is parsed by psycopg's own
     text loader for that OID: date, timestamptz, numeric -> Decimal, int, float, bool, jsonb -> dict/list, arrays, NULL -> None, exactly as before;
  4. never accepts a partial result: a failed / cancelled / expired query, `truncated`, or a row count that does not match raises FeedError (nothing is written);
     a result past the row or byte cap is re-fetched in ORDER BY / LIMIT / OFFSET pages instead.
Refusals `rate_limited`, `too_many_running` and `busy` are retried with bounded backoff (ctx.sleep); queries run serially.

Credential: one login per run. `get_warehouse(ctx)` refreshes the stored OAuth login (etl.feeds.expandfi_auth, one refresh at a time under a Postgres advisory
lock because the refresh token rotates) and keeps the MCP client in `ctx.cache` so every feed of the run shares it; an access token that expires mid-run (about an
hour) is refreshed once and the call continued. No token, download link or session id is printed, logged or stored; errors pass through scrub(). A failed login or
query raises (AuthError / FeedError / FeedEmpty): nothing is written, the feed goes stale and the attempt is logged, never a row of zeros.

Rules replicated from the desktop jobs:
  amazon        sales.purchase_date basis, sales_channel in (Amazon.com, Amazon.com B2B) joined to customers (inner join, as the desktop query does);
                new customer = purchase_date equals customers.cohort_day; Ads = amazon_ads_campaign_data de-duplicated v3 > v2 > v1 per campaign-day
                (raw is about 1.3x high); a missing revenue or Ads result aborts the pull (the desktop job aborts without touching the sheet).
  units_amazon  sales.quantity_shipped by product (SKU prefix first, product-name fallback, 'Liver' checked last because Vital Belle's title says
                "Bovine Liver"); 'Other' is not stored (the inventory module ignores it).
  nc_product    Shopify first order per customer (shopify_customer_id, else lower(email); earliest processed_at then id), dated on its Pacific processed_at
                day; test orders and orders without priced lines are skipped after the first order is chosen; revenue = total_price split across the order's
                product lines by net line price (price x quantity - discount); NC orders = orders whose largest product line is that product (chosen before
                Vital Belle, Vital Flow and unmatched SKUs are rolled into Other).
"""
from __future__ import annotations

import collections
import csv
import dataclasses
import datetime as dt
import decimal
import gzip
import hashlib
import io
import re
import uuid
from typing import Any, Callable, Protocol

from psycopg import sql

from . import expandfi_auth as auth
from .common import AuthError, Ctx, FeedEmpty, FeedError, Span, log, num, round2, scrub
from .feed import Feed, Metric

CACHE_KEY = "expandfi.warehouse"
SALES_CHANNELS = ["Amazon.com", "Amazon.com B2B"]
NC_PRODUCTS = ("VitaBull", "Beef Liver", "Boneflex", "Other")            # tab 'NC Rev - By Product': Vital Belle / Vital Flow / unmatched roll into Other
LOCK_WAIT_S = 120
# Product label (sheet 'Amazon - Product Daily') -> the slug the inventory module stores. Kept in step with
# app.projection.inventory_demand.constants.HEADER_PRODUCT by a test; 'Other' is deliberately absent.
AMAZON_SLUG = {"Vital Bull": "bull", "Beef Liver": "liver", "Boneflex": "boneflex", "Vital Belle": "belle", "Vital Flow": "flow"}

RETRY_REFUSALS = {                                   # refusal code -> backoff seconds per attempt (the last value repeats); bounded by REFUSAL_TRIES
    "rate_limited": (300,), "too_many_running": (10, 20, 30), "busy": (60,)}
# ExpandFi allows 60 run_query calls per hour per login: a rate_limited refusal means wait for the hour to roll, so it waits in 5 minute steps for up to 65 minutes
# (13 waits, 14 tries); the other refusals clear in seconds.
REFUSAL_TRIES = {"rate_limited": 14, "too_many_running": 8, "busy": 8}
MAX_REFUSAL_TRIES = max(REFUSAL_TRIES.values())
POLL_DELAYS = (1, 2, 3, 5, 5, 8, 10)                 # seconds between get_query polls; the last value repeats
POLL_SLACK_S = 180                                   # wait this long beyond the statement timeout the server reports before giving up
DEFAULT_STATEMENT_TIMEOUT_S = 600
MAX_PAGE_SHRINKS = 5


# ---------------------------------------------------------------------------------------------------------------- statement rendering

_PARAM = re.compile(r"%(?:%|\((\w+)\)s)")
_BAD_PCT = re.compile(r"%(?!\(\w+\)s)")            # searched in the text with every `%%` removed


def literal(v: Any) -> str:
    """One Python value as a SQL literal that is safe whatever standard_conforming_strings says (backslashes force the E'' form)."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(int(v))
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return "'" + ("NaN" if v != v else ("Infinity" if v > 0 else "-Infinity")) + "'::float8"
        return repr(v)
    if isinstance(v, decimal.Decimal):
        if not v.is_finite():
            return "'NaN'::numeric"
        return format(v, "f")
    if isinstance(v, str):
        if "\x00" in v:
            raise FeedError("expandfi: a query parameter contains a NUL character")
        if "\\" in v:
            return "E'" + v.replace("\\", "\\\\").replace("'", "''") + "'"
        return "'" + v.replace("'", "''") + "'"
    if isinstance(v, dt.datetime):                                     # before date: datetime is a date
        return f"TIMESTAMPTZ '{v.isoformat()}'" if v.tzinfo else f"TIMESTAMP '{v.isoformat()}'"
    if isinstance(v, dt.date):
        return f"DATE '{v.isoformat()}'"
    if isinstance(v, uuid.UUID):
        return f"'{v}'::uuid"
    if isinstance(v, (list, tuple)):
        return "'{}'" if not v else "ARRAY[" + ", ".join(literal(x) for x in v) + "]"
    if isinstance(v, sql.Composable):
        return v.as_string()
    raise FeedError(f"expandfi: cannot render a {type(v).__name__} as a SQL literal")


def render_sql(stmt: str | sql.Composable, params: Any = None) -> str:
    """The statement with its parameters inlined. params None: the text is sent as is (psycopg leaves `%` alone then); a mapping: every `%(name)s` is replaced
    by its literal and `%%` becomes `%`, as psycopg would do it; anything else with a `%` raises."""
    text = stmt.as_string() if isinstance(stmt, sql.Composable) else stmt
    if params is None:
        return text
    if not isinstance(params, dict):
        raise FeedError("expandfi: query parameters must be a mapping of named parameters")
    if _BAD_PCT.search(text.replace("%%", "")):
        raise FeedError("expandfi: the statement holds a '%' that is neither '%%' nor a named parameter")

    def sub(m: re.Match) -> str:
        if m.group(1) is None:
            return "%"
        if m.group(1) not in params:
            raise FeedError(f"expandfi: no value for parameter {m.group(1)}")
        return literal(params[m.group(1)])
    return _PARAM.sub(sub, text)


# ---------------------------------------------------------------------------------------------------------------- results and typing

@dataclasses.dataclass
class RawResult:
    """What the server returned for one statement: output column names and every value as Postgres text (None = NULL)."""
    columns: list[str]
    rows: list[list[str | None]]
    truncated: bool = False


class Transport(Protocol):
    def run(self, sql_text: str) -> RawResult: ...


def _loader_for(oid: int):
    from psycopg import adapters, pq
    cls = adapters.get_loader(oid, pq.Format.TEXT)
    return cls(oid, None) if cls else None


def coerce_rows(raw: list[list[str | None]], oids: list[int]) -> list[tuple]:
    """Text rows -> tuples of the Python types psycopg returns for these type OIDs (unknown types stay str)."""
    loaders = [_loader_for(o) for o in oids]
    out = []
    for r in raw:
        if len(r) != len(oids):
            raise FeedError(f"expandfi: a result row has {len(r)} values for {len(oids)} columns")
        try:
            out.append(tuple(None if v is None else (ld.load(v.encode()) if ld else v) for v, ld in zip(r, loaders)))
        except Exception as e:                                                       # noqa: BLE001
            raise FeedError(scrub(f"expandfi: a result value could not be read as its column type ({type(e).__name__}: {e})", 200)) from None
    return out


def type_probe_sql(sql_text: str, ncols: int) -> str:
    """One row holding the type OID of each output column of the statement. The statement sits on the null-extended side of a constant-false LEFT JOIN, which
    Postgres replaces by an empty relation without running it; the column alias list names the columns by position, so duplicate or odd names do not matter."""
    body = sql_text.strip().rstrip(";")
    names = [f"c{i}" for i in range(ncols)]
    sel = ", ".join(f"pg_typeof(q.{n})::oid::int4" for n in names)
    return f"SELECT {sel} FROM (SELECT 1) AS one LEFT JOIN ({body}) AS q({', '.join(names)}) ON false"


def shape_hash(stmt_template: str, columns: list[str]) -> str:
    """The identity of a statement shape: its text with the %(name)s markers (not the parameter values) and its output column names."""
    return hashlib.sha256((stmt_template + "\0" + "\x1f".join(columns)).encode()).hexdigest()


class TypeCache(Protocol):
    def get(self, shape: str) -> list[int] | None: ...
    def put(self, shape: str, oids: list[int]) -> None: ...
    def drop(self, shape: str) -> None: ...


class DbTypeCache:
    """expandfi_type_cache (migration 310). Never fatal: any database problem means a miss, and the type is probed as before."""

    def __init__(self, url: str):
        self.url, self._rows = url, None

    def _load(self) -> dict:
        if self._rows is None:
            self._rows = {}
            try:
                import psycopg
                with psycopg.connect(self.url, connect_timeout=15) as c:
                    self._rows = {r[0]: list(r[1]) for r in c.execute("SELECT shape, oids FROM expandfi_type_cache")}
            except Exception as e:                                                   # noqa: BLE001
                log(f"expandfi: type cache not readable ({type(e).__name__}), probing types")
        return self._rows

    def _write(self, stmt: str, args: tuple) -> None:
        try:
            import psycopg
            with psycopg.connect(self.url, connect_timeout=15) as c:
                c.execute(stmt, args)
        except Exception as e:                                                       # noqa: BLE001
            log(f"expandfi: type cache not writable ({type(e).__name__})")

    def get(self, shape: str) -> list[int] | None:
        return self._load().get(shape)

    def put(self, shape: str, oids: list[int]) -> None:
        self._load()[shape] = list(oids)
        self._write("INSERT INTO expandfi_type_cache (shape, oids) VALUES (%s, %s) ON CONFLICT (shape) DO UPDATE SET oids = EXCLUDED.oids", (shape, list(oids)))

    def drop(self, shape: str) -> None:
        self._load().pop(shape, None)
        self._write("DELETE FROM expandfi_type_cache WHERE shape = %s", (shape,))


class Warehouse:
    """Read-only SQL against the ExpandFi warehouse (merchant 1452) through a Transport. `query` returns list[tuple] typed like psycopg's own results."""

    def __init__(self, transport: Transport, sleep: Callable[[float], None] = lambda s: None, type_cache: "TypeCache | None" = None):
        self._t, self._sleep = transport, sleep
        self.queries = 0
        self.probes = 0
        self._types: dict[tuple, list[int]] = {}
        self._cache = type_cache

    def _oids(self, key: str, sql_text: str, columns: list[str], fresh: bool = False) -> list[int]:
        """Column type OIDs of a statement shape: this run's memory, then the persistent cache, then one probe query (stored for the next run)."""
        k = (key, len(columns))
        shape = shape_hash(key, columns)
        if fresh:
            self._types.pop(k, None)
            if self._cache is not None:
                self._cache.drop(shape)
        if k not in self._types:
            cached = self._cache.get(shape) if self._cache is not None else None
            if cached is not None and len(cached) == len(columns):
                self._types[k] = cached
            else:
                self.queries += 1
                self.probes += 1
                probe = self._t.run(type_probe_sql(sql_text, len(columns)))
                if probe.truncated or len(probe.rows) != 1 or len(probe.rows[0]) != len(columns) or any(v is None for v in probe.rows[0]):
                    raise FeedError("expandfi: the column types of the result could not be determined")
                self._types[k] = [int(v) for v in probe.rows[0]]
                if self._cache is not None:
                    self._cache.put(shape, self._types[k])
        return self._types[k]

    def _paged(self, sql_text: str, first: RawResult) -> RawResult:
        """The statement was cut at a server cap: fetch it again as ORDER BY 1..N LIMIT/OFFSET pages (deterministic, whole rows) and stitch them."""
        n = len(first.columns)
        body = sql_text.strip().rstrip(";")
        order = ", ".join(str(i + 1) for i in range(n))
        size, shrinks, offset, rows = max(1, int(len(first.rows) * 0.8)), 0, 0, []
        while True:
            page = self._t.run(f"SELECT * FROM ({body}) AS p ORDER BY {order} LIMIT {size} OFFSET {offset}")
            self.queries += 1
            if page.truncated:
                shrinks += 1
                if shrinks > MAX_PAGE_SHRINKS or size <= 1:
                    raise FeedError("expandfi: the result is too large to page within the server's caps; narrow the window")
                size = max(1, size // 2)
                continue
            rows += page.rows
            if len(page.rows) < size:
                return RawResult(first.columns, rows)
            offset += size

    def query(self, stmt: str | sql.Composable, params: Any = None) -> list[tuple]:
        key = stmt.as_string() if isinstance(stmt, sql.Composable) else stmt
        sql_text = render_sql(stmt, params)
        self.queries += 1
        res = self._t.run(sql_text)
        if res.truncated:
            res = self._paged(sql_text, res)
        if not res.rows:
            return []
        try:
            return coerce_rows(res.rows, self._oids(key, sql_text, res.columns))
        except FeedError:
            if self._cache is None:
                raise
            return coerce_rows(res.rows, self._oids(key, sql_text, res.columns, fresh=True))     # a stale cached type: probe again, once


# ---------------------------------------------------------------------------------------------------------------- MCP transport (run_query / get_query / download_query_result)

def _refusal(text: str) -> str | None:
    t = (text or "").lower()
    return next((c for c in RETRY_REFUSALS if c in t), None)


class McpTransport:
    """Runs one statement at a time through the ExpandFi MCP. `relogin` returns a new, initialized McpClient with a fresh access token (called at most once per
    request when the token is rejected)."""

    def __init__(self, ctx: Ctx, mcp: Any, relogin: Callable[[], Any] | None = None, merchant_id: int = auth.MERCHANT_ID):
        self.ctx, self.mcp, self._relogin, self.merchant_id = ctx, mcp, relogin, merchant_id
        self.limits: dict = {}
        self.submitted = 0                                                           # run_query calls ExpandFi accepted this run (its quota counts these)

    def _call(self, name: str, args: dict) -> Any:
        try:
            return self.mcp.call_tool(name, args)
        except AuthError:
            if self._relogin is None:
                raise
            log("expandfi: access token rejected mid-run, refreshing once")
            self.mcp = self._relogin()
            return self.mcp.call_tool(name, args)                                    # a second rejection propagates as AuthError

    def _start(self, sql_text: str) -> int:
        last, refused = "", {}
        for attempt in range(MAX_REFUSAL_TRIES):
            try:
                res = self._call("run_query", {"merchant_id": self.merchant_id, "sql": sql_text})
                err = res.get("error") or res.get("refusal") if isinstance(res, dict) else None
                text = err if isinstance(err, str) else (res if isinstance(res, str) else "")
                if isinstance(res, dict) and res.get("query_id") is not None and not err:
                    if isinstance(res.get("limits"), dict):
                        self.limits = res["limits"]
                    self.submitted += 1
                    return int(res["query_id"])
            except AuthError:
                raise
            except FeedError as e:
                text = str(e)
            code = _refusal(text)
            if code is None:
                raise FeedError(scrub(f"expandfi run_query: {text or 'no query_id returned'}", 240))
            last = code
            n = refused[code] = refused.get(code, 0) + 1
            if n >= REFUSAL_TRIES[code]:
                break
            delays = RETRY_REFUSALS[code]
            wait = delays[min(n - 1, len(delays) - 1)]
            if code == "rate_limited":
                log(f"expandfi: rate limited (60 queries per hour), waiting {int(wait)} s ({self.submitted} queries so far this run)")
            self.ctx.sleep(wait)
        raise FeedError(f"expandfi run_query: gave up after {sum(refused.values())} tries ({last})")

    def _wait(self, qid: int) -> dict:
        limit = int((self.limits.get("statement_timeout_seconds") or DEFAULT_STATEMENT_TIMEOUT_S)) + POLL_SLACK_S
        waited, i = 0.0, 0
        while True:
            st = self._call("get_query", {"query_id": qid})
            if not isinstance(st, dict):
                raise FeedError("expandfi get_query: unreadable answer")
            if isinstance(st.get("limits"), dict):
                self.limits = st["limits"]
            status = st.get("status")
            if status == "ready":
                return st
            if status in ("failed", "cancelled", "expired"):
                raise FeedError(scrub(f"expandfi query {status}: {st.get('error') or 'no detail'}", 240))
            if status not in ("queued", "running"):
                raise FeedError(f"expandfi get_query: unexpected status {status!r}")
            if waited >= limit:
                raise FeedError(f"expandfi: the query was still {status} after {int(waited)}s; gave up (it is not re-run)")
            d = POLL_DELAYS[min(i, len(POLL_DELAYS) - 1)]
            self.ctx.sleep(d)
            waited += d
            i += 1

    def _download(self, qid: int, columns: list[str], expect: int | None) -> list[list[str | None]]:
        last = ""
        for _ in range(3):                                                           # the link is single-use: a failed fetch asks for a fresh one
            info = self._call("download_query_result", {"query_id": qid})
            url = info.get("url") if isinstance(info, dict) else None
            if not url:
                raise FeedError("expandfi download_query_result: no link returned")
            try:
                r = auth._sess(self.ctx).request("GET", url, timeout=300)
            except Exception as e:                                                   # noqa: BLE001  (a network error text may hold the link)
                last = type(e).__name__
                continue
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"
                continue
            try:
                text = gzip.decompress(r.content).decode("utf-8")
            except (OSError, EOFError, UnicodeDecodeError, AttributeError):
                last = "unreadable file"
                continue
            csv.field_size_limit(max(int(self.limits.get("max_row_bytes") or 8_388_608), 1_000_000) * 2)
            rdr = csv.reader(io.StringIO(text, newline=""), quoting=csv.QUOTE_NOTNULL)
            head = next(rdr, None)
            if head != columns:
                raise FeedError("expandfi: the downloaded file's columns do not match the query's")
            return [row for row in rdr]
        raise FeedError(f"expandfi: the result file could not be downloaded ({last})")

    def run(self, sql_text: str) -> RawResult:
        qid = self._start(sql_text)
        st = self._wait(qid)
        columns = list(st.get("columns") or [])
        expect = st.get("row_count")
        if st.get("truncated"):
            rows = st.get("preview") or [] if st.get("complete_inline") else self._download(qid, columns, expect)
            return RawResult(columns, rows, truncated=True)
        if st.get("complete_inline"):
            rows = st.get("preview") or []
        else:
            rows = self._download(qid, columns, expect)
        if expect is not None and len(rows) != int(expect):
            raise FeedError(f"expandfi: the query reports {expect} rows but {len(rows)} were received; nothing used")
        for r in rows:
            if len(r) != len(columns):
                raise FeedError("expandfi: a result row does not match the column list; nothing used")
        return RawResult(columns, rows)


def _refresh_lock(app, ctx: Ctx):
    """Context manager: a Postgres session advisory lock so two processes never refresh the (rotating) ExpandFi token at once. Waits up to LOCK_WAIT_S."""
    class _L:
        def __enter__(self):
            waited = 0
            while not app.execute("SELECT pg_try_advisory_lock(hashtext('feeds.expandfi.refresh'))").fetchone()[0]:
                if waited >= LOCK_WAIT_S:
                    raise FeedError("expandfi: another process is refreshing the ExpandFi login; try again in a few minutes")
                ctx.sleep(5)
                waited += 5
            return self

        def __exit__(self, *exc):
            try:
                app.execute("SELECT pg_advisory_unlock(hashtext('feeds.expandfi.refresh'))")
            except Exception:                                                       # noqa: BLE001
                pass
            return False
    return _L()


def _login(ctx: Ctx) -> Any:
    """Stored login -> access token (one refresh, under the lock) -> an initialized MCP client. The two freshness gate calls the server asks for come first."""
    import psycopg
    key, url = ctx.require("FEEDS_ENC_KEY"), ctx.require("DATABASE_URL")
    with psycopg.connect(url) as app:
        with _refresh_lock(app, ctx):
            tokens = auth.access_token(app, ctx, key)
    mcp = auth.McpClient(ctx, tokens.access_token)
    mcp.initialize()
    for gate in ("get_docs_version", "get_skills_version"):
        try:
            mcp.call_tool(gate, {})
        except FeedError:
            pass                                                                     # advisory preconditions; run_query is what matters
    return mcp


def get_warehouse(ctx: Ctx) -> Warehouse:
    """The run's warehouse: opened once (one token refresh) and shared by every ExpandFi feed through ctx.cache.
    A failed login is remembered for the run, so the feeds after the first do not attempt another refresh of a token that was just rejected."""
    w = ctx.cache.get(CACHE_KEY)
    if w is None:
        failed = ctx.cache.get(CACHE_KEY + ".failed")
        if failed is not None:
            raise type(failed)(str(failed)) from None
        try:
            mcp = _login(ctx)
        except FeedError as e:
            ctx.cache[CACHE_KEY + ".failed"] = e
            raise
        w = ctx.cache[CACHE_KEY] = Warehouse(McpTransport(ctx, mcp, relogin=lambda: _login(ctx)), sleep=ctx.sleep,
                                           type_cache=DbTypeCache(ctx.env["DATABASE_URL"]) if ctx.env.get("DATABASE_URL") else None)
    return w


def log_budget(ctx: Ctx) -> None:
    """One line for the cron log: how many of ExpandFi's 60 queries per hour this process used."""
    w = ctx.cache.get(CACHE_KEY)
    if w is not None:
        log(f"expandfi: {getattr(w._t, 'submitted', w.queries)} queries this run ({w.probes} of them type probes)")


# ---------------------------------------------------------------------------------------------------------------- Amazon: sales and ads by day

REVENUE_SQL = """
    SELECT s.purchase_date::date AS day,
           COUNT(DISTINCT s.amazon_order_id) AS orders,
           SUM(s.quantity_shipped) AS units,
           ROUND(SUM(s.total_amount_usd)::numeric, 2) AS revenue_usd,
           COUNT(DISTINCT s.amazon_order_id) FILTER (WHERE s.purchase_date::text = c.cohort_day) AS nc_orders,
           ROUND(SUM(s.total_amount_usd) FILTER (WHERE s.purchase_date::text = c.cohort_day)::numeric, 2) AS nc_revenue
    FROM sales s
    JOIN customers c ON c.id = s.customer_id
    WHERE s.purchase_date BETWEEN %(since)s AND %(until)s
      AND s.sales_channel = ANY(%(channels)s)
    GROUP BY 1
    ORDER BY 1
"""

# v3 > v2 > v1 per campaign-day (the dedupe-ads-spend doctrine). The account has no amazon_ads_periods ledger, so the v1-fence clause is omitted, as in the desktop job.
ADS_SQL = """
    WITH ad_data_clean AS (
        SELECT campaign_id, date, api_report_type, api_version, cost_usd, sales_14d, clicks, impressions
        FROM amazon_ads_campaign_data
        WHERE date IS NOT NULL
          AND campaign_id IS NOT NULL
          AND api_report_type IN ('spCampaigns','sbCampaigns','sdCampaigns','sbvCampaigns')
          AND NOT (api_version = 'v1' AND api_report_type IN ('sbCampaigns','sdCampaigns'))
          AND date BETWEEN %(since)s AND %(until)s
    ),
    best_generation_per_campaign_date AS (
        SELECT campaign_id, date,
               MIN(CASE api_version WHEN 'v3' THEN 1 WHEN 'v2' THEN 2 WHEN 'v1' THEN 3 ELSE 9 END) AS best_rank
        FROM ad_data_clean
        GROUP BY campaign_id, date
    ),
    campaign_totals AS (
        SELECT cd.campaign_id, cd.date,
               SUM(cd.cost_usd) AS campaign_date_spend,
               SUM(cd.sales_14d) AS campaign_date_sales_14d,
               SUM(cd.clicks) AS campaign_date_clicks,
               SUM(cd.impressions) AS campaign_date_impressions
        FROM ad_data_clean cd
        JOIN best_generation_per_campaign_date b
          ON b.campaign_id = cd.campaign_id AND b.date = cd.date
         AND CASE cd.api_version WHEN 'v3' THEN 1 WHEN 'v2' THEN 2 WHEN 'v1' THEN 3 ELSE 9 END = b.best_rank
        GROUP BY cd.campaign_id, cd.date
    )
    SELECT date AS day,
           ROUND(SUM(campaign_date_spend)::numeric, 2) AS deduped_spend,
           ROUND(SUM(campaign_date_sales_14d)::numeric, 2) AS deduped_attr_sales_14d,
           SUM(campaign_date_clicks) AS deduped_clicks,
           SUM(campaign_date_impressions) AS deduped_impressions
    FROM campaign_totals
    GROUP BY 1
    ORDER BY 1
"""

AMAZON_COLS = ("day", "orders", "units", "revenue", "nc_orders", "nc_rev", "ad_spend", "attributed_sales", "clicks", "impressions")


def merge_amazon(rev_rows: list[tuple], ads_rows: list[tuple]) -> list[tuple]:
    """(day, orders, units, revenue, nc_orders, nc_rev) + (day, spend, attributed sales, clicks, impressions) -> one row per day, AMAZON_COLS order."""
    by_day: dict[dt.date, list[float]] = {}
    for day, orders, units, revenue, nc_orders, nc_rev in rev_rows:
        by_day[day] = [num(orders), num(units), round2(revenue), num(nc_orders), round2(nc_rev), 0.0, 0.0, 0.0, 0.0]
    for day, spend, attr, clicks, impressions in ads_rows:
        rec = by_day.setdefault(day, [0.0] * 9)
        rec[5], rec[6], rec[7], rec[8] = round2(spend), round2(attr), num(clicks), num(impressions)
    return [(d, *by_day[d]) for d in sorted(by_day)]


def pull_amazon(ctx: Ctx, span: Span) -> list[tuple]:
    w = get_warehouse(ctx)
    params = {"since": span.since, "until": span.until, "channels": SALES_CHANNELS}
    rev = w.query(REVENUE_SQL, params)
    if not rev:
        raise FeedEmpty("amazon: the revenue query returned no rows for the window; nothing written")
    ads = w.query(ADS_SQL, params)
    if not ads:
        raise FeedEmpty("amazon: the Ads query returned no rows for the window; nothing written (spend would read as zero)")
    rows = merge_amazon(rev, ads)
    last_rev = max(r[0] for r in rev)
    if last_rev > max(r[0] for r in ads):
        ctx.warn(f"amazon: Ads for {last_rev.isoformat()} not loaded yet (spend reads 0 on that day until the next run)")
    return rows


# ---------------------------------------------------------------------------------------------------------------- Amazon units by product

# SKU prefix first; product name only as a fallback; 'Liver' last because Vital Belle's listing title contains "Bovine Liver, Heart & Kidney".
PRODUCT_CASE_SQL = """
    CASE
        WHEN s.sku ILIKE 'LV-VBULL%%' THEN 'Vital Bull'
        WHEN s.sku ILIKE 'LV-BLC%%' THEN 'Beef Liver'
        WHEN s.sku ILIKE 'LV-BFLEX%%' THEN 'Boneflex'
        WHEN s.sku ILIKE 'LV-VBELLE%%' THEN 'Vital Belle'
        WHEN s.sku ILIKE '%%GN179001%%' THEN 'Vital Flow'
        WHEN s.product_name ILIKE '%%bull%%' THEN 'Vital Bull'
        WHEN s.product_name ILIKE '%%boneflex%%' THEN 'Boneflex'
        WHEN s.product_name ILIKE '%%flow%%' THEN 'Vital Flow'
        WHEN s.product_name ILIKE '%%belle%%' THEN 'Vital Belle'
        WHEN s.product_name ILIKE '%%liver%%' THEN 'Beef Liver'
        ELSE 'Other'
    END
"""

PRODUCT_SQL = f"""
    SELECT s.purchase_date::date AS day,
           {PRODUCT_CASE_SQL} AS product,
           COUNT(DISTINCT s.amazon_order_id) AS orders,
           SUM(s.quantity_shipped) AS units,
           ROUND(SUM(s.total_amount_usd)::numeric, 2) AS revenue_usd
    FROM sales s
    WHERE s.purchase_date BETWEEN %(since)s AND %(until)s
      AND s.sales_channel = ANY(%(channels)s)
    GROUP BY 1, 2
    ORDER BY 1, 2
"""

UNITS_COLS = ("location", "product", "day", "units", "source", "is_estimate")
UNITS_SOURCE = "expandfi-product-daily"                  # what the sheet-fed rows carry (etl.projection_inventory_demand.parse_product_daily)


def units_rows(product_rows: list[tuple]) -> list[tuple]:
    out = []
    for day, product, _orders, units, _rev in product_rows:
        slug = AMAZON_SLUG.get(str(product).strip())
        if slug is None:
            continue                                                                 # 'Other': not stored
        n = num(units)
        if n < 0:
            raise FeedError(f"amazon units: negative units on {day.isoformat()} ({product})")
        out.append(("amazon", slug, day, n, UNITS_SOURCE, False))
    return out


def pull_units_amazon(ctx: Ctx, span: Span) -> list[tuple]:
    rows = get_warehouse(ctx).query(PRODUCT_SQL, {"since": span.since, "until": span.until, "channels": SALES_CHANNELS})
    if not rows:
        raise FeedEmpty("amazon units: the product query returned no rows for the window; nothing written")
    out = units_rows(rows)
    if not out:
        raise FeedEmpty("amazon units: no row of the window belongs to a tracked product; nothing written")
    return out


# ---------------------------------------------------------------------------------------------------------------- new-customer revenue by product (Shopify)

def product_of(sku: str | None) -> str:
    s = sku or ""
    if s.startswith("LV-VBULL"):
        return "VitaBull"
    if s.startswith("LV-BLC180") or s == "DPCD1-GN180001":
        return "Beef Liver"
    if s.startswith("DPCD1-GN187001"):
        return "Boneflex"
    if s.startswith("LV-VBELLE"):
        return "Vital Belle"
    if s == "DPCD1-GN179001":
        return "Vital Flow"
    return "Other"


# The customer key is shopify_customer_id, else lower(email) (an empty string counts as missing); each customer's first order is the earliest
# (processed_at, id). processed_at is a UTC timestamp; the day is its Pacific date. Only first orders whose Pacific day is in the window are returned.
def _first_orders_sql(extra_select: str = "") -> str:
    """The first-order statement shared by nc_product (day) and nc_hourly (day and Pacific clock hour): one definition of 'new customer'."""
    return """
    WITH keyed AS (
        SELECT id, processed_at, COALESCE(NULLIF(shopify_customer_id, ''), NULLIF(lower(email), '')) AS ck
        FROM shopify_orders
        WHERE processed_at IS NOT NULL
    ),
    firsts AS (
        SELECT DISTINCT ON (ck) id, processed_at
        FROM keyed
        WHERE ck IS NOT NULL
        ORDER BY ck, processed_at, id
    )
    SELECT o.id,
           ((f.processed_at AT TIME ZONE 'UTC') AT TIME ZONE 'America/Los_Angeles')::date AS pt_day,""" + extra_select + """
           o.total_price,
           o.raw_data->>'test' AS test,
           (SELECT jsonb_agg(jsonb_build_object('sku', li->>'sku', 'p', li->>'price', 'q', li->>'quantity', 'd', li->>'total_discount'))
              FROM jsonb_array_elements(o.raw_data->'line_items') li) AS lines
    FROM firsts f
    JOIN shopify_orders o ON o.id = f.id
    WHERE ((f.processed_at AT TIME ZONE 'UTC') AT TIME ZONE 'America/Los_Angeles')::date BETWEEN %(since)s AND %(until)s
    ORDER BY 2, 1
"""


FIRST_ORDERS_SQL = _first_orders_sql()
# Same statement plus the Pacific wall-clock hour (0-23) of processed_at. On the 25-hour fall-back day both 1 a.m. hours read 1 (merged into one bucket).
FIRST_ORDERS_HOURLY_SQL = _first_orders_sql("\n           EXTRACT(hour FROM (f.processed_at AT TIME ZONE 'UTC') AT TIME ZONE 'America/Los_Angeles')::int AS pt_hour,")


def nc_rows(order_rows: list[tuple]) -> list[tuple]:
    """First orders (id, pacific day, total_price, test flag, line items) -> (day, product, nc_rev, nc_orders) rows, as the desktop job writes the tab."""
    out: dict[tuple, list[float]] = collections.defaultdict(lambda: [0.0, 0])
    for _oid, day, total, test, lines in order_rows:
        if test == "true" or not lines:
            continue
        net: dict[str, float] = collections.defaultdict(float)
        for li in lines:
            v = max(float(li.get("p") or 0) * float(li.get("q") or 0) - float(li.get("d") or 0), 0)
            net[product_of(li.get("sku"))] += v
        sn = sum(net.values())
        if sn <= 0:
            continue
        prim = max(net, key=net.get)                                             # the largest line, chosen before the roll-up into Other
        for p, v in net.items():
            out[(day, p)][0] += float(total) * v / sn
        out[(day, prim)][1] += 1
    merged: dict[tuple, list[float]] = collections.defaultdict(lambda: [0.0, 0])
    for (day, p), (rev, n) in out.items():
        p2 = p if p in NC_PRODUCTS else "Other"                                 # Vital Belle / Vital Flow / unmatched lines roll into Other
        merged[(day, p2)][0] += rev
        merged[(day, p2)][1] += n
    return [(d, p, round2(v[0]), float(v[1])) for (d, p), v in sorted(merged.items(), key=lambda kv: (kv[0][0], NC_PRODUCTS.index(kv[0][1])))]


def pull_nc_product(ctx: Ctx, span: Span) -> list[tuple]:
    rows = get_warehouse(ctx).query(FIRST_ORDERS_SQL, {"since": span.since, "until": span.until})
    if not rows:
        raise FeedEmpty("nc_product: no first orders in the window; nothing written")
    out = nc_rows(rows)
    if not out:
        raise FeedEmpty("nc_product: no priced first order in the window; nothing written")
    return out


# ---------------------------------------------------------------------------------------------------------------- new-customer revenue by Pacific hour (Shopify)

def nc_hourly_rows(order_rows: list[tuple]) -> list[tuple]:
    """First orders (id, pacific day, pacific hour, total_price, test flag, line items) -> (day, hour, nc_rev, nc_orders), sparse (only hours with an order).
    The same orders and the same revenue as nc_product: test orders and orders without priced lines are skipped, revenue = total_price (tax included,
    before refunds, like Upstack's new_customer_total_revenue), so the sum of a day's hours equals that day's nc_product total."""
    out: dict[tuple, list[float]] = collections.defaultdict(lambda: [0.0, 0])
    for _oid, day, hour, total, test, lines in order_rows:
        if test == "true" or not lines:
            continue
        net = sum(max(float(li.get("p") or 0) * float(li.get("q") or 0) - float(li.get("d") or 0), 0) for li in lines)
        if net <= 0:
            continue
        if not 0 <= int(hour) <= 23:
            raise FeedError(f"nc_hourly: hour {hour} outside 0-23 on {day}")
        rec = out[(day, int(hour))]
        rec[0] += float(total or 0)
        rec[1] += 1
    return [(d, h, round2(v[0]), int(v[1])) for (d, h), v in sorted(out.items())]


def pull_nc_hourly(ctx: Ctx, span: Span) -> list[tuple]:
    rows = get_warehouse(ctx).query(FIRST_ORDERS_HOURLY_SQL, {"since": span.since, "until": span.until})
    if not rows:
        raise FeedEmpty("nc_hourly: no first orders in the window; nothing written")
    out = nc_hourly_rows(rows)
    if not out:
        raise FeedEmpty("nc_hourly: no priced first order in the window; nothing written")
    return out


# ---------------------------------------------------------------------------------------------------------------- new customers by ship-to country (Shopify)

COUNTRY_CHUNK_DAYS = 90                               # a backfill is cut into windows that fit the warehouse's 150 s statement timeout

# Same first-order rule as nc_product / nc_hourly (customer key = shopify_customer_id, else lower(email); earliest processed_at then id, over ALL history), but the
# jsonb column is read only for the first orders whose Pacific day is inside the window, and only for two country codes and the test flag. Country = the ship-to
# address, else the billing address, else 'unknown'. Revenue = total_price (US dollars). A first order flagged as a test order is dropped (the customer is not counted),
# as in nc_product; unlike nc_product, an order without priced lines still counts (the rule here is "the customer's first order", whatever it holds).
NC_COUNTRY_SQL = """
    WITH keyed AS (
        SELECT id, processed_at, COALESCE(NULLIF(shopify_customer_id, ''), NULLIF(lower(email), '')) AS ck
        FROM shopify_orders
        WHERE processed_at IS NOT NULL
    ),
    firsts AS (
        SELECT DISTINCT ON (ck) id, processed_at
        FROM keyed
        WHERE ck IS NOT NULL
        ORDER BY ck, processed_at, id
    ),
    window_firsts AS (
        SELECT f.id, ((f.processed_at AT TIME ZONE 'UTC') AT TIME ZONE 'America/Los_Angeles')::date AS pt_day
        FROM firsts f
        WHERE ((f.processed_at AT TIME ZONE 'UTC') AT TIME ZONE 'America/Los_Angeles')::date BETWEEN %(since)s AND %(until)s
    )
    SELECT w.pt_day AS day,
           COALESCE(NULLIF(upper(btrim(o.raw_data->'shipping_address'->>'country_code')), ''),
                    NULLIF(upper(btrim(o.raw_data->'billing_address'->>'country_code')), ''),
                    'unknown') AS country_code,
           COUNT(*) AS new_customers,
           ROUND(SUM(COALESCE(o.total_price, 0))::numeric, 2) AS new_customer_revenue
    FROM window_firsts w
    JOIN shopify_orders o ON o.id = w.id
    WHERE COALESCE(o.raw_data->>'test', '') <> 'true'
    GROUP BY 1, 2
    ORDER BY 1, 2
"""
NC_COUNTRY_COLS = ("day", "country_code", "new_customers", "new_customer_revenue")


def _chunks(span: Span, days: int):
    d = span.since
    while d <= span.until:
        end = min(span.until, d + dt.timedelta(days=days - 1))
        yield Span(d, end)
        d = end + dt.timedelta(days=1)


def nc_country_rows(rows: list[tuple]) -> list[tuple]:
    """(day, country_code, customers, revenue) from the warehouse -> typed rows, one per (day, country), sorted."""
    out = [(day, str(cc), int(n), round2(rev)) for day, cc, n, rev in rows]
    out.sort(key=lambda r: (r[0], r[1]))
    return out


def pull_nc_by_country(ctx: Ctx, span: Span) -> list[tuple]:
    w, rows = get_warehouse(ctx), []
    for sp in _chunks(span, COUNTRY_CHUNK_DAYS):
        rows += w.query(NC_COUNTRY_SQL, {"since": sp.since, "until": sp.until})
    if not rows:
        raise FeedEmpty("nc_by_country_daily: no first orders in the window; nothing written")
    return nc_country_rows(rows)


# ---------------------------------------------------------------------------------------------------------------- sheet parser (units)

def sheet_rows_units_amazon(grid: list[list]) -> list[tuple]:
    from etl.projection_inventory_demand import parse_product_daily
    return [(r.location, r.product, r.day, r.units, r.source, r.is_estimate) for r in parse_product_daily(grid).rows]


# ---------------------------------------------------------------------------------------------------------------- feeds

# Tolerances absorb late-shipped orders (a B2B order can post to an old purchase day for about two weeks) and the nine-hour gap between the sheet's daily
# write and this pull; the definitions themselves were proven identical to the desktop SQL run at the same instant (see the dry-run notes in MODULE_feeds.md).
_MONEY = dict(abs_tol=50.0, rel_tol=0.01)
_COUNT = dict(abs_tol=2.0, rel_tol=0.02)


def _amazon_units_where(span: Span):
    """The window of the shared units table that this feed owns: its own location only (Revamp and international rows are other feeds')."""
    return sql.SQL("location = %s AND day >= %s"), ("amazon", span.since)


FEEDS = [
    Feed("amazon", "Amazon sales and ads (ExpandFi)", "expandfi", "proj_feed_amazon", "proj_feedx_amazon", AMAZON_COLS, ("day",), "day",
         pull=pull_amazon, days=21, stale_after=3, settle_days=14,
         metrics=(Metric("orders", **_COUNT), Metric("units", **_COUNT), Metric("revenue", **_MONEY), Metric("nc_orders", **_COUNT), Metric("nc_rev", **_MONEY),
                  Metric("ad_spend", 5.0, 0.005), Metric("attributed_sales", 5.0, 0.005), Metric("clicks", 5.0, 0.005), Metric("impressions", 200.0, 0.005)),
         sheet_tab="Amazon - Daily", sheet_parser=("etl.projection_pacing", "parse_amazon"),
         notes="Ads sales_14d matures for 14 days and late orders arrive for about two weeks, so the last 14 days are compared at 3x tolerance and never failed; "
               "the 21-day pull keeps days 15-21 (matured) refreshed for the strict comparison."),
    Feed("nc_product", "New-customer revenue by product (ExpandFi)", "expandfi", "proj_feed_nc_product", "proj_feedx_nc_product",
         ("day", "product", "nc_rev", "nc_orders"), ("day", "product"), "day", pull=pull_nc_product, days=14, stale_after=2, settle_days=2,
         metrics=(Metric("nc_rev", **_MONEY), Metric("nc_orders", **_COUNT)),
         sheet_tab="NC Rev - By Product", sheet_parser=("etl.projection_pacing", "parse_nc_product"),
         notes="Actual Shopify first orders, not Meta-attributed; Pacific days."),
    Feed("nc_hourly", "New-customer revenue by hour (ExpandFi)", "expandfi", "proj_feed_nc_hourly", "proj_feed_nc_hourly",
         ("day", "hour", "nc_rev", "nc_orders"), ("day", "hour"), "day", pull=pull_nc_hourly, days=35, stale_after=2, native=True,
         notes="Shopify first orders by Pacific day and clock hour (no sheet twin); feeds the hourly share curve of the 'NC revenue today' card. "
               "Window 35 days so the 30-closed-day curve stays current; the day sums tie to nc_product."),
    Feed("units_amazon", "Amazon units sold by product (ExpandFi)", "expandfi", "proj_units_daily", "proj_feedx_units_daily", UNITS_COLS,
         ("location", "product", "day"), "day", pull=pull_units_amazon, days=21, stale_after=3, settle_days=14,
         delete_where=_amazon_units_where, scope_where="location = 'amazon'", metrics=(Metric("units", **_COUNT),),
         sheet_tab="Amazon - Product Daily", sheet_parser=("etl.feeds.expandfi_feeds", "sheet_rows_units_amazon"),
         notes="Same pull as the sheet's Amazon - Product Daily: quantity_shipped by purchase day and product; 'Other' not stored."),
    Feed("nc_by_country_daily", "New customers by country (ExpandFi)", "expandfi", "nc_by_country_daily", "nc_by_country_daily", NC_COUNTRY_COLS, ("day", "country_code"), "day",
         pull=pull_nc_by_country, days=21, stale_after=3, native=True, non_fatal=True, history_start=dt.date(2024, 1, 1),
         notes="Shopify first orders by Pacific day and ship-to country (no sheet twin); feeds the Countries view. Same first-order rule as nc_product, revenue = total_price. "
               "Trailing 21 days per run; `python -m etl.feeds run --only nc_by_country_daily --backfill` loads everything from 2024-01-01 in 90-day windows."),
]
