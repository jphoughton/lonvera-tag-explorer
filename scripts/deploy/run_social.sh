#!/bin/sh
# `social` service entrypoint (Railway cron, every 15 minutes): migrate (applies 313 once), then publish the due organic social slots (python -m etl.social_publish).
# SAFE BY DEFAULT: with SOCIAL_PUBLISH_ENABLED unset (or META_PAGE_TOKEN missing) the publisher logs that and exits 0 without any Meta call.
# Exits non-zero when migrate or the publisher fails, so Railway shows Failed.
set -u
mig_rc=0
python -m etl.migrate || mig_rc=$?
pub_rc=0
python -m etl.social_publish || pub_rc=$?
[ "$mig_rc" -eq 0 ] || echo "[run_social] etl.migrate failed (exit ${mig_rc})" >&2
if [ "$pub_rc" -ne 0 ]; then exit "$pub_rc"; fi
exit "$mig_rc"
