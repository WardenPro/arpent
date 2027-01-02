"""`arpent-worker`: the alerts on searches and favourites, and the agents' background runs.

    arpent-worker              # alerts and veille every ARPENT_WORKER_INTERVAL seconds (default 900)
    arpent-worker --once       # one pass of each, then exit (cron, tests, debugging)

On the same tick, the saved searches with a veille IA that is due are run
live and their best new ads notified (`watch.py`): that needs the assistant's
settings too, for the model that picks and the MCP server that searches.
Then what both found is pushed to the devices people opted in on, when
ARPENT_VAPID_PRIVATE_KEY is set (`push.py`).

Agent runs (`assistant/runs.py`) are looked for every ARPENT_RUNS_POLL seconds
(default 5) and answered ARPENT_RUNS_CONCURRENCY at a time (default 2, 0 turns
them off): the worker then needs the assistant's settings, like the API —
ARPENT_PROVIDERS, ARPENT_MCP_URL and ARPENT_MCP_TOKEN. On the same poll, the agent
schedules due by then are turned into queued runs (`assistant/schedules.py`),
before the queue is claimed.

On the same tick, ARPENT_LIVENESS_BATCH cached ads (500 by default, 0 turns it
off) are checked through their photos, for free (`arpent/liveness.py`), the
favourites first, and the ads stored without a photo leave the site; then whoever kept a removed ad in their favourites is told
(`favorites.py`), as they are, with the alerts, of a favourite that got cheaper.

On the same tick too, a few prices are read again through BrightData, up to
ARPENT_PRICE_WATCH_USD_PER_DAY (0.10 by default, 0 turns it off): the favourites,
then the areas of the saved searches with an alert or a veille that does not
search live itself (`prices.py`).
It goes on beside the loop, since a paid page can take minutes; what it finds is
told at the next tick.

Each tick starts by reading the sales no write read (`store.read_sales`), which
are in no median until then: an older build changed their words, say. The worker's
first opening of listings.db after a deployment reads those of the old rules.

It then indexes the words of the ads no write indexed
(`arpent/wordindex.py`): every ad after a migration, then those another
program or an earlier build wrote.

At start, then every ARPENT_INIT_HOURS (24 by default), it runs `arpent-init`
in a child process (arpent/bootstrap.py): the reference data in dvf.duckdb
(sales, cadastre, stations and schools, rents) built when missing, rebuilt
when out of date, swapped in under the site's feet. Its own process, so a
build that runs out of memory takes nothing else down. ARPENT_INIT=0 turns
it off.

With ARPENT_BACKUP_DIR set, it also takes the daily backup (arpent/backup.py)
once the last one is ARPENT_BACKUP_HOURS old (24 by default): a container stack
then needs no cron of its own.

A plain loop rather than a scheduler library: a few jobs with fixed periods,
and an alerts pass that overruns simply delays the next one (it runs in a
thread, so the agent runs go on meanwhile). A pass that
fails (database away, DuckDB locked) is logged and retried at the next tick;
the watermarks make the retry pick up exactly where it stopped.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from .. import backup, liveness, logs, store
from ..appdb import db as appdb
from ..assistant import config as cfg, runs, schedules, service
from . import alerts, favorites, mail, prices, push, watch

log = logging.getLogger("arpent.worker")


def tick() -> alerts.Pass:
    result = alerts.run_once()
    with appdb.session() as db:
        try:
            # After the searches: one that matches the same drop tells it first.
            cheaper = favorites.notify_drops(db)
        except Exception as e:  # noqa: BLE001 — listings.db locked: the searches' mails still go
            db.rollback()
            cheaper = 0
            log.warning("favorites: price drops failed: %s", type(e).__name__)
        mailed = mail.send_digests(db, int(time.time()))
    log.info("alerts: %d searches, %d notifications, %d failed, %d favourite(s) cheaper, %d mails",
             result.searches, result.created, len(result.failed), cheaper, mailed)
    return result


def index_tick() -> int:
    """The keyword searches of this pass, and of the site until the next one,
    then read the index and not every text."""
    indexed = store.index_words()
    if indexed:
        log.info("words: %d ad(s) indexed", indexed)
    return indexed


def sales_tick() -> int:
    """The sales no write read: they are in no median until read."""
    read = store.read_sales()
    if read:
        log.info("sales: %d ad(s) read", read)
    return read


def push_tick() -> int:
    """What the alerts and the veille just found, to the devices opted in."""
    with appdb.session() as db:
        reached = push.send_pending(db, int(time.time()))
    if reached:
        log.info("push: %d device(s) reached", reached)
    return reached


async def watch_tick(assistant: service.Assistant) -> watch.WatchPass:
    result = await watch.run_once(assistant)
    if result.searches:
        log.info("watch: %d searches, %d live, %d picks, %d failed",
                 result.searches, result.live, result.picked, len(result.failed))
    return result


async def liveness_tick() -> liveness.Pass:
    """The ads without a photo off the site, the photo check, favourites first,
    then the removed favourites notified."""
    if liveness.batch_size() == 0:
        return liveness.Pass()

    def favourite_ids() -> list[str]:
        with appdb.session() as db:
            return favorites.favourite_ids(db)

    def notify() -> int:
        with appdb.session() as db:
            return favorites.notify_gone(db)

    kept = await asyncio.to_thread(favourite_ids)
    bare = await asyncio.to_thread(liveness.retire_without_photos, kept)
    if bare:
        log.info("liveness: %d ad(s) without a photo taken off the site, kept as data", bare)
    result = await liveness.run_once(priority=kept)
    told = await asyncio.to_thread(notify)
    if told:
        log.info("favorites: %d removed ad(s) notified", told)
    return result


class PriceWatch:
    """The re-reading of prices, one pass at a time, beside the loop."""

    def __init__(self, assistant: Callable[[], service.Assistant]) -> None:
        self.assistant = assistant
        self.task: asyncio.Task[None] | None = None

    def start(self) -> bool:
        """Start a pass unless one is still going; whether it did."""
        if self.task is not None and not self.task.done():
            return False
        self.task = asyncio.create_task(self.run())
        return True

    async def run(self) -> None:
        try:
            result = await prices.run_once(self.assistant)
        except Exception as e:  # noqa: BLE001 — a database away: next tick
            log.warning("prices: pass failed: %s", type(e).__name__)
            return
        if result.calls or result.stopped not in (None, "off", "unconfigured"):
            log.info("prices: %d page(s), %d favourite(s), %d area(s), $%.4f, stopped: %s",
                     result.calls, result.favorites, result.areas, result.usd,
                     result.stopped or "no")


def maybe_backup(now: float | None = None) -> bool:
    """The daily backup, when one is configured and due. Never raises: a
    failed backup is logged loudly, and the alerts keep running."""
    target = os.getenv("ARPENT_BACKUP_DIR")
    if not target or not backup.due(Path(target), float(os.getenv("ARPENT_BACKUP_HOURS", "24")), now):
        return False
    try:
        made = backup.backup_all(Path(target))
    except Exception as e:  # noqa: BLE001 — BackupError or anything unexpected
        log.error("backup FAILED: %s", e)
        return False
    log.info("backup: %d snapshots verified in %s", len(made), target)
    return True


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


class DataRefresh:
    """`arpent-init` in a child process, at start and every `hours` after;
    never two at once (a rebuild of the sales takes an hour or so)."""

    def __init__(self, hours: float) -> None:
        self.period = hours * 3600
        self.next_at = 0.0
        self.proc: asyncio.subprocess.Process | None = None

    async def tick(self, now: float | None = None) -> bool:
        """Start a run when one is due; whether it did."""
        if os.getenv("ARPENT_INIT", "1") == "0":
            return False
        if self.proc is not None and self.proc.returncode is None:
            return False
        now = time.monotonic() if now is None else now
        if now < self.next_at:
            return False
        # ARPENT_INIT_REFRESH=1 asks for one full rebuild, at start: not every day.
        env = dict(os.environ) if self.next_at == 0.0 else {**os.environ, "ARPENT_INIT_REFRESH": "0"}
        self.next_at = now + self.period
        try:
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "arpent.bootstrap", stdin=asyncio.subprocess.DEVNULL,
                env=env)
        except OSError as e:
            log.warning("init: not started: %s", e)
            return False
        return True


class Runs:
    """The agent runs being answered, at most `limit` at a time."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.tasks: set[asyncio.Task[str]] = set()
        self._assistant: service.Assistant | None = None
        self._config_mtime: float | None = None

    @property
    def assistant(self) -> service.Assistant:
        # providers.yaml is read when first needed, and again once it changed (a
        # model renamed on the admin page).
        mtime = _mtime(cfg.config_path())
        if self._assistant is None:
            self._assistant = service.Assistant()
        elif mtime != self._config_mtime:
            self._assistant.config = cfg.load()
        self._config_mtime = mtime
        return self._assistant

    def start_due(self) -> int:
        """Claim queued runs while there is room; returns how many started."""
        if self.limit <= 0:
            return 0
        started = 0
        with appdb.session() as db:
            if swept := runs.sweep(db):
                log.warning("runs: %d interrupted run(s) ended", swept)
            planned = schedules.fire_due(
                db, offered_models=lambda: self.assistant.config.model_ids())
            if planned:
                log.info("schedules: %d occurrence(s) turned into runs", len(planned))
            while len(self.tasks) < self.limit and (run_id := runs.claim(db)):
                task = asyncio.create_task(runs.execute(self.assistant, run_id))
                self.tasks.add(task)
                task.add_done_callback(self._done)
                started += 1
        return started

    def _done(self, task: asyncio.Task[str]) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is None:
            log.info("runs: one run %s", task.result())

    async def drain(self) -> None:
        """--once: every queued run, then return."""
        while self.start_due() or self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)


