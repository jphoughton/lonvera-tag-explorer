"""ExpandFi's server-run SQL transport (run_query / get_query / download_query_result): statement rendering, text -> Python type parity with psycopg, inline vs
download results, caps and paging, refusals and backoff, failed queries, row-count checks. No network: a FakeExpandfi plays the server; the type-parity tests run the
rendered SQL on the local test Postgres and read the text values back the way the server hands them out."""
from __future__ import annotations

import datetime as dt
import decimal
import json
import urllib.parse

import psycopg
import pytest
from psycopg import sql

from etl.feeds import expandfi_feeds as E
from etl.feeds.common import AuthError, FeedError, make_ctx
from feeds_helpers import FakeExpandfi, LocalPgTransport

D = dt.date
NOW = dt.datetime(2026, 11, 4, 20, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------------------------------------------------------- rendering

def test_render_inlines_named_params_as_literals_and_unescapes_double_percent():
    out = E.render_sql("SELECT * FROM t WHERE d BETWEEN %(a)s AND %(b)s AND c = ANY(%(ch)s) AND n ILIKE 'LV%%' AND k = %(k)s AND z IS NOT DISTINCT FROM %(z)s",
                       {"a": D(2026, 11, 1), "b": D(2026, 11, 3), "ch": ["Amazon.com", "Amazon.com B2B"], "k": 7, "z": None})
    assert out == ("SELECT * FROM t WHERE d BETWEEN DATE '2026-11-01' AND DATE '2026-11-03' AND c = ANY(ARRAY['Amazon.com', 'Amazon.com B2B']) AND n ILIKE 'LV%' "
                   "AND k = 7 AND z IS NOT DISTINCT FROM NULL")


def test_render_leaves_percent_alone_without_params_as_psycopg_does():
    assert E.render_sql("SELECT 'a%%b' LIKE '%x'") == "SELECT 'a%%b' LIKE '%x'"


def test_render_literals_for_every_type_the_callers_use():
    L = E.literal
    assert L("it's") == "'it''s'" and L("a\\b") == "E'a\\\\b'" and L("") == "''"
    assert L(True) == "TRUE" and L(0) == "0" and L(-5) == "-5" and L(1.5) == "1.5" and L(decimal.Decimal("1.50")) == "1.50"
    assert L(dt.datetime(2026, 11, 15, 8, 0, tzinfo=dt.timezone.utc)) == "TIMESTAMPTZ '2026-11-15T08:00:00+00:00'"
    assert L(dt.datetime(2026, 11, 15, 8, 0)) == "TIMESTAMP '2026-11-15T08:00:00'"
    assert L([1, 2]) == "ARRAY[1, 2]" and L([]) == "'{}'" and L(sql.Identifier("a")) == '"a"'
    with pytest.raises(FeedError, match="NUL"):
        L("a\x00b")
    with pytest.raises(FeedError, match="cannot render"):
        L(object())


def test_render_refuses_a_stray_percent_and_a_missing_parameter():
    with pytest.raises(FeedError, match="neither"):
        E.render_sql("SELECT %s", {"a": 1})
    with pytest.raises(FeedError, match="no value for parameter b"):
        E.render_sql("SELECT %(b)s", {"a": 1})


def test_a_hostile_string_parameter_cannot_break_out_of_its_literal(feeds_db):
    t = LocalPgTransport(feeds_db)
    nasty = "x'; DROP TABLE y; --\\' OR '1'='1"
    w = E.Warehouse(t)
    assert w.query("SELECT %(v)s::text AS v", {"v": nasty}) == [(nasty,)]
    assert w.query("SELECT %(v)s::text[] AS v", {"v": [nasty, "b"]}) == [([nasty, "b"],)]


# ---------------------------------------------------------------------------------------------------------------- type parity with psycopg

PARITY_SQL = """
    SELECT g AS i, (g * 1000000000000)::bigint AS big, (g * 1.25)::numeric(12,2) AS n, (g / 3.0)::float8 AS f, DATE '2026-12-01' + g AS d,
           TIMESTAMPTZ '2026-12-01 10:00:00+00' + (g || ' hours')::interval AS tz, TIMESTAMP '2026-12-01 10:00:00' + (g || ' minutes')::interval AS ts,
           (g %% 2 = 0) AS b, CASE WHEN g = 2 THEN NULL ELSE 'v' || g END AS t, '' AS empty, 'a,"b"' || chr(10) || 'c' AS tricky,
           ARRAY[g, g + 1] AS arr, ARRAY['x', 'y z']::text[] AS tarr, jsonb_build_object('k', g, 'l', jsonb_build_array(1, 2)) AS j,
           jsonb_build_array(jsonb_build_object('sku', 'S' || g, 'p', '9.99')) AS lines, 12345678901234567890.123456789::numeric AS bign, 'NaN'::numeric AS nan
    FROM generate_series(1, 3) g
    WHERE g >= %(lo)s
    ORDER BY 1
"""


def test_every_column_type_comes_back_exactly_as_psycopg_returns_it(feeds_db):
    params = {"lo": 1}
    with psycopg.connect(feeds_db, autocommit=True) as c:
        c.execute("SET TimeZone = 'UTC'")
        want = [tuple(r) for r in c.execute(PARITY_SQL, params).fetchall()]
    got = E.Warehouse(LocalPgTransport(feeds_db)).query(PARITY_SQL, params)
    assert len(got) == len(want) == 3
    for g, w in zip(got, want):
        assert g[:15] == w[:15] and [type(x) for x in g] == [type(x) for x in w]
        assert str(g[16]) == str(w[16]) == "NaN"
    assert isinstance(got[0][2], decimal.Decimal) and str(got[0][2]) == "1.25" and isinstance(got[0][3], float) and isinstance(got[0][0], int)
    assert got[0][5].tzinfo is not None and got[0][6].tzinfo is None and got[1][8] is None and got[0][9] == "" and got[0][10] == 'a,"b"\nc'
    assert got[0][14] == [{"sku": "S1", "p": "9.99"}] and got[0][11] == [1, 2] and got[0][12] == ["x", "y z"]


def test_an_empty_result_is_an_empty_list_and_costs_no_type_probe(feeds_db):
    t = LocalPgTransport(feeds_db)
    assert E.Warehouse(t).query("SELECT 1 AS a WHERE false") == [] and len(t.sql) == 1


def test_column_types_are_probed_once_per_statement_and_the_probe_does_not_run_the_statement(feeds_db):
    t = LocalPgTransport(feeds_db)
    w = E.Warehouse(t)
    stmt = "SELECT %(n)s::int AS a, now() AS ts"
    w.query(stmt, {"n": 1})
    w.query(stmt, {"n": 2})
    probes = [q for q in t.sql if "pg_typeof" in q]
    assert len(probes) == 1 and len(t.sql) == 3
    # the probe returns instantly even when the statement itself would sleep for a minute
    t2 = LocalPgTransport(feeds_db, statement_timeout_ms=3000)
    probe = E.type_probe_sql("SELECT pg_sleep(60) AS s, 1 AS a", 2)
    assert t2.run(probe).rows == [["2278", "23"]]                                      # void, int4


def test_duplicate_and_odd_column_names_are_typed_by_position(feeds_db):
    got = E.Warehouse(LocalPgTransport(feeds_db)).query("SELECT 1 AS x, 'a' AS x, now()::date, 2.50 AS \"Weird Name\"")
    assert got[0][0] == 1 and got[0][1] == "a" and isinstance(got[0][2], dt.date) and got[0][3] == decimal.Decimal("2.50")


# ---------------------------------------------------------------------------------------------------------------- the MCP transport against the fake server

def mcp_warehouse(fx, **kw):
    from etl.feeds.expandfi_auth import McpClient
    ctx = make_ctx(session=fx.session(), sleep=lambda s: kw.get("sleeps", []).append(s) if "sleeps" in kw else None, now_utc=NOW, today=D(2026, 11, 4))
    mcp = McpClient(ctx, "AT-1")
    mcp.initialize()
    fx.token = "AT-1"
    t = E.McpTransport(ctx, mcp)
    return E.Warehouse(t, sleep=ctx.sleep), t, ctx


def rows_of(n):
    return [[str(i), f"v{i}" if i % 3 else None, "" if i % 5 == 0 else "x"] for i in range(n)]


def test_a_small_result_comes_back_inline_and_typed():
    fx = FakeExpandfi(answer=lambda q: (["i", "t", "e"], rows_of(3)), oids=[23, 25, 25], polls=2)
    w, t, _ = mcp_warehouse(fx)
    assert w.query("SELECT 1") == [(0, None, ""), (1, "v1", "x"), (2, "v2", "x")]
    assert not fx.links and len(fx.sent_sql) == 2                                       # no download; the statement plus one type probe, each sent once
    assert t.limits["max_rows"] == 500000


def test_a_queued_or_running_query_is_polled_never_resubmitted():
    fx = FakeExpandfi(answer=lambda q: (["i"], [["1"]]), oids=[23], polls=4)
    w, _, _ = mcp_warehouse(fx)
    assert w.query("SELECT 1") == [(1,)]
    assert len([1 for n, _ in fx.tool_calls if n == "run_query"]) == 2                  # statement + probe, one run_query each
    assert len([1 for n, _ in fx.tool_calls if n == "get_query"]) >= 5 + 5


def test_a_large_result_is_downloaded_as_gzip_csv_with_null_and_empty_string_kept_apart():
    rows = rows_of(300)
    fx = FakeExpandfi(answer=lambda q: (["i", "t", "e"], rows), oids=[23, 25, 25], inline_rows=100)
    w, _, _ = mcp_warehouse(fx)
    got = w.query("SELECT 1")
    assert len(got) == 300 and got[0] == (0, None, "") and got[5] == (5, "v5", "") and got[3][1] is None and got[1] == (1, "v1", "x")
    assert fx.link_gets == 1 and not fx.links                                          # one fetch, link consumed


def test_the_download_link_is_never_in_an_error():
    fx = FakeExpandfi(answer=lambda q: (["i"], [[str(i)] for i in range(300)]), oids=[23])
    fx.fail_links = 3
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match="could not be downloaded") as e:
        w.query("SELECT 1")
    assert "query_results" not in str(e.value) and "link" not in str(e.value).replace("downloaded", "")
    assert fx.link_gets == 3                                                            # a fresh link each time, three tries


