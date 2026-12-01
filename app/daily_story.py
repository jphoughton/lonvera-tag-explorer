"""Story (/daily, /api/daily-story?view=day|week|month): the stored story and facts of one day, week or month; for a day, the days that have one, and the pattern scoreboard. Read-only: everything is
computed nightly by etl/daily_story.py and stored in daily_story, daily_story_facts and daily_story_patterns (docs/DAILY_STORY.md).

Answers 200 with available=false and the reason when the tables are empty or the migration has not run, so the page can say so instead of failing.
"""
from __future__ import annotations

import datetime as dt

from . import queries as q

SCOREBOARD_LIMIT = 24


def _date(args) -> dt.date | None:
    v = args.get("day")
    if v in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        raise q.ApiError(400, "day must be a date like 2026-11-11") from None


def scoreboard(conn, limit: int = SCOREBOARD_LIMIT) -> list[dict]:
    """Strongest patterns first: by the larger of |rise_lift| and |fall_lift|, then n. Only rows with n of 6 or more exist in the view."""
    rows = conn.execute("""SELECT change_type, magnitude_bucket, metric, n, rises, falls, rise_rate, fall_rate, base_rise_rate, base_fall_rate, rise_lift, fall_lift, median_delta, base_days, label
                           FROM daily_story_pattern_scoreboard WHERE magnitude_bucket = '(any size)' AND metric IN ('nc_roas', 'cpm', 'ctr', 'conv', 'aov')
                           ORDER BY greatest(abs(rise_lift), abs(fall_lift)) DESC, n DESC LIMIT %s""", (limit,)).fetchall()
    return [dict(r) for r in rows]


def build_period(conn, kind: str, args) -> dict:
    """The weekly or monthly story: the period holding ?day= (default the newest), and the list of periods held."""
    day = _date(args)
    if not conn.execute("SELECT to_regclass('public.daily_story_periods') AS t").fetchone()["t"]:
        return {"available": False, "view": kind, "reason": f"The {kind}ly stories do not exist yet (migration 287)."}
    held = conn.execute("SELECT start_day, end_day, source, facts->'readiness'->>'ready' AS ready, facts->>'label' AS label FROM daily_story_periods WHERE kind = %s ORDER BY start_day DESC LIMIT 120", (kind,)).fetchall()
    if not held:
        return {"available": False, "view": kind, "reason": f"No {kind}ly story has been computed yet."}
    if day is None:
        picked = held[0]["start_day"]
    else:
        picked = day - dt.timedelta(days=day.weekday()) if kind == "week" else day.replace(day=1)
    r = conn.execute("SELECT start_day, end_day, facts, headline, story, confidence, cannot_see, model, source, note, created_at FROM daily_story_periods WHERE kind = %s AND start_day = %s", (kind, picked)).fetchone()
    if r is None:
        raise q.ApiError(404, f"no {kind}ly story for {picked.isoformat()} (held: {held[-1]['start_day'].isoformat()} to {held[0]['start_day'].isoformat()})")
    return {"available": True, "view": kind, "start": r["start_day"].isoformat(), "end": r["end_day"].isoformat(),
            "periods": [{"start": h["start_day"].isoformat(), "end": h["end_day"].isoformat(), "label": h["label"], "ready": h["ready"] == "true"} for h in held],
            "story": {"headline": r["headline"], "story": r["story"], "confidence": r["confidence"], "cannot_see": r["cannot_see"], "model": r["model"], "source": r["source"], "note": r["note"], "written_at": r["created_at"].isoformat()},
            "facts": r["facts"]}


def build(conn, args) -> dict:
    view = args.get("view") or "day"
    if view in ("week", "month"):
        return build_period(conn, view, args)
    if view != "day":
        raise q.ApiError(400, "view must be day, week or month")
    day = _date(args)
    have = conn.execute("SELECT to_regclass('public.daily_story_facts') AS t").fetchone()["t"]
    if not have:
        return {"available": False, "reason": "The daily story tables do not exist yet (migration 248)."}
    span = conn.execute("SELECT min(day) AS first_day, max(day) AS last_day, count(*) AS n FROM daily_story_facts").fetchone()
    if not span["n"]:
        return {"available": False, "reason": "No daily story has been computed yet (python -m etl.daily_story)."}
    picked = day or span["last_day"]
    f = conn.execute("SELECT day, facts, version, coverage, created_at FROM daily_story_facts WHERE day = %s", (picked,)).fetchone()
    if f is None:
        raise q.ApiError(404, f"no daily story for {picked.isoformat()} (days held: {span['first_day'].isoformat()} to {span['last_day'].isoformat()})")
    s = conn.execute("SELECT headline, story, confidence, cannot_see, model, source, note, created_at FROM daily_story WHERE day = %s", (picked,)).fetchone()
    days = [{"day": r["day"].isoformat(), "coverage": r["coverage"]} for r in conn.execute("SELECT day, coverage FROM daily_story_facts ORDER BY day DESC LIMIT 400").fetchall()]
    reg = [dict(r) for r in conn.execute("SELECT metric_key, label, unit, basis FROM daily_story_metrics ORDER BY sort_order").fetchall()]
    return {"available": True, "day": picked.isoformat(), "first_day": span["first_day"].isoformat(), "last_day": span["last_day"].isoformat(), "days": days, "coverage": f["coverage"], "version": f["version"],
            "computed_at": f["created_at"].isoformat(), "story": None if s is None else {"headline": s["headline"], "story": s["story"], "confidence": s["confidence"], "cannot_see": s["cannot_see"], "model": s["model"],
                                                                                           "source": s["source"], "note": s["note"], "written_at": s["created_at"].isoformat()},
            "facts": f["facts"], "scoreboard": scoreboard(conn), "registry": reg}
