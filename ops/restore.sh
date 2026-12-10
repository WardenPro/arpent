#!/usr/bin/env bash
# Put the latest verified snapshots back (listings.db, app.db, documents),
# where this machine's settings (ARPENT_CACHE_DB, ARPENT_APP_DB_URL,
# ARPENT_DOCUMENTS_DIR) say they live. Stop the site first.
#
#   ./ops/restore.sh ~/arpent-backups            # refuses to overwrite live data
#   ./ops/restore.sh ~/arpent-backups --force    # …unless told to
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
[ $# -ge 1 ] || { echo "usage: $0 BACKUP_DIR [--force]"; exit 2; }
exec "$PY" -m arpent.backup restore "$@"
