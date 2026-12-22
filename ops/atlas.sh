#!/usr/bin/env bash
# Analysis view: the listings cache as an embedding atlas, at
# http://127.0.0.1:5055
#
#   ./ops/atlas.sh                       # real estate for sale
#   ./ops/atlas.sh car                   # vehicles (ARPENT_CARS=1)
#   ./ops/atlas.sh all 5060              # everything, on another port
#   tailscale serve --bg --https=10000 http://127.0.0.1:5055 # private, tailnet only
#
# Prefer tailscale serve to binding 0.0.0.0, which opens a port on the public IP
# and serves the cache to anyone who reaches it. The cache is
# read-only and holds no credentials, but it is also unauthenticated.
#
# Embedding Atlas (Apple, open source) embeds each ad body, projects it,
# auto-labels the clusters from their own keywords, and gives full-text search,
# a paginated table and per-column histograms. Colour by `sous_cotation` to see
# the underpriced ads separate from the rest.
#
# First run downloads a sentence-transformers model (~90 MB) into
# ~/.cache/huggingface and computes the projection; later runs reuse both.
# Read-only on the cache: no scrape, no BrightData spend.
set -euo pipefail

KIND="${1:-for_sale}"
PORT="${2:-5055}"
HOST="${3:-127.0.0.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/.cache/atlas/listings-$KIND.parquet"

cd "$ROOT"

if [ ! -x .venv/bin/embedding-atlas ]; then
  echo "embedding-atlas is not installed. It pulls torch, so install the CPU" >&2
  echo "build first or pip drags in ~6 GB of CUDA wheels:" >&2
  echo "  .venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch" >&2
  echo "  .venv/bin/pip install embedding-atlas" >&2
  exit 1
fi

.venv/bin/python scripts/export_atlas.py --kind "$KIND" -o "$OUT"

# 'texte' is a composed field (title + type + size + commune + body when there
# is one) — see scripts/export_atlas.py for why the body alone is not enough.
exec .venv/bin/embedding-atlas "$OUT" \
  --text texte \
  --umap-random-state 42 \
  --host "$HOST" --port "$PORT" --auto-port
