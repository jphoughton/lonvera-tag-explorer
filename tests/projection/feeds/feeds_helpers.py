"""Test doubles: a FakeSession standing in for requests.Session and small builders for API payloads."""
from __future__ import annotations

import json
from typing import Any, Callable


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, text: str | None = None, headers: dict | None = None, content: bytes | None = None):
        self.status_code = status
        self.content = content if content is not None else (text or "").encode()
        self._body = body
        self.text = text if text is not None else (json.dumps(body) if body is not None else "")
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    """routes: list of (predicate(call) -> bool, response | callable(call) -> response | list of responses used in order)."""

    def __init__(self, routes=None):
        self.routes = list(routes or [])
        self.calls: list[dict] = []

    def on(self, pred: Callable[[dict], bool], resp):
        self.routes.append((pred, resp))
        return self

    def request(self, method, url, headers=None, params=None, json=None, data=None, timeout=None):
        call = {"method": method, "url": url, "headers": dict(headers or {}), "params": params, "json": json, "data": data}
        self.calls.append(call)
        for pred, resp in self.routes:
            if pred(call):
                if isinstance(resp, list):
                    r = resp.pop(0) if len(resp) > 1 else resp[0]
                elif callable(resp):
                    r = resp(call)
                else:
                    r = resp
                if isinstance(r, Exception):
                    raise r
                return r
        return FakeResponse(404, {"error": "no route"}, text="no route")


def path_is(suffix: str):
    return lambda c: c["url"].endswith(suffix)


def upstack_session(**payloads) -> FakeSession:
    """payloads: query (list of primary rows), channel (results list), attribution (callable day->primary rows)."""
    s = FakeSession()
    s.on(path_is("/api/query"), lambda c: FakeResponse(200, {"results": [{"data": {"primary": payloads["query"](c["json"]) if callable(payloads["query"]) else payloads["query"]}}]}))
    s.on(path_is("/api/query-channel-details"), lambda c: FakeResponse(200, {"results": payloads["channel"]}))
    s.on(path_is("/api/query-attribution"), lambda c: FakeResponse(200, {"results": [{"data": {"primary": payloads["attribution"](c["json"])}}]}))
    return s


class LocalPgTransport:
    """Stands in for ExpandFi's run_query: runs the rendered SQL on a local Postgres in a read-only session and returns every value as Postgres TEXT (None = NULL),
    exactly the shape the real server returns, so Warehouse.query exercises statement rendering, the type probe and the text -> Python coercion on real SQL."""

    def __init__(self, dsn: str, statement_timeout_ms: int = 20000):
        self.dsn, self.timeout = dsn, statement_timeout_ms
        self.sql: list[str] = []

    def run(self, sql_text: str):
        import psycopg
        from psycopg.types.string import TextLoader
        from etl.feeds.common import FeedError, scrub
        from etl.feeds.expandfi_feeds import RawResult
        self.sql.append(sql_text)
        with psycopg.connect(self.dsn, autocommit=True) as c:
            c.execute("SET default_transaction_read_only = on")
            c.execute("SELECT set_config('statement_timeout', %s, false)", (str(self.timeout),))
            for ti in c.adapters.types:
                for o in (ti.oid, ti.array_oid):
                    if o:
                        c.adapters.register_loader(o, TextLoader)
            try:
                cur = c.execute(sql_text)
                cols = [d.name for d in cur.description]
                return RawResult(cols, [list(r) for r in cur.fetchall()])
            except psycopg.Error as e:
                raise FeedError(scrub(f"expandfi query failed: {type(e).__name__}: {e}", 200)) from None


