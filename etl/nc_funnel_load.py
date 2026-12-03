"""Load the Checkout Champ and Shopify-session counts of the new-customer conversion view BY HAND (the app holds no credential for either).

    python -m etl.nc_funnel_load --dir <folder> [--dry-run]

The folder holds champ.csv and / or shopify_sessions.csv with the header  grain,period_start,data_to,product,checkout,source,step,value
(aggregate counts only, no identifiers). A file REPLACES everything of its source. How the counts are defined: docs/NC_CONVERSION.md.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os

from . import db

FILES = {"champ.csv": "champ", "shopify_sessions.csv": "shopify"}
COLS = ["grain", "period_start", "data_to", "product", "checkout", "source", "step", "value"]


def read(path: str, source: str) -> list[tuple]:
    with open(path, newline="") as fh:
        got = csv.DictReader(fh)
        if got.fieldnames != COLS:
            raise SystemExit(f"{path}: header must be {','.join(COLS)}")
        rows = [(r["grain"], dt.date.fromisoformat(r["period_start"]), dt.date.fromisoformat(r["data_to"]), r["product"], r["checkout"], r["source"], r["step"], int(r["value"])) for r in got]
    if not rows or any(r[5] != source for r in rows):
        raise SystemExit(f"{path}: empty, or a row whose source is not {source}")
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    found = [(os.path.join(a.dir, f), s) for f, s in FILES.items() if os.path.exists(os.path.join(a.dir, f))]
    if not found:
        raise SystemExit("neither champ.csv nor shopify_sessions.csv is in that folder")
    url = os.environ.get("DATABASE_PUBLIC_URL") or os.environ.get("DATABASE_URL")
    with db.JobRun("nc_funnel_load", url) as job, db.connect(url, autocommit=True) as conn:
        total = 0
        for path, source in found:
            rows = read(path, source)
            if not a.dry_run:
                with conn.transaction():
                    conn.execute("DELETE FROM nc_funnel_values WHERE source = %s", (source,))
                    db.bulk_copy(conn, "nc_funnel_values", COLS, rows)
            total += len(rows)
        job.rows_written, job.stats = 0 if a.dry_run else total, {"files": [os.path.basename(p) for p, _ in found], "dry_run": a.dry_run}
        job.data_through = max(r[2] for p, s in found for r in read(p, s))


if __name__ == "__main__":
    main()