def test_a_download_retries_with_a_fresh_link_after_one_failure():
    fx = FakeExpandfi(answer=lambda q: (["i"], [[str(i)] for i in range(300)]), oids=[23])
    fx.fail_links = 1
    w, _, _ = mcp_warehouse(fx)
    assert len(w.query("SELECT 1")) == 300 and fx.link_gets == 2


def test_a_row_count_that_does_not_match_the_file_raises_and_nothing_is_returned():
    fx = FakeExpandfi(answer=lambda q: (["i"], [[str(i)] for i in range(300)]), oids=[23])
    orig = fx.tool_get_query

    def lying(a):
        d = orig(a)
        if d.get("row_count") is not None:
            d["row_count"] += 5
        return d
    fx.tool_get_query = lying
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match="reports 305 rows but 300"):
        w.query("SELECT 1")


@pytest.mark.parametrize("status", ["failed", "cancelled", "expired"])
def test_a_failed_cancelled_or_expired_query_raises_with_the_server_message(status):
    fx = FakeExpandfi(answer=lambda q: (["i"], []), polls=0)
    orig = fx.tool_run_query

    def run(a):
        r = orig(a)
        fx.q[r["query_id"]]["fail"] = status
        return r
    fx.tool_run_query = run
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match=f"query {status}.*does not exist"):
        w.query("SELECT * FROM nope")


