#!/usr/bin/env bash
# Put the latest verified snapshots back (listings.db, app.db, documents),
# where this machine's settings (LBC_CACHE_DB, LBC_APP_DB_URL,
# LBC_DOCUMENTS_DIR) say they live. Stop the site first.
#
#   ./ops/restore.sh ~/lbc-backups            # refuses to overwrite live data
#   ./ops/restore.sh ~/lbc-backups --force    # …unless told to
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
[ $# -ge 1 ] || { echo "usage: $0 BACKUP_DIR [--force]"; exit 2; }
exec "$PY" -m mcp_scraper.backup restore "$@"