async def serve(args: argparse.Namespace) -> int:
    pool = Runs(int(os.getenv("ARPENT_RUNS_CONCURRENCY", "2")))
    poll = max(1.0, float(os.getenv("ARPENT_RUNS_POLL", "5")))
    alerts_at = 0.0
    data = DataRefresh(float(os.getenv("ARPENT_INIT_HOURS", "24")))
    price_watch = PriceWatch(lambda: pool.assistant)
    while True:
        if not args.once:
            await data.tick()
        if time.monotonic() >= alerts_at:
            alerts_at = time.monotonic() + max(30.0, args.interval)
            if args.once:
                await price_watch.run()
            else:
                price_watch.start()
            try:
                await asyncio.to_thread(sales_tick)
            except Exception as e:  # noqa: BLE001 — listings.db locked: next tick
                log.warning("sales: pass failed: %s", type(e).__name__)
            try:
                await asyncio.to_thread(index_tick)
            except Exception as e:  # noqa: BLE001 — listings.db locked: the searches read every text
                log.warning("words: pass failed: %s", type(e).__name__)
            try:
                await asyncio.to_thread(tick)
            except Exception as e:  # noqa: BLE001 — the loop outlives any one pass
                log.warning("alerts: pass failed: %s", type(e).__name__)
                if args.once:
                    return 1
            try:
                await watch_tick(pool.assistant)
            except Exception as e:  # noqa: BLE001 — no providers file, database away…
                log.warning("watch: pass failed: %s", type(e).__name__)
                if args.once:
                    return 1
            try:
                await liveness_tick()
            except Exception as e:  # noqa: BLE001 — listings.db locked, network away…
                log.warning("liveness: pass failed: %s", type(e).__name__)
            try:
                await asyncio.to_thread(push_tick)
            except Exception as e:  # noqa: BLE001 — database away: next tick
                log.warning("push: pass failed: %s", type(e).__name__)
            await asyncio.to_thread(maybe_backup)
        try:
            if args.once:
                await pool.drain()
                return 0
            pool.start_due()
        except Exception as e:  # noqa: BLE001 — database away: retried at the next poll
            log.warning("runs: pass failed: %s", type(e).__name__)
            if args.once:
                return 1
        await asyncio.sleep(poll)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="arpent-worker", description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true", help="une passe, puis quitter")
    parser.add_argument("--interval", type=float,
                        default=float(os.getenv("ARPENT_WORKER_INTERVAL", "900")))
    args = parser.parse_args(argv)
    logs.setup()
    return asyncio.run(serve(args))


if __name__ == "__main__":
    raise SystemExit(main())