def test_a_query_still_running_past_the_statement_timeout_gives_up_without_rerunning_it():
    fx = FakeExpandfi(answer=lambda q: (["i"], []), polls=10 ** 6, limits={"max_rows": 5, "statement_timeout_seconds": 5, "max_row_bytes": 100})
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match="still (queued|running) after"):
        w.query("SELECT 1")
    assert len(fx.sent_sql) == 1


@pytest.mark.parametrize("style", ["error", "dict"])
def test_rate_limit_busy_and_too_many_running_are_retried_with_backoff(style):
    sleeps: list = []
    fx = FakeExpandfi(answer=lambda q: (["i"], [["1"]]), oids=[23], refusals=["rate_limited", "too_many_running", "busy"], refusal_style=style)
    w, _, _ = mcp_warehouse(fx, sleeps=sleeps)
    assert w.query("SELECT 1") == [(1,)]
    assert sleeps[:3] == [300, 10, 60]                                                  # per-code backoff: the hourly quota waits 5 minutes, the others seconds


def test_refusals_that_never_clear_give_up_after_a_bounded_number_of_tries():
    fx = FakeExpandfi(refusals=["busy"] * 50)
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match="gave up after 8 tries"):
        w.query("SELECT 1")
    assert len(fx.sent_sql) == 0


