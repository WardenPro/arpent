#!/usr/bin/env bash
# Serve the market map at http://127.0.0.1:8002
#
#   ./ops/map.sh                 # default host/port
#   tailscale serve --bg --https=4443 http://127.0.0.1:8002  # private, tailnet only
#
# Prefer tailscale serve to binding 0.0.0.0, which opens a port on the public IP
# and serves the cache to anyone who reaches it. The cache is
# read-only and holds no credentials, but it is also unauthenticated.
#
# Read-only on both databases: it never scrapes, so it cannot spend BrightData
# credit, and it opens the listings SQLite with READ_ONLY so the MCP server
# keeps its write lock.
set -euo pipefail

HOST="${1:-127.0.0.1}"
PORT="${2:-8002}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DVF="${DVF_DB_PATH:-$ROOT/.cache/dvf/dvf.duckdb}"

if [ ! -f "$DVF" ]; then
  echo "no DVF database at $DVF — build it with docker/dvf, then docker/dvf/build_h3.py" >&2
  exit 1
fi

cd "$ROOT"
exec .venv/bin/python -m mcp_scraper.web --host "$HOST" --port "$PORT"
