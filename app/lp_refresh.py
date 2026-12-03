"""The "Pull latest now" button of /landing-pages: one pull of today so far (the same pull the hourly job makes, etl/lp_funnel.py) in a background thread, about two minutes.

One at a time (a Postgres advisory lock) and not again within MIN_SECONDS of the last good one. Runs are recorded in etl_runs as job lp_funnel_today."""
from __future__ import annotations

import datetime as dt
import threading

from etl import db, landing_funnel as lf, lp_funnel, upstack_api

JOB = "lp_funnel_today"
MIN_SECONDS = 180
STUCK_MINUTES = 15
LOCK = "SELECT pg_try_advisory_lock(hashtext('lp_refresh'))"


def status(conn) -> dict:
    """{running, finished_at (last good pull), error (of the last finished run when it failed)}."""
    running = conn.execute("SELECT 1 FROM etl_runs WHERE job = %s AND finished_at IS NULL AND started_at > now() - make_interval(mins => %s) LIMIT 1", (JOB, STUCK_MINUTES)).fetchone()
    last = conn.execute("SELECT status, finished_at FROM etl_runs WHERE job = %s AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1", (JOB,)).fetchone()
    good = conn.execute("SELECT max(finished_at) AS at FROM etl_runs WHERE job = %s AND status = 'ok'", (JOB,)).fetchone()
    return {"running": running is not None, "finished_at": good["at"].isoformat() if good and good["at"] else None,
            "error": "The last pull failed." if last and last["status"] == "failed" else None}


def pull(url: str, key: str, pixel: str) -> None:
    try:
        with db.connect(url, autocommit=True) as conn:
            if not conn.execute(LOCK).fetchone()[0]:
                return
            with db.JobRun(JOB, url) as job:
                day = dt.datetime.now(dt.timezone.utc).astimezone(lp_funnel.ZoneInfo(upstack_api.TIMEZONE)).date()
                rules, names = lf.rules_from_db(conn)
                got = lp_funnel.pull_day(conn, lf.Funnels(upstack_api.Client(key, pixel)), rules, names, day)
                lp_funnel.write(conn, day, got)
                job.rows_written, job.data_through = sum(len(v) for v in got.values()), day
    except Exception as e:                                                  # noqa: BLE001  (JobRun has recorded it; nothing is waiting on the thread)
        db.log(f"[{JOB}] button pull failed: {db.scrub(repr(e)[:200])}")


def start(conn, config) -> dict:
    """Start a pull unless one runs or one just finished; answers with status()."""
    key, pixel = config.get("UPSTACK_API_KEY"), config.get("UPSTACK_PIXEL_ID")
    got = status(conn)
    if not (key and pixel):
        return {**got, "error": "Upstack is not configured on this server."}
    recent = got["finished_at"] and (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(got["finished_at"])).total_seconds() < MIN_SECONDS
    if got["running"] or recent:
        return got
    threading.Thread(target=pull, args=(config["DATABASE_URL"], key, pixel), name="lp-refresh", daemon=True).start()
    return {**got, "running": True, "error": None}