def test_other_refusals_are_not_retried():
    fx = FakeExpandfi()
    fx.tool_run_query = lambda a: (True, "invalid_sql: syntax error at or near FROM")
    w, _, _ = mcp_warehouse(fx)
    with pytest.raises(FeedError, match="invalid_sql"):
        w.query("SELECT FROM")
    assert len([1 for n, _ in fx.tool_calls if n == "run_query"]) == 1


# ---------------------------------------------------------------------------------------------------------------- caps: truncated results are never accepted, they are paged

def numbers(n):
    return [[str(i)] for i in range(n)]


def paging_answer(total, cap):
    """A server that holds `total` ordered rows: the plain statement returns them all (cut at the cap by the fake), a wrapped LIMIT/OFFSET page returns its slice."""
    import re

    def answer(sql):
        m = re.search(r"LIMIT (\d+) OFFSET (\d+)$", sql)
        if m:
            lim, off = int(m.group(1)), int(m.group(2))
            return ["i"], numbers(total)[off: off + lim]
        return ["i"], numbers(total)
    return answer


def test_a_result_past_the_row_cap_is_fetched_in_ordered_pages_and_stitched_whole():
    fx = FakeExpandfi(answer=paging_answer(1000, 400), oids=[23], row_cap=400, inline_rows=10 ** 9)
    w, _, _ = mcp_warehouse(fx)
    got = w.query("SELECT i FROM big")
    assert got == [(i,) for i in range(1000)]
    paged = [q for q in fx.sent_sql if "ORDER BY 1 LIMIT" in q]
    assert paged and all(q.startswith("SELECT * FROM (SELECT i FROM big) AS p ORDER BY 1 LIMIT") for q in paged)


def test_paging_that_still_hits_the_cap_halves_the_page_and_a_hopeless_cap_raises():
    fx = FakeExpandfi(answer=paging_answer(1000, 100), oids=[23], row_cap=100, inline_rows=10 ** 9)
    w, _, _ = mcp_warehouse(fx)
    assert len(w.query("SELECT i FROM big")) == 1000
    fx2 = FakeExpandfi(answer=lambda q: (["i"], numbers(50)), oids=[23], row_cap=0, inline_rows=10 ** 9)
    w2, _, _ = mcp_warehouse(fx2)
    with pytest.raises(FeedError):
        w2.query("SELECT i FROM big")


def test_a_truncated_result_is_never_returned_as_is():
    fx = FakeExpandfi(answer=paging_answer(50, 10), oids=[23], row_cap=10, inline_rows=10 ** 9)
    w, _, _ = mcp_warehouse(fx)
    assert len(w.query("SELECT i FROM big")) == 50


# ---------------------------------------------------------------------------------------------------------------- ExpandFi's 60 queries per hour

