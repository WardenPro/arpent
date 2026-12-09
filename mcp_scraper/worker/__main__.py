"""`lbc-worker`: checks the saved searches' alerts every few minutes.

    lbc-worker              # every LBC_WORKER_INTERVAL seconds (default 900)
    lbc-worker --once       # one pass, then exit (cron, tests, debugging)

With LBC_BACKUP_DIR set, it also takes the daily backup (mcp_scraper/backup.py)
once the last one is LBC_BACKUP_HOURS old (24 by default): a container stack
then needs no cron of its own.

A plain loop rather than a scheduler library: there is one job, its period
is fixed, and a pass that overruns simply delays the next one. A pass that
fails (database away, DuckDB locked) is logged and retried at the next tick;
the watermarks make the retry pick up exactly where it stopped.
"""
from __future__ import annotations

import argparse
import logging
import os
import time
from pathlib import Path

from .. import backup, logs
from ..appdb import db as appdb
from . import alerts, mail

log = logging.getLogger("lbc.worker")


def tick() -> alerts.Pass:
    result = alerts.run_once()
    with appdb.session() as db:
        mailed = mail.send_digests(db, int(time.time()))
    log.info("alerts: %d searches, %d notifications, %d failed, %d mails",
             result.searches, result.created, len(result.failed), mailed)
    return result


def maybe_backup(now: float | None = None) -> bool:
    """The daily backup, when one is configured and due. Never raises: a
    failed backup is logged loudly, and the alerts keep running."""
    target = os.getenv("LBC_BACKUP_DIR")
    if not target or not backup.due(Path(target), float(os.getenv("LBC_BACKUP_HOURS", "24")), now):
        return False
    try:
        made = backup.backup_all(Path(target))
    except Exception as e:  # noqa: BLE001 — BackupError or anything unexpected
        log.error("backup FAILED: %s", e)
        return False
    log.info("backup: %d snapshots verified in %s", len(made), target)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lbc-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="une passe, puis quitter")
    parser.add_argument("--interval", type=float,
                        default=float(os.getenv("LBC_WORKER_INTERVAL", "900")))
    args = parser.parse_args(argv)
    logs.setup()
    while True:
        try:
            tick()
        except Exception as e:  # noqa: BLE001 — the loop outlives any one pass
            log.warning("alerts: pass failed: %s", type(e).__name__)
            if args.once:
                return 1
        maybe_backup()
        if args.once:
            return 0
        time.sleep(max(30.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
