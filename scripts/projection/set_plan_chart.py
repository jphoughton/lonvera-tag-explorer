"""Put the plan of record (and every scenario that holds its own copy of the params) on the new QuickBooks chart, through the app's own scenario write path.

    DATABASE_URL=... PYTHONPATH=. python scripts/projection/set_plan_chart.py            # dry run: prints what would change
    DATABASE_URL=... PYTHONPATH=. python scripts/projection/set_plan_chart.py --apply    # writes (version bump + audit row per scenario)
    ... --chart sheet --apply                                                            # put the same scenarios back on the sheet chart

Targets: the default scenario ('current'), and every live frozen scenario (a frozen scenario reads nothing from its base, so it does not follow `current`).
Live unfrozen scenarios inherit params.pnl.chart through base_slug and need no write. Idempotent: a scenario already on the chart is left alone.
Dump the rows first (`SELECT * FROM proj_scenarios`) when running this against production.
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg
from psycopg.rows import dict_row

from app.projection import scenarios

ACTOR = "ops: plan on qb2026 chart"


def targets(conn) -> list[dict]:
    rows = conn.execute("SELECT slug, frozen, is_default, params FROM proj_scenarios WHERE archived_at IS NULL ORDER BY id").fetchall()
    return [r for r in rows if r["is_default"] or r["frozen"]]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--chart", default="qb2026", choices=("qb2026", "sheet"))
    a = ap.parse_args(argv)
    url = os.environ.get("DATABASE_PUBLIC_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL (or DATABASE_PUBLIC_URL) is required", file=sys.stderr)
        return 2
    with psycopg.connect(url, row_factory=dict_row) as conn:
        for r in targets(conn):
            have = ((r["params"] or {}).get("pnl") or {}).get("chart") or "sheet"
            if have == a.chart:
                print(f"{r['slug']:40s} already {a.chart}")
                continue
            print(f"{r['slug']:40s} {have} -> {a.chart}" + ("" if a.apply else "   (dry run)"))
            if a.apply:
                scenarios.update(conn, r["slug"], params={"pnl": {"chart": a.chart}}, actor=ACTOR)
                conn.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
