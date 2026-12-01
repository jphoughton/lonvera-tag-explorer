"""Story (/daily, /api/daily-story?view=day|week|month): the stored story and facts of one day, week or month; for a day, the days that have one, and the pattern scoreboard. Read-only: everything is
computed nightly by etl/daily_story.py and stored in daily_story, daily_story_facts and daily_story_patterns (docs/DAILY_STORY.md).

Answers 200 with available=false and the reason when the tables are empty or the migration has not run, so the page can say so instead of failing.
"""
from __future__ import annotations

import datetime as dt
import re

from etl.daily_story_math import log_decompose

from . import funnel as fnl, queries as q

SCOREBOARD_LIMIT = 24


def _target(args) -> str | None:
    v = args.get("target")
    if v and not re.fullmatch(r"\d{4}-\d{2}", v):
        raise q.ApiError(400, "target must be a month like 2026-04")
    return v or None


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


# ---------------------------------------------------------------------------------------------------------------- the top chart: total NC ROAS against the target month
# total NC ROAS = AOV x Meta share of spend x (1000 / CPM) x CTR x click to page view x page view to cart x cart to new customer, exactly. The target month can be older
# than the ad-level data (from May), so its Meta side is the account-level funnel; it has no checkout count there, so cart to new customer is one step on both sides.
TARGET_STEPS = (("aov", 1), ("spend_mix", 1), ("cpm", -1), ("ctr", 1), ("c2lpv", 1), ("lpv2atc", 1), ("atc2nc", 1))


def against_target(decomposition: dict | None, month: dict, google_spend: float | None, nc_rev: float | None, nc: float | None) -> dict | None:
    """The move from the target month's total NC ROAS to this period's, split by step (exact). month = the target's brief from app/funnel.py with its Meta sums.
    decomposition = the period's stored facts decomposition, whose `day` values are the period's own steps. None when a figure is missing: never filled in."""
    if not decomposition or google_spend is None or not nc_rev or not nc:
        return None
    s = month["sums"]
    meta, imp, clicks, lpv, atc = (s.get(k) for k in ("spend", "impressions", "link_clicks", "landing_page_views", "add_to_carts"))
    if not all((meta, imp, clicks, lpv, atc)):
        return None
    base = {"aov": nc_rev / nc, "spend_mix": meta / (meta + google_spend), "cpm": meta * 1000 / imp, "ctr": clicks / imp, "c2lpv": lpv / clicks, "lpv2atc": atc / lpv, "atc2nc": nc / atc}
    now = {t["name"]: t["day"] for t in decomposition["terms"]}
    if "atc2ic" in now and "ic2nc" in now:
        now["atc2nc"] = None if now["atc2ic"] is None or now["ic2nc"] is None else now.pop("atc2ic") * now.pop("ic2nc")
    res = log_decompose([(name, now.get(name), base[name], sign) for name, sign in TARGET_STEPS])
    if res is None:
        return None
    for t in res["terms"]:
        t["label"] = t["name"]
    return {"base": nc_rev / (meta + google_spend), "day": decomposition["day"], "terms": res["terms"], "pct_change": res["pct_change"]}


def target_move(conn, facts: dict, target: str | None) -> dict | None:
    """{target: {key, label, range, nc_roas on the total basis}, move: against_target(...)} for the month the funnel measures against (the best one unless picked)."""
    if not conn.execute("SELECT to_regclass('public.funnel_daily') AS t").fetchone()["t"]:
        return None
    month = fnl.payload(conn, "all", target=target).get("target")
    if not month:
        return None
    a, b = dt.date.fromisoformat(month["from"]), dt.date.fromisoformat(month["to"])
    n = (b - a).days + 1
    g = conn.execute("SELECT count(DISTINCT day) AS n, sum(spend) AS spend FROM google_daily WHERE day BETWEEN %s AND %s", (a, b)).fetchone()
    o = conn.execute("SELECT count(*) AS n, sum(nc_rev) AS nc_rev, sum(nc_orders) AS nc FROM upstack_orders_daily WHERE day BETWEEN %s AND %s", (a, b)).fetchone()
    google = float(g["spend"]) if g["n"] == n else None
    rev, nc = (float(o["nc_rev"]), float(o["nc"])) if o["n"] == n else (None, None)
    total = None if google is None or rev is None else rev / (month["sums"]["spend"] + google)
    move = against_target(facts.get("decomposition"), month, google, rev, nc)
    return {"target": {"key": month["key"], "label": month["label"], "range": month["range"], "from": month["from"], "nc_roas": total}, "move": move}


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
            "facts": r["facts"], "vs_target": target_move(conn, r["facts"], _target(args))}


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
            "facts": f["facts"], "scoreboard": scoreboard(conn), "registry": reg, "vs_target": target_move(conn, f["facts"], _target(args))}
