"""Weekly and monthly stories: the daily story's arithmetic over a whole period. Pure Python over a Panel (no database, no clock).

  week   ISO week, Monday to Sunday. Baseline = the same weekdays of the previous four weeks, pooled (an open week compares Monday..today with Monday..same weekday).
  month  calendar month. Baseline = the full previous month once the month is over; while it is open, the same number of days from the start of the previous month.

Ratios are sum / sum over the period's days. Totals (spend, new customers, revenue) are shown per day so periods of different lengths compare. A day whose core
source is not loaded is left out of both sides and named. Ad-level history starts 2026-05-06, so the first month with a baseline is June."""
from __future__ import annotations

import datetime as dt
import statistics

from . import daily_story_events as EV, daily_story_facts as F, daily_story_math as M, daily_story_narrative as N
from .daily_story_panel import START, Panel
from .daily_story_registry import BY_KEY

VERSION = "p1"
KINDS = ("week", "month")
NOUN = {"week": "week", "month": "month"}
ADDITIVE = ("spend_total", "spend_meta", "spend_google", "nc", "nc_rev")
KEYS = ("nc_roas", "aov", "cpnc", "spend_total", "spend_meta", "spend_google", "nc", "nc_rev", "cpm", "ctr", "cplc", "conv", "c2lpv", "lpv2atc", "atc2ic", "atc2nc", "meta_roas", "ad_roas")
CUTS = ("product", "stage", "structure", "cluster", "icp", "media", "format", "vendor")
PRIOR_PERIODS = 8
MIN_NOISE_PERIODS = 6
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def bounds(kind: str, d: dt.date) -> tuple[dt.date, dt.date]:
    """First and last calendar day of the week or month holding d."""
    if kind == "week":
        a = d - dt.timedelta(days=d.weekday())
        return a, a + dt.timedelta(days=6)
    a = d.replace(day=1)
    return a, (a + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


def day_range(a: dt.date, b: dt.date) -> list[dt.date]:
    return [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]


def span_label(a: dt.date, b: dt.date) -> str:
    s = f"{MONTHS[a.month - 1]} {a.day}"
    if a == b:
        return s
    return f"{s}-{b.day}" if a.month == b.month else f"{s} - {MONTHS[b.month - 1]} {b.day}"


def ready(panel: Panel, d: dt.date) -> bool:
    a = panel.acct.get(d, {})
    cov = panel.coverage.get("upstack_meta_attribution")
    return bool(a.get("has_meta") and a.get("has_orders") and a.get("has_google") and cov and cov["last_day"] and cov["last_day"] >= d)


def baseline_candidates(kind: str, start: dt.date, end: dt.date, closed: bool) -> list[dt.date]:
    if kind == "week":
        return sorted(x - dt.timedelta(days=7 * k) for k in range(1, 5) for x in day_range(start, end))
    pa, pb = bounds("month", start - dt.timedelta(days=1))
    return day_range(pa, pb if closed else min(pb, pa + (end - start)))


def _sums(panel: Panel, days: list[dt.date]) -> dict:
    return F.derive(F.acct_sums(panel, days)) if days else {}


def _per_day(key: str, v, n: int):
    return v / n if (key in ADDITIVE and v is not None and n) else v


def compute_facts(panel: Panel, kind: str, any_day: dt.date, asof: dt.date, memo: F.Memo | None = None) -> dict:
    memo = memo or F.Memo(panel)
    start, full_end = bounds(kind, any_day)
    end = min(full_end, asof)
    closed = end == full_end
    wanted = [x for x in day_range(start, end) if x >= START]
    days = [x for x in wanted if ready(panel, x)]
    bd = [x for x in baseline_candidates(kind, start, end, closed) if x >= START and ready(panel, x)]
    left_out = [x.isoformat() for x in day_range(start, end) if x not in days]
    base = {"version": VERSION, "kind": kind, "start": start.isoformat(), "end": end.isoformat(), "full_end": full_end.isoformat(), "closed": closed,
            "label": span_label(start, end), "days_used": len(days), "baseline_days_used": len(bd), "days_left_out": left_out,
            "baseline_label": ("the same weekdays in the previous 4 weeks" if kind == "week" else
                               ("the full previous month" if closed else "the same number of days at the start of the previous month"))}
    if not days or not bd or len(days) * 2 < len(day_range(start, end)):
        why = "ad-level history starts 2026-05-06, so there is no earlier period to compare with" if not bd else "most days of the period are not loaded"
        return {**base, "readiness": {"ready": False, "missing_core": [why]}, "cannot_see": [why]}
    md, mb = _sums(panel, days), _sums(panel, bd)
    prior = []
    cursor = start
    for _ in range(PRIOR_PERIODS):
        pa, pb = bounds(kind, cursor - dt.timedelta(days=1))
        got = [x for x in day_range(pa, pb) if x >= START and ready(panel, x)]
        cursor = pa
        if len(got) == len(day_range(pa, pb)):
            prior.append({"start": pa.isoformat(), "label": span_label(pa, pb), "nc_roas": _sums(panel, got).get("nc_roas")})
    hist = [p["nc_roas"] for p in prior if p["nc_roas"] is not None]
    metrics = {}
    for k in KEYS:
        v, b = _per_day(k, md.get(k), len(days)), _per_day(k, mb.get(k), len(bd))
        reg = BY_KEY.get(k, {})
        label = reg.get("label", k) + (" per day" if k in ADDITIVE else "")
        metrics[k] = {"label": label, "unit": reg.get("unit", "count"), "value": v, "baseline": b, "pct_vs_baseline": M.pct_change(v, b),
                      "total": md.get(k) if k in ADDITIVE else None, "z": None, "flag": None}
    if closed and len(hist) >= MIN_NOISE_PERIODS and metrics["nc_roas"]["value"] is not None and metrics["nc_roas"]["baseline"] is not None:
        sd = statistics.stdev(hist)
        if sd:
            z = (metrics["nc_roas"]["value"] - metrics["nc_roas"]["baseline"]) / sd
            metrics["nc_roas"].update(z=z, flag=M.flag(z, F.ZFLAG))
    cuts = {c: F.cut_table_over(panel, days, bd, [], c) for c in CUTS}
    changes = EV.ledger(panel, memo, days[-1], days_back=(days[-1] - start).days)
    changes = sorted(sorted(changes, key=lambda c: -(c["share_of_D_meta_spend"] or 0))[:30], key=lambda c: c["first_day"])
    g_days, g_bd = F.acct_sums(panel, days), F.acct_sums(panel, bd)
    kv = [panel.klaviyo[x] for x in days if x in panel.klaviyo]
    kb = [panel.klaviyo[x] for x in bd if x in panel.klaviyo]
    per = lambda rows, f: (sum(v[f] for r in rows for v in r.values()) / len(rows)) if rows else None
    sections = {"google": {"spend_per_day": _per_day("spend_google", g_days.get("g_spend"), len(days)), "base_spend_per_day": _per_day("spend_google", g_bd.get("g_spend"), len(bd))},
                "klaviyo": {"sends_per_day": per(kv, "sends"), "base_sends_per_day": per(kb, "sends"), "revenue_per_day": per(kv, "revenue"), "base_revenue_per_day": per(kb, "revenue"),
                            "basis": "Klaviyo-attributed; never added to new-customer revenue"}}
    cannot = ["any like-for-like control (periods differ in many ways at once, so no cause is established)",
              "promotions, offers and price changes", "checkout and payment steps beyond initiated checkout counts", "auction and competitor effects",
              "repeat, subscription and rebill behavior beyond order totals"]
    if left_out:
        cannot.insert(0, f"{len(left_out)} day(s) of this period that are not loaded: {', '.join(left_out[:6])}")
    facts = {**base, "readiness": {"ready": True, "missing_core": []}, "metrics": metrics,
             "decomposition": F.decomposition_over(panel, days, bd, "baseline = " + base["baseline_label"]),
             "prior_periods": prior, "cuts": cuts, "movers": {"families": F.family_movers_over(panel, days, bd)}, "changes": changes, "sections": sections, "cannot_see": cannot,
             "basis_notes": ["Headline NC ROAS = actual new-customer revenue / (Meta + Google spend); gross of tax and refunds", "Spend, new customers and revenue are per day so periods of different lengths compare"]}
    from .daily_story import _clean
    return _clean(facts)


# ------------------------------------------------------------------------------------------------------------------------------------ text

def system_prompt(kind: str) -> str:
    noun = NOUN[kind]
    s = N.SYSTEM_PROMPT.replace("why yesterday's ad performance was what it was", f"why a {noun}'s ad performance was what it was")
    s = s.replace("- Compare with the same-weekday baseline in the facts. Say whether the move is inside normal noise (|z| under 2) or outside it.",
                  f"- Compare with the baseline in the facts (see baseline_label) and name it. Spend, new customers and revenue are per day. Say whether the move is inside normal noise (|z| under 2) or outside it only when z is given; otherwise say no noise range is available. If closed is false, say the {noun} is not over. Use prior_periods to say how this {noun} sits against recent ones.")
    return s


def condense(f: dict) -> dict:
    out = {k: f.get(k) for k in ("kind", "label", "start", "end", "closed", "baseline_label", "days_used", "baseline_days_used", "days_left_out", "prior_periods", "cannot_see")}
    out["metrics"] = {k: {x: m.get(x) for x in ("label", "unit", "value", "baseline", "z", "flag", "total")} for k, m in f["metrics"].items() if m["value"] is not None}
    dec = f.get("decomposition")
    out["decomposition"] = None if not dec else {"pct_change_total": dec["pct_change"] * 100, "terms": [{"label": t["label"], "now": t["day"], "base": t["base"], "effect_on_nc_roas": t["pct_points"] * dec["base"]} for t in dec["terms"]]}
    mr = {}
    for cut, t in (f.get("cuts") or {}).items():
        if t and t.get("mix_rate"):
            rows = sorted([r for r in t["rows"] if r.get("effect")], key=lambda r: -abs(r["effect"]["total"]))[:3]
            mr[cut] = {"label": t["label"], "ad_attributed_roas": t["mix_rate"]["day"], "base": t["mix_rate"]["base"], "mix_effect": t["mix_rate"]["mix"], "rate_effect": t["mix_rate"]["rate"],
                       "biggest": [{"segment": r["key"], "share": r["share"], "base_share": r["base_share"], "roas": r["day"]["attr_roas"] if r["day"] else None, "base_roas": r["base"]["attr_roas"]} for r in rows]}
    out["mix_vs_rate"] = mr
    mv = (f.get("movers") or {}).get("families")
    if mv:
        out["top_ad_movers"] = [{"name": r["name"], "cluster": r["cluster"], "format": r["format"], "spend": r["spend"], "roas": r["attr_roas"], "base_roas": r["base_attr_roas"], "effect_points": r["total"]} for r in mv["rows"][:4]]
    out["changes"] = [{"first_day": c["first_day"], "what": c["label"], "detail": c["detail"]} for c in sorted(f.get("changes") or [], key=lambda c: -(c["share_of_D_meta_spend"] or 0))[:14]]
    out["google_and_email_per_day"] = f.get("sections")
    if f.get("context"):
        out["context"] = N.context_for_model(f["context"])
    return N._round(out)


def template(f: dict) -> dict:
    noun = NOUN[f["kind"]]
    if not f["readiness"]["ready"]:
        why = "; ".join(f["readiness"]["missing_core"])
        return {"headline": f"No story for {f['label']}: {why}.", "story": f"TLDR: no story for {f['label']}: {why}.\nCannot see: how this {noun} compares.", "confidence": {"data": "not ready"}, "cannot_see": f["cannot_see"]}
    h = f["metrics"]["nc_roas"]
    noise = ("outside normal noise" if h["flag"] else "inside normal noise") if h["z"] is not None else "no noise range yet"
    tl = (f"TLDR: new-customer return on ad spend (NC ROAS) was {N.num(h['value'])} for {f['label']}{'' if f['closed'] else f' (the {noun} is not over)'} vs {N.num(h['baseline'])} "
          f"for {f['baseline_label']} ({N.pct(h['pct_vs_baseline'], 0, True)}), {noise}.")
    lines = [tl]
    dec = f.get("decomposition")
    if dec:
        lines.append("Biggest steps, in NC ROAS points: " + "; ".join(N._driver_phrase(t, dec["base"]) for t in sorted(dec["terms"], key=lambda t: -abs(t["pct_points"]))[:3]) + ".")
    s, c = f["metrics"]["spend_total"], f["metrics"]["nc"]
    lines.append(f"Spend per day {N.money(s['value'])} vs {N.money(s['baseline'])}; new customers per day {N.num(c['value'], 0)} vs {N.num(c['baseline'], 0)}.")
    t = (f.get("cuts") or {}).get("structure")
    if t and t.get("mix_rate"):
        mr = t["mix_rate"]
        lines.append(f"By campaign structure, ad-attributed ROAS moved {mr['change']:+.2f}: spend mix {mr['mix']:+.2f}, per-dollar rate {mr['rate']:+.2f}.")
    mv = (f.get("movers") or {}).get("families")
    if mv and mv["rows"]:
        r = mv["rows"][0]
        lines.append(f"Top ad mover: {r['name'][:40]} ({r['cluster']}), {N.pct(r['share'], 0)} of spend vs {N.pct(r['base_share'], 0)}.")
    from . import story_context as SC
    seasonal = SC.template_line(f.get("context"))
    if seasonal:
        lines.insert(1, seasonal)
    lines.append("Cannot see: " + "; ".join(N._short_cannot(f["cannot_see"], 2)) + ".")
    return {"headline": tl.replace("TLDR: ", "", 1), "story": "\n".join(lines), "cannot_see": f["cannot_see"],
            "confidence": {"move": noise, "drivers": "exact arithmetic; shows which terms moved, not why", "cause": "not established: no randomized holdout or clean control"}}


def write_story(f: dict, use_llm: bool = True, caller=None) -> dict:
    if not use_llm:
        return {**template(f), "model": None, "source": "template", "note": ""}
    return N.generate(f, caller, template_fn=template, condense_fn=condense, system=system_prompt(f["kind"]))