def test_the_hourly_quota_is_waited_out_in_five_minute_steps_for_about_an_hour():
    sleeps: list = []
    fx = FakeExpandfi(answer=lambda q: (["i"], [["1"]]), oids=[23], refusals=["rate_limited"] * 12)
    w, t, _ = mcp_warehouse(fx, sleeps=sleeps)
    assert w.query("SELECT 1") == [(1,)]
    assert [x for x in sleeps if x >= 300] == [300] * 12 and t.submitted == 2                                    # 60 minutes waited, then the statement and its type probe went through


def test_a_quota_that_never_clears_gives_up_after_65_minutes():
    sleeps: list = []
    fx = FakeExpandfi(refusals=["rate_limited"] * 50)
    w, _, _ = mcp_warehouse(fx, sleeps=sleeps)
    with pytest.raises(FeedError, match="gave up after 14 tries .*rate_limited"):
        w.query("SELECT 1")
    assert sum(x for x in sleeps if x >= 300) == 13 * 300


class MemCache:
    def __init__(self):
        self.d, self.gets, self.puts, self.drops = {}, 0, 0, 0

    def get(self, shape):
        self.gets += 1
        return self.d.get(shape)

    def put(self, shape, oids):
        self.puts += 1
        self.d[shape] = list(oids)

    def drop(self, shape):
        self.drops += 1
        self.d.pop(shape, None)


def test_probed_types_are_kept_so_the_next_run_spends_no_query_on_them():
    cache = MemCache()
    answer = lambda q: (["i", "t"], [["1", "a"]])
    fx1 = FakeExpandfi(answer=answer, oids=[23, 25])
    w1, t1, _ = mcp_warehouse(fx1)
    w1._cache = cache
    assert w1.query("SELECT 1 AS i, 'a' AS t") == [(1, "a")] and t1.submitted == 2 and w1.probes == 1 and cache.puts == 1
    fx2 = FakeExpandfi(answer=answer, oids=[23, 25])                                    # a later run: new process, same cache
    w2, t2, _ = mcp_warehouse(fx2)
    w2._cache = cache
    assert w2.query("SELECT 1 AS i, 'a' AS t") == [(1, "a")] and t2.submitted == 1 and w2.probes == 0
    assert not any("pg_typeof" in q for q in fx2.sent_sql)


def test_a_changed_statement_or_column_list_is_a_new_shape_and_is_probed():
    cache = MemCache()
    fx = FakeExpandfi(answer=lambda q: (["i"], [["1"]]), oids=[23])
    w, _, _ = mcp_warehouse(fx)
    w._cache = cache
    w.query("SELECT 1 AS i")
    w.query("SELECT 2 AS i")
    assert w.probes == 2 and len(cache.d) == 2
    assert E.shape_hash("SELECT 1", ["a"]) != E.shape_hash("SELECT 1", ["b"]) and E.shape_hash("SELECT 1", ["a"]) == E.shape_hash("SELECT 1", ["a"])


def test_a_cached_type_that_cannot_read_the_data_is_dropped_and_probed_again_once():
    cache = MemCache()
    fx = FakeExpandfi(answer=lambda q: (["d"], [["2026-01-02"]]), oids=[1082])
    w, _, _ = mcp_warehouse(fx)
    w._cache = cache
    cache.d[E.shape_hash("SELECT d", ["d"])] = [23]                                     # an old, wrong type: int4 cannot read a date
    assert w.query("SELECT d") == [(dt.date(2026, 1, 2),)]
    assert cache.drops == 1 and w.probes == 1 and cache.d[E.shape_hash("SELECT d", ["d"])] == [1082]


def test_the_query_budget_line_counts_accepted_run_queries(capsys):
    fx = FakeExpandfi(answer=lambda q: (["i"], [["1"]]), oids=[23], refusals=["busy"])
    w, t, ctx = mcp_warehouse(fx)
    w.query("SELECT 1")
    ctx.cache[E.CACHE_KEY] = w
    E.log_budget(ctx)
    assert "[feeds] expandfi: 2 queries this run (1 of them type probes)" in capsys.readouterr().out          # the refused attempt is not counted
