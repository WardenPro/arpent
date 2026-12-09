#!/usr/bin/env bash
# Browse the listings cache in a real UI, with faceting and free SQL.
#
#   ./ops/browse.sh              # http://127.0.0.1:8001
#   tailscale serve --bg --https=8443 http://127.0.0.1:8001  # private, tailnet only
#
# Read-only: `--immutable` opens the file without taking a write lock, so this
# is safe to run while the MCP server is scraping.
set -euo pipefail

HOST="${1:-127.0.0.1}"
PORT="${2:-8001}"
DB="${LBC_CACHE_DB:-$HOME/.lbc-cache/listings.db}"

if [ ! -f "$DB" ]; then
  echo "no cache database at $DB" >&2
  exit 1
fi

exec "$(dirname "$0")/../.venv/bin/datasette" \
  --immutable "$DB" \
  --host "$HOST" --port "$PORT" \
  --setting sql_time_limit_ms 5000 \
  --setting facet_time_limit_ms 3000 \
  --setting default_page_size 50
