"""Daily story: every morning, one very concise explanation of why yesterday's performance was what it was, built from every metric in the database, plus the pattern memory.

  python -m etl.daily_story                      yesterday (Pacific), only when the sources are loaded (else a 'data not ready' row naming the source); NON-FATAL nightly step
  python -m etl.daily_story --day 2026-11-11     one past day (recomputes its facts and story)
  python -m etl.daily_story --backfill [--since 2026-05-06] [--llm-days N]   facts + template story for every day since the Meta ad-level start, then the pattern memory
  python -m etl.daily_story --dry-run --day D    print the facts summary and story, write nothing

Tables: daily_story_facts (day, facts jsonb), daily_story (day, headline, story, confidence, cannot_see, model), daily_story_patterns, daily_story_metrics (the registry).
See docs/DAILY_STORY.md for the definitions, the tests and the limits. `deliver(story)` is the (empty) hook where Slack or email will go.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys

from . import story_context as SC
from . import daily_story_events as EV, daily_story_facts as F, daily_story_math as M, daily_story_narrative as N, daily_story_periods as PS, daily_story_registry as REG, db
from .daily_story_panel import BREAKDOWN_START, SHOPIFY_START, START, Panel, load

PT_OFFSET_NOTE = "Pacific days"
CORE_SOURCES = (("meta_ad_daily", "Meta ad data"), ("orders_daily", "Upstack orders"), ("google_campaign_daily", "Google spend"), ("upstack_meta_attribution", "Upstack Meta attribution"))
STATIC_CANNOT_SEE = [
    "checkout and payment events (initiated-checkout counts only when the column exists; no payment-step or abandoned-checkout data)",
    "promotions, offers and price changes",
    "site changes other than landing page content hashes (history from 2026-11-11)",
    "budgets, bids and caps by ad set (only the account-level capped vs ROAS-floor spend share)",
    "placement, device, age and country with Upstack attribution (placement is Meta-reported, from 2026-10-12)",
    "repeat, subscription and rebill behavior beyond order totals",
    "auction and competitor effects",
]


def pacific_yesterday(now: dt.datetime | None = None) -> dt.date:
    import zoneinfo
    now = now or dt.datetime.now(dt.timezone.utc)
    return now.astimezone(zoneinfo.ZoneInfo("America/Los_Angeles")).date() - dt.timedelta(days=1)


def deliver(story: dict) -> None:
    """Delivery hook (Slack, email): the channel is not chosen yet, so this does nothing."""
    return None


# ------------------------------------------------------------------------------------------------------------------------------------ readiness

def readiness(panel: Panel, d: dt.date) -> dict:
    a = panel.acct.get(d, {})
    missing = []
    have = {"meta_ad_daily": a.get("has_meta"), "orders_daily": a.get("has_orders"), "google_campaign_daily": a.get("has_google")}
    for src, label in CORE_SOURCES:
        cov = panel.coverage.get(src)
        ok = have.get(src) if src in have else bool(cov and cov["last_day"] and cov["last_day"] >= d)
        if not ok:
            missing.append(label)
    opt_missing, opt_absent = [], []
    kmin = min(panel.klaviyo) if panel.klaviyo else None
    for name, present, starts in (("Klaviyo", d in panel.klaviyo, kmin), ("Amazon", d in panel.amazon, START), ("Shopify order mix", d in panel.shop, SHOPIFY_START),
                                  ("placement breakdown", d in panel.place, BREAKDOWN_START), ("initiated checkouts", panel.has_ic, None)):
        if present:
            continue
        (opt_absent if (starts is not None and d < starts) or (starts is None and not panel.has_ic) else opt_missing).append(name)
    return {"ready": not missing, "missing_core": missing, "optional_missing": opt_missing, "optional_not_yet_available": opt_absent,
            "coverage": "not_ready" if missing else ("full" if not opt_missing else "partial")}


def cannot_see(panel: Panel, d: dt.date, rd: dict, live: dict | None) -> list[str]:
    out = list(STATIC_CANNOT_SEE)
    if panel.feed_name is None:
        out.insert(0, "the Meta change log (budget, bid and cap edits are not loaded; changes are inferred from first-seen ad sets and families and from spend shifts)")
    if not panel.has_ic:
        out.append("Meta initiated-checkout counts (column not present in meta_ad_daily yet)")
    for n in rd["optional_missing"]:
        out.append(f"{n} for this day (not loaded)")
    if live and live.get("tagged_spend_share") is not None and live["tagged_spend_share"] < 0.9:
        out.append(f"creative tags for {1 - live['tagged_spend_share']:.0%} of spend (untagged families)")
    return out


# ------------------------------------------------------------------------------------------------------------------------------------ facts

def compute_facts(panel: Panel, d: dt.date, memo: F.Memo | None = None) -> dict:
    memo = memo or F.Memo(panel)
    rd = readiness(panel, d)
    base = {"version": F.VERSION, "day": d.isoformat(), "weekday": F.WEEKDAYS[d.weekday()], "readiness": rd}
    if not rd["ready"]:
        base.update({"cannot_see": [f"{m} not loaded for {d.isoformat()}" for m in rd["missing_core"]]})
        return base
    bd = F.baseline_days(panel, d)
    metrics = F.metric_table(panel, memo, d)
    dec = F.decomposition(panel, d)
    cuts = {c: F.cut_table(panel, d, c) for c in F.CUTS}
    movers = {"families": F.family_movers(panel, d)}
    ct = cuts.get("cluster")
    if ct:
        movers["clusters"] = [{"cluster": r["key"], "share": r["share"], "base_share": r["base_share"], "attr_roas": r["day"]["attr_roas"] if r["day"] else None, "base_attr_roas": r["base"]["attr_roas"],
                               "effect": r["effect"]} for r in sorted([x for x in ct["rows"] if x["effect"]], key=lambda x: -abs(x["effect"]["total"]))[:4]]
    live = F.live_summary(panel, d, memo)
    ledger = EV.ledger(panel, memo, d)
    own = [{k: e[k] for k in ("type", "bucket", "subject", "magnitude")} for e in EV.events_for_day(panel, memo, d)]
    nc = metrics["nc_roas"]
    anomalies = sorted([{"key": k, "label": m["label"], "value": m["value"], "baseline_median": m["baseline_median"], "z": m["z"], "flag": m["flag"]} for k, m in metrics.items() if m["flag"]],
                       key=lambda x: -abs(x["z"]))[:12]
    ctl_vals = [{"day": b.isoformat(), "nc_roas": memo.day(b).get("nc_roas")} for b in bd]
    facts = {**base, "windows": {"day": d.isoformat(), "baseline_same_weekday": [b.isoformat() for b in bd], "trailing_7d": [x.isoformat() for x in sorted(F.trailing_days(panel, d, 7))],
                               "noise": "sample standard deviation of the previous 28 days of the same daily metric"},
             "metrics": metrics, "decomposition": dec, "anomalies": anomalies, "cuts": cuts, "movers": movers, "creative_live": live, "changes": ledger, "events": own,
             "control": {"weekday": F.WEEKDAYS[d.weekday()], "same_weekday_days": ctl_vals, "median": nc["baseline_median"], "day": nc["value"], "pct_vs_median": nc["pct_vs_baseline"], "z": nc["z"],
                         "note": "a same-weekday control removes the weekday pattern only; it does not hold the changes in the ledger constant"},
             "sections": {"placement": F.placement_section(panel, d), "google": F.google_section(panel, memo, d), "klaviyo": F.klaviyo_section(panel, memo, d), "amazon": F.amazon_section(panel, d)}}
    facts["cannot_see"] = cannot_see(panel, d, rd, live)
    facts["basis_notes"] = ["Headline NC ROAS = actual new-customer revenue / (Meta + Google spend); gross of tax and refunds; the last 3 to 7 loaded days still move",
                            "Ad-attributed NC ROAS (cuts) is Upstack any-click 30-day attribution of new customers to Meta ads; it is a cut for comparing ads, never the day's headline",
                            "Klaviyo revenue is Klaviyo-attributed and Amazon is a separate channel: neither is added to NC revenue"]
    return _clean(facts)


def _clean(o):
    """JSON-safe: no NaN / inf, dates as text."""
    if isinstance(o, float):
        return None if (math.isnan(o) or math.isinf(o)) else o
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items() if k != "ref"}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    return o


# ------------------------------------------------------------------------------------------------------------------------------------ storage

def store_facts(conn, d: dt.date, facts: dict) -> None:
    conn.execute("""INSERT INTO daily_story_facts (day, facts, version, coverage, created_at) VALUES (%s, %s, %s, %s, now())
                    ON CONFLICT (day) DO UPDATE SET facts = EXCLUDED.facts, version = EXCLUDED.version, coverage = EXCLUDED.coverage, created_at = now()""",
                 (d, db.jsonb(facts), facts["version"], facts["readiness"]["coverage"]))


def store_story(conn, d: dt.date, s: dict) -> None:
    conn.execute("""INSERT INTO daily_story (day, headline, story, confidence, cannot_see, model, source, note, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now())
                    ON CONFLICT (day) DO UPDATE SET headline=EXCLUDED.headline, story=EXCLUDED.story, confidence=EXCLUDED.confidence, cannot_see=EXCLUDED.cannot_see,
                      model=EXCLUDED.model, source=EXCLUDED.source, note=EXCLUDED.note, created_at=now()""",
                 (d, s["headline"], s["story"], db.jsonb(s.get("confidence") or {}), db.jsonb(s.get("cannot_see") or []), s.get("model"), s.get("source") or "template", s.get("note") or ""))


def summarise(facts: dict) -> str:
    if not facts["readiness"]["ready"]:
        return f"{facts['day']}: not ready ({', '.join(facts['readiness']['missing_core'])})"
    m = facts["metrics"]["nc_roas"]
    return f"{facts['day']} {facts['weekday'][:3]} NC ROAS {m['value']:.3f} vs {m['baseline_median'] if m['baseline_median'] is None else round(m['baseline_median'], 3)} z={m['z'] if m['z'] is None else round(m['z'], 2)} coverage={facts['readiness']['coverage']} changes={len(facts['changes'])}"


# ------------------------------------------------------------------------------------------------------------------------------------ run

def day_context(conn, d: dt.date, facts: dict, web: bool) -> dict:
    base = [dt.date.fromisoformat(x) for x in (facts.get("windows") or {}).get("baseline_same_weekday", [])]
    return SC.build(conn, "day", [d], base, web=web)


def period_context(conn, facts: dict, web: bool) -> dict:
    a, b = dt.date.fromisoformat(facts["start"]), dt.date.fromisoformat(facts["end"])
    return SC.build(conn, facts["kind"], PS.day_range(a, b), PS.baseline_candidates(facts["kind"], a, b, facts["closed"]), web=web)


def run_day(conn, d: dt.date, *, use_llm: bool = True, dry_run: bool = False, panel: Panel | None = None) -> dict:
    """Facts + story for one day. The panel is loaded for d - 40 days .. d unless given (backfill passes its own)."""
    own = panel is None
    panel = panel or load(conn, max(START, d - dt.timedelta(days=40)), d)
    facts = compute_facts(panel, d)
    if facts["readiness"]["ready"]:
        facts["context"] = day_context(conn, d, facts, use_llm)
    if use_llm:
        story = N.generate(facts)
    else:
        story = {**N.template(facts), "model": None, "source": "template", "note": ""}
    if not dry_run:
        REG.upsert(conn)
        store_facts(conn, d, facts)
        store_story(conn, d, story)
        conn.commit()
    return {"facts": facts, "story": story}


def run_nightly(conn, target: dt.date | None = None) -> dict:
    from . import daily_story_patterns as P
    d = target or pacific_yesterday()
    out = run_day(conn, d)
    P.update(conn, d)
    conn.commit()
    # the week and the month holding that day, rewritten each night until they close (the last night's run is the final one)
    periods = {}
    try:
        for kind, s in run_periods(conn, d, ("week", "month")).items():
            periods[kind] = {"source": s["source"], "note": s.get("note", "")}
    except Exception as e:                                                    # noqa: BLE001 - the day's story is already stored
        conn.rollback()
        periods = {"error": db.scrub(e)[:200]}
    deliver(out["story"])
    return {"day": d.isoformat(), "coverage": out["facts"]["readiness"]["coverage"], "source": out["story"]["source"], "note": out["story"].get("note", ""), "periods": periods}


def store_period(conn, facts: dict, s: dict) -> None:
    conn.execute("""INSERT INTO daily_story_periods (kind, start_day, end_day, facts, headline, story, confidence, cannot_see, model, source, note, created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                    ON CONFLICT (kind, start_day) DO UPDATE SET end_day=EXCLUDED.end_day, facts=EXCLUDED.facts, headline=EXCLUDED.headline, story=EXCLUDED.story, confidence=EXCLUDED.confidence,
                      cannot_see=EXCLUDED.cannot_see, model=EXCLUDED.model, source=EXCLUDED.source, note=EXCLUDED.note, created_at=now()""",
                 (facts["kind"], facts["start"], facts["end"], db.jsonb(facts), s["headline"], s["story"], db.jsonb(s.get("confidence") or {}), db.jsonb(s.get("cannot_see") or []),
                  s.get("model"), s.get("source") or "template", s.get("note") or ""))


def _period_panel(conn, since: dt.date, until: dt.date) -> Panel:
    """Baselines reach one month (or four weeks) back, the prior-period series eight periods, and the change ledger a few weeks more."""
    return load(conn, max(START, since), until)


def run_periods(conn, d: dt.date, kinds, use_llm: bool = True, panel: Panel | None = None) -> dict:
    panel = panel or _period_panel(conn, START, d)
    memo = F.Memo(panel)
    out = {}
    for kind in kinds:
        facts = PS.compute_facts(panel, kind, d, d, memo)
        facts["context"] = period_context(conn, facts, use_llm)
        story = PS.write_story(facts, use_llm)
        store_period(conn, facts, story)
        conn.commit()
        out[kind] = story
    return out


def backfill_periods(conn, until: dt.date, llm_weeks: int = 0, llm_months: bool = False, log=db.log) -> dict:
    """Every week and month since the ad-level start; the newest `llm_weeks` weeks (and, with llm_months, every month) get a model-written story."""
    panel = _period_panel(conn, START, until)
    memo = F.Memo(panel)
    done = {}
    for kind in PS.KINDS:
        starts, cursor = [], until
        while PS.bounds(kind, cursor)[1] >= START:
            starts.append(PS.bounds(kind, cursor)[0])
            cursor = starts[-1] - dt.timedelta(days=1)
        for i, a in enumerate(starts):
            facts = PS.compute_facts(panel, kind, a, min(until, PS.bounds(kind, a)[1]), memo)
            use = (kind == "week" and i < llm_weeks) or (kind == "month" and llm_months)
            facts["context"] = period_context(conn, facts, use)
            story = PS.write_story(facts, use)
            store_period(conn, facts, story)
            conn.commit()
            done[story["source"] + "_" + kind] = done.get(story["source"] + "_" + kind, 0) + 1
            if use:
                log(f"  {kind} {a}: {story['source']} {story.get('note', '')[:200]}")
    return done


def rewrite_stories(conn, days: list[dt.date], log=db.log) -> dict:
    """Write the story text again from the STORED facts of these days (the facts are not recomputed)."""
    done = {"llm": 0, "template": 0, "missing": 0}
    for d in days:
        r = conn.execute("SELECT facts FROM daily_story_facts WHERE day = %s", (d,)).fetchone()
        if r is None:
            done["missing"] += 1
            continue
        facts = r[0]
        if facts.get("readiness", {}).get("ready"):
            facts["context"] = day_context(conn, d, facts, True)     # outside context is added to the stored facts; no stored number is recomputed
        story = N.generate(facts)
        if story["source"] == "llm":                      # never replace a stored story with a fallback template
            store_facts(conn, d, facts)
            store_story(conn, d, story)
            conn.commit()
        done[story["source"]] += 1
        log(f"  {d}: {story['source']} {story.get('note', '')[:200]}")
    return done


def backfill(conn, since: dt.date, until: dt.date, llm_days: list[dt.date] | None = None, log=db.log) -> dict:
    from . import daily_story_patterns as P
    panel = load(conn, since, until)
    memo = F.Memo(panel)
    REG.upsert(conn)
    llm_set = set(llm_days or [])
    cov = {"full": 0, "partial": 0, "not_ready": 0}
    d = since
    while d <= until:
        facts = compute_facts(panel, d, memo)
        story = N.generate(facts) if d in llm_set else {**N.template(facts), "model": None, "source": "template", "note": "backfill"}
        store_facts(conn, d, facts)
        store_story(conn, d, story)
        cov[facts["readiness"]["coverage"]] += 1
        d += dt.timedelta(days=1)
    conn.commit()
    npat = P.rebuild(conn)
    conn.commit()
    log(f"daily_story backfill {since}..{until}: {cov}, {npat} pattern rows")
    return {"coverage": cov, "pattern_rows": npat}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day")
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--since", default=START.isoformat())
    ap.add_argument("--until")
    ap.add_argument("--llm-days", default="", help="comma-separated days that get the model-written story during a backfill")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--periods", action="store_true", help="backfill every weekly and monthly story")
    ap.add_argument("--llm-weeks", type=int, default=0)
    ap.add_argument("--llm-months", action="store_true")
    ap.add_argument("--rewrite", default="", help="comma-separated days: write the story again from the stored facts")
    a = ap.parse_args()
    try:
        with db.JobRun("daily_story") as r, db.connect() as conn:
            if a.periods:
                r.stats = backfill_periods(conn, dt.date.fromisoformat(a.until) if a.until else pacific_yesterday(), a.llm_weeks, a.llm_months)
                db.log("daily_story periods:", r.stats)
            elif a.rewrite:
                r.stats = rewrite_stories(conn, [dt.date.fromisoformat(x) for x in a.rewrite.split(",") if x.strip()])
                db.log("daily_story rewrite:", r.stats)
            elif a.backfill:
                until = dt.date.fromisoformat(a.until) if a.until else pacific_yesterday()
                days = [dt.date.fromisoformat(x) for x in a.llm_days.split(",") if x.strip()]
                r.stats = backfill(conn, dt.date.fromisoformat(a.since), until, days)
            elif a.dry_run:
                d = dt.date.fromisoformat(a.day) if a.day else pacific_yesterday()
                out = run_day(conn, d, use_llm=not a.no_llm, dry_run=True)
                print(summarise(out["facts"]))
                print(json.dumps(out["story"], indent=1))
            else:
                d = dt.date.fromisoformat(a.day) if a.day else None
                r.stats = run_nightly(conn, d)
                db.log("daily_story ok:", r.stats)
    except Exception as e:                                                    # noqa: BLE001
        db.log("daily_story FAILED:", db.scrub(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
