#!/usr/bin/env bash
# Portable stdio launcher for a desktop client or a service supervisor.
# Set DISPLAY or HEADLESS in the environment when using the local browser.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${ARPENT_PYTHON:-$ROOT/.venv/bin/python}"

cd "$ROOT"
export PYTHONUNBUFFERED=1

if [ -n "${ARPENT_MCP_LOG:-}" ]; then
  exec "$PYTHON" -u -m arpent.server 2>>"$ARPENT_MCP_LOG"
fi
exec "$PYTHON" -u -m arpent.server
