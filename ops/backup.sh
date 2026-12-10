#!/usr/bin/env bash
# Snapshot everything that cannot be rebuilt, verify it, rotate old ones:
# listings.db (price_history), the site's app.db and the PDFs people sent.
#
#   ./ops/backup.sh                    # -> ~/arpent-backups/
#   ./ops/backup.sh /mnt/disk/backups  # elsewhere
#   KEEP=30 ./ops/backup.sh            # keep 30 of each instead of 14
#
# With the refresh timer writing twice a day, a snapshot taken once by hand
# goes stale immediately — schedule this (or set ARPENT_BACKUP_DIR for arpent-worker,
# which then takes one a day). The logic, and why each step is there, lives in
# arpent/backup.py; restore with ./ops/restore.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
exec "$PY" -m arpent.backup "${1:-$HOME/arpent-backups}"
