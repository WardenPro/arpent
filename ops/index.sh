#!/usr/bin/env bash
# Index every leboncoin listing of one kind in one department.
#
#   ./ops/index.sh 74                 # ventes immobilières en Haute-Savoie
#   ./ops/index.sh 74 for_rent        # locations
#   ./ops/index.sh 74 for_sale 2      # 2 pages en parallèle au lieu de 3
#
# This SPENDS BrightData credit: ~$0.5 for a department of 13 000 listings,
# on the Web Unlocker at a flat $0.0015 per page of 40 ads. Set
# BRD_MAX_USD_PER_DAY in .env to cap it — the sweep stops cleanly at the
# ceiling and resumes from its checkpoint on the next run.
#
# Chain (BACKEND=auto, the default): Web Unlocker first, then the residential
# proxy, then the local browser. Each tier is asked only when the one before
# missed. A miss is an error, a timeout (LBC_UNLOCKER_TIMEOUT, 150 s on the
# search page), a block page, or an empty page inside the count leboncoin
# announced. The unlocker's JSON route falls back to its HTML page before the
# proxy is asked. A page leboncoin reports as zero results is an answer and is
# not retried elsewhere. Pages that no tier could serve are counted in the
# report, not hidden.
#
# The unlocker leads because it is the cheapest page that lands: a flat $0.0015,
# against 410 KB × $8.40/GB = $0.0033 on the residential proxy, whose exits
# DataDome refuses most of the time (11 useful pages out of 83 in July 2026).
# BACKEND=unlocker pins the unlocker with no fallback; BACKEND=proxy and
# BACKEND=browser pin the others.
#
# The report ends with `pages_by_backend`: how many pages each tier served, and
# how many no tier could — the throughput measurement for this sweep.
#
# Progress is checkpointed to ~/.lbc-cache/sweep-leboncoin-<kind>-<dept>.json.
# Re-running is cheap: pages already stored are skipped. Delete that file to
# force a full re-scrape.
#
# Exit code 1 means the sweep stopped early (block or ceiling) and another
# pass is needed — the checkpoint makes that pass start where this one ended.
set -euo pipefail

DEPT="${1:?usage: ops/index.sh <department> [kind] [concurrency]}"
KIND="${2:-for_sale}"
CONC="${3:-4}"
BACKEND="${BACKEND:-auto}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

cd "$ROOT"
exec .venv/bin/python -m mcp_scraper.indexer \
  --department "$DEPT" --kind "$KIND" --backend "$BACKEND" \
  --concurrency "$CONC" --verbose
