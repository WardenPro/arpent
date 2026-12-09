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
# Pinned to the unlocker on purpose, against the default "auto" chain. The
# residential proxy looks cheaper and is not: 410 KB per page at $8.40/GB is
# $0.0033, twice the unlocker's flat rate, and once DataDome has the pool its
# hit rate collapses (measured 11 useful pages out of 83 attempts, July 2026)
# with every miss escalating to the unlocker anyway. Override with BACKEND=auto
# if a fresh zone makes the proxy worth trying again.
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
BACKEND="${BACKEND:-unlocker}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

cd "$ROOT"
exec .venv/bin/python -m mcp_scraper.indexer \
  --department "$DEPT" --kind "$KIND" --backend "$BACKEND" \
  --concurrency "$CONC" --verbose