class FakeExpandfi:
    """Plays ExpandFi end to end for the feeds' tests: OAuth metadata + token endpoint, MCP initialize / tools, and the server-run SQL tools run_query, get_query and
    download_query_result (plus the single-use csv.gz link). `answer(sql_text) -> (columns, rows)` supplies result rows as TEXT (None = NULL); a statement holding
    pg_typeof is the type probe and is answered from `oids` (the type OID of each column). Knobs: `refusals` (run_query refusals served first), `polls` (queued/running
    answers before ready), `inline_rows` (more rows than this are served by download), `row_cap` (more rows than this are cut and marked truncated),
    `reject_after` (the Nth MCP call and later answer 401 until the token is refreshed)."""

    def __init__(self, answer=None, oids=None, limits=None, refusals=None, polls=1, inline_rows=100, row_cap=500000, reject_after=None, refusal_style="error"):
        import gzip as _gz
        self._gz = _gz
        self.answer, self.oids = answer or (lambda sql: (["x"], [])), oids or []
        self.limits = limits or {"max_rows": row_cap, "max_bytes": 104857600, "max_row_bytes": 8388608, "statement_timeout_seconds": 600, "max_concurrent": 5,
                                 "result_ttl_days": 7, "preview_max_rows": 100, "preview_max_bytes": 65536}
        self.refusals, self.polls, self.inline_rows, self.row_cap, self.reject_after, self.refusal_style = list(refusals or []), polls, inline_rows, row_cap, reject_after, refusal_style
        self.q: dict[int, dict] = {}
        self.sent_sql: list[str] = []
        self.tool_calls: list[tuple[str, dict]] = []
        self.token_requests = 0
        self.links: dict[str, int] = {}
        self.link_gets = 0
        self.fail_links = 0
        self.token = "AT-1"
        self.mcp_calls = 0

    # -- plumbing
    def session(self) -> FakeSession:
        s = FakeSession()
        s.on(lambda c: c["url"].endswith("oauth-authorization-server"), FakeResponse(200, {
            "authorization_endpoint": "https://app.expandfi.com/mcp/oauth/authorize", "token_endpoint": "https://app.expandfi.com/mcp/oauth/token",
            "registration_endpoint": "https://app.expandfi.com/mcp/oauth/register"}))
        s.on(lambda c: c["url"].endswith("/token"), self._token)
        s.on(lambda c: "/mcp/query_results/" in c["url"], self._link)
        s.on(lambda c: c["url"].endswith("/mcp"), self._mcp)
        return s

    def _token(self, c):
        self.token_requests += 1
        self.token = f"AT-{self.token_requests + 1}"
        return FakeResponse(200, {"access_token": self.token, "refresh_token": f"RT-{self.token_requests + 1}", "expires_in": 3600})

    @staticmethod
    def _sse(msg):
        return FakeResponse(200, text="event: message\ndata: " + json.dumps(msg) + "\n\n", headers={"Content-Type": "text/event-stream", "Mcp-Session-Id": "sess-1"})

    def _mcp(self, c):
        body = c["json"] or {}
        method = body.get("method")
        if method == "initialize":
            return self._sse({"jsonrpc": "2.0", "id": body["id"], "result": {"protocolVersion": "2025-06-18", "serverInfo": {"name": "expandfi"}}})
        if method == "notifications/initialized":
            return FakeResponse(202)
        self.mcp_calls += 1
        if self.reject_after is not None and self.mcp_calls == self.reject_after + 1:
            self.token = "__expired__"                                                  # the access token in use expires; a refresh issues a new one
        if c["headers"].get("Authorization") != f"Bearer {self.token}":
            return FakeResponse(401, text="expired")
        if method == "tools/list":
            names = ["run_query", "get_query", "download_query_result", "get_docs_version", "get_skills_version"]
            return self._sse({"jsonrpc": "2.0", "id": body["id"], "result": {"tools": [{"name": n} for n in names]}})
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.tool_calls.append((name, args))
        out = getattr(self, "tool_" + name, None)
        if out is None:
            return self._sse({"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": "ok"}]}})
        res = out(args)
        err = isinstance(res, tuple)
        text = res[1] if err else json.dumps(res)
        return self._sse({"jsonrpc": "2.0", "id": body["id"], "result": {"isError": err, "content": [{"type": "text", "text": text}]}})

    # -- tools
    def tool_run_query(self, a):
        if self.refusals:
            code = self.refusals.pop(0)
            return (True, f"refused: {code}") if self.refusal_style == "error" else {"error": code, "message": "try later"}
        self.sent_sql.append(a["sql"])
        qid = 1000 + len(self.q)
        self.q[qid] = {"sql": a["sql"], "polls": 0}
        return {"query_id": qid, "status": "queued", "poll": "get_query", "limits": self.limits}

    def tool_get_query(self, a):
        q = self.q[a["query_id"]]
        q["polls"] += 1
        if q["polls"] <= self.polls:
            return {"query_id": a["query_id"], "status": "queued" if q["polls"] == 1 else "running", "limits": self.limits}
        if "fail" in q:
            return {"query_id": a["query_id"], "status": q["fail"], "error": "relation \"nope\" does not exist", "limits": self.limits}
        if "res" not in q:
            q["res"] = self._result(q["sql"])
        cols, rows, trunc = q["res"]
        d = {"query_id": a["query_id"], "status": "ready", "row_count": len(rows), "byte_size": 10, "truncated": trunc, "columns": cols, "limits": self.limits}
        inline = len(rows) <= self.inline_rows
        if inline:
            d.update(preview=rows, complete_inline=True)
        else:
            d.update(preview=rows[:100], complete_inline=False, download="download_query_result")
        return d

    def tool_download_query_result(self, a):
        tok = f"link{len(self.links)}"
        self.links[tok] = a["query_id"]
        return {"query_id": a["query_id"], "url": f"https://app.expandfi.com/mcp/query_results/{tok}", "expires_in": 300, "single_use": True, "format": "csv.gz"}

    def _result(self, sql_text):
        if "pg_typeof" in sql_text:
            return [f"c{i}" for i in range(len(self.oids))], [[str(o) for o in self.oids]], False
        cols, rows = self.answer(sql_text)
        trunc = len(rows) > self.row_cap
        return cols, rows[: self.row_cap] if trunc else rows, trunc

    def _link(self, c):
        import csv
        import io
        self.link_gets += 1
        tok = c["url"].rsplit("/", 1)[-1]
        if self.fail_links:
            self.fail_links -= 1
            return FakeResponse(500, text="boom")
        qid = self.links.pop(tok, None)
        if qid is None:
            return FakeResponse(410, text="gone")
        cols, rows, _ = self.q[qid]["res"]
        buf = io.StringIO()
        w = csv.writer(buf, quoting=csv.QUOTE_NOTNULL, lineterminator="\n")
        w.writerow(cols)
        w.writerows(rows)
        return FakeResponse(200, content=self._gz.compress(buf.getvalue().encode()), headers={"Content-Type": "application/gzip"})
