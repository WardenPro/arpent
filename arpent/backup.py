"""Snapshots of what cannot be rebuilt, read back before they count, and
their restore.

    python -m arpent.backup [DIR]              # default ~/arpent-backups
    python -m arpent.backup restore DIR [--force]
    (in compose: docker compose exec api python -m arpent.backup /data/backups)

Three things: `listings.db` (its `price_history` is the one dataset that no
re-scrape brings back), the site's `app.db` (accounts, conversations, quotas,
audit log), the PDFs people sent, and the BrightData credentials typed on
the site (`brightdata.secret`, copied as is: it stays encrypted, and opens
only with the ARPENT_SECRET_KEY of `.env`, which is not in the backup). DVF and
the rest re-download.

SQLite files go through sqlite3's backup API, not cp: in WAL mode a byte copy
taken while a writer holds the file can miss committed pages still in the
-wal sidecar. Every snapshot is read back (integrity_check, rows per table,
members of the archive) and only then published as `<name>-latest`. A
snapshot nobody read back is a hope, not a backup.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import sqlite3
import subprocess  # nosec B404 — pg_dump only, fixed argv, no shell
import sys
import tarfile
import time
from pathlib import Path

from . import dblock, paths

KEEP = int(os.getenv("KEEP", "14"))


class BackupError(RuntimeError):
    pass


def listings_path() -> Path:
    return Path(os.path.expanduser(os.getenv("ARPENT_CACHE_DB", str(paths.data_home() / "listings.db"))))


def app_url() -> str:
    from .appdb import db

    return db.database_url()


def sqlite_file(url: str) -> Path | None:
    """The file behind a sqlite:/// URL; None for any other engine."""
    return Path(url.split("///", 1)[1]) if url.startswith("sqlite:///") else None


def documents_dir() -> Path:
    from .documents import store

    return store.root()


def _unique(dest_dir: Path, prefix: str, suffix: str) -> Path:
    # Two runs in the same second must not overwrite each other.
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest, n = dest_dir / f"{prefix}-{stamp}{suffix}", 1
    while dest.exists():
        n += 1
        dest = dest_dir / f"{prefix}-{stamp}-{n}{suffix}"
    return dest


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    # Table names come from sqlite_master itself, quoted: not user input.
    return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]  # nosec B608
            for n in sorted(names)}


def _copy_sqlite(src: Path, dest: Path) -> list[str]:
    """Copies, then returns what is wrong with the copy (empty = verified)."""
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    out = sqlite3.connect(str(dest))
    try:
        with out:
            source.backup(out)
        # One self-contained file: left in WAL, merely opening the snapshot
        # would spawn -shm/-wal beside it.
        out.execute("PRAGMA journal_mode=DELETE")
        before, after = _counts(source), _counts(out)
        integrity = out.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        source.close()
        out.close()
    problems = [f"integrity_check: {integrity}"] if integrity != "ok" else []
    return problems + [f"{t}: {n} rows -> {after.get(t)}" for t, n in before.items() if after.get(t) != n]


def snapshot_sqlite(src: Path, dest_dir: Path, prefix: str, keep: int = KEEP) -> Path:
    if not src.is_file():
        raise BackupError(f"no database at {src}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique(dest_dir, prefix, ".db")
    try:
        with dblock.using(dblock.PYTHON):  # `src` may be listings.db
            problems = _copy_sqlite(src, dest)
    except BaseException as e:
        # A partial file would count toward `keep`: a source that stays
        # unreadable would, run after run, rotate away every good snapshot.
        dest.unlink(missing_ok=True)
        raise BackupError(f"{prefix}: backup failed, nothing written: {type(e).__name__}: {e}") from e
    if problems:
        bad = dest.with_suffix(".db.SUSPECT")
        dest.rename(bad)
        raise BackupError(f"{prefix}: snapshot rejected ({'; '.join(problems)}), kept at {bad}")
    _publish(dest, dest_dir / f"{prefix}-latest.db", f"{prefix}-20*.db", keep)
    return dest


def _publish(dest: Path, latest: Path, pattern: str, keep: int) -> None:
    # Copied beside it, on disk, then renamed over it in one step. Written into
    # it, a copy cut short (a full disk, a kill) would leave a truncated latest,
    # restored as is, and fresh enough that `due` waits a day before retrying.
    partial = latest.with_name(latest.name + ".partial")
    try:
        with open(dest, "rb") as src, open(partial, "wb") as out:
            shutil.copyfileobj(src, out)
            out.flush()
            os.fsync(out.fileno())
        shutil.copystat(dest, partial)
        os.replace(partial, latest)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    # By mtime, not by name: the collision suffix ("…-2.db") sorts before
    # "….db". The run's own output is never a candidate. Named snapshots do
    # not match the pattern and are never touched.
    olds = sorted((p for p in dest.parent.glob(pattern) if p != dest), key=lambda p: p.stat().st_mtime)
    for old in olds[:max(0, len(olds) - (keep - 1))]:
        old.unlink()


def archive_documents(src: Path, dest_dir: Path, keep: int = KEEP) -> Path | None:
    if not src.is_dir():
        return None
    # The list is taken once: an upload during the archive is in the next one.
    files = sorted(p for p in src.rglob("*") if p.is_file())
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique(dest_dir, "documents", ".tar.gz")
    with tarfile.open(dest, "w:gz") as tar:
        for f in files:
            tar.add(f, arcname=str(f.relative_to(src)))
    with tarfile.open(dest, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
    if len(members) != len(files):
        dest.rename(dest.with_name(dest.name + ".SUSPECT"))
        raise BackupError(f"documents: {len(files)} files, {len(members)} archived")
    _publish(dest, dest_dir / "documents-latest.tar.gz", "documents-20*.tar.gz", keep)
    return dest


def _pg_dump(url: str, dest_dir: Path, keep: int) -> Path:
    if not shutil.which("pg_dump"):
        raise BackupError("la base du site est en Postgres et pg_dump est absent : installer "
                          "postgresql-client (l'image deploy/Dockerfile l'embarque)")
    dest = _unique(dest_dir, "app", ".dump")
    plain = url.replace("+psycopg", "", 1)
    subprocess.run(["pg_dump", "--format=custom", f"--file={dest}", f"--dbname={plain}"],  # nosec B603 B607
                   check=True, timeout=3600)
    _publish(dest, dest_dir / "app-latest.dump", "app-20*.dump", keep)
    return dest


def backup_all(dest_dir: Path, keep: int = KEEP) -> list[Path]:
    """Every snapshot this host can take. A missing source is skipped (an
    install without listings yet); a failing one raises after the others."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    done: list[Path] = []
    errors: list[str] = []
    for job in (_listings_job, _app_job, _documents_job, _secrets_job):
        try:
            made = job(dest_dir, keep)
        except (BackupError, OSError, sqlite3.Error, subprocess.SubprocessError) as e:
            errors.append(str(e))
            continue
        if made:
            done.append(made)
    if errors:
        raise BackupError("; ".join(errors))
    return done


def _listings_job(dest_dir: Path, keep: int) -> Path | None:
    src = listings_path()
    return snapshot_sqlite(src, dest_dir, "listings", keep) if src.is_file() else None


def _app_job(dest_dir: Path, keep: int) -> Path | None:
    url = app_url()
    src = sqlite_file(url)
    if src is None:
        return _pg_dump(url, dest_dir, keep)
    return snapshot_sqlite(src, dest_dir, "app", keep) if src.is_file() else None


def _documents_job(dest_dir: Path, keep: int) -> Path | None:
    return archive_documents(documents_dir(), dest_dir, keep)


def _secrets_job(dest_dir: Path, keep: int) -> Path | None:
    from . import brd_secrets

    src = brd_secrets.path()
    if not src.is_file():
        return None
    dest = _unique(dest_dir, "brightdata", ".secret")
    shutil.copyfile(src, dest)
    dest.chmod(0o600)
    _publish(dest, dest_dir / "brightdata-latest.secret", "brightdata-20*.secret", keep)
    return dest


def due(dest_dir: Path, hours: float, now: float | None = None) -> bool:
    """Whether the last full backup is older than `hours` (or missing)."""
    latest = dest_dir / "app-latest.db"
    if not latest.exists():
        latest = dest_dir / "app-latest.dump"
    return not latest.exists() or (now or time.time()) - latest.stat().st_mtime >= hours * 3600


def restore(src_dir: Path, *, force: bool = False) -> list[Path]:
    """Puts the `-latest` snapshots back where this host's settings say.
    Refuses to overwrite live data unless forced: a restore aimed at the
    wrong machine must not be the incident."""
    app_file = sqlite_file(app_url())
    if app_file is None:
        raise BackupError("base en Postgres : restaurer app-latest.dump avec pg_restore")
    from . import brd_secrets

    plan = [(src_dir / "listings-latest.db", listings_path()), (src_dir / "app-latest.db", app_file),
            (src_dir / "brightdata-latest.secret", brd_secrets.path())]
    archive, docs = src_dir / "documents-latest.tar.gz", documents_dir()
    busy = [t for s, t in plan if s.exists() and t.exists()]
    if archive.exists() and docs.is_dir() and any(docs.iterdir()):
        busy.append(docs)
    if busy and not force:
        raise BackupError(f"déjà présent, rien n'est écrasé sans --force : {', '.join(map(str, busy))}")
    restored = []
    for src, target in plan:
        if src.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            for stale in (target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
                stale.unlink(missing_ok=True)
            shutil.copy2(src, target)
            restored.append(target)
    if archive.exists():
        docs.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(docs, filter="data")  # nosec B202 — "data" refuses links and escapes
        restored.append(docs)
    return restored


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m arpent.backup", description=__doc__.splitlines()[0])
    parser.add_argument("args", nargs="*", help="[DIR] | restore DIR")
    parser.add_argument("--force", action="store_true", help="restore: écraser les données présentes")
    ns = parser.parse_args(argv)
    try:
        if ns.args[:1] == ["restore"] and len(ns.args) == 2:
            for path in restore(Path(ns.args[1]), force=ns.force):
                print(f"restauré : {path}")
            return 0
        if len(ns.args) > 1:
            parser.error("usage: [DIR] | restore DIR")
        dest = Path(ns.args[0]) if ns.args else Path.home() / "arpent-backups"
        for path in backup_all(dest):
            print(f"{path}  ({path.stat().st_size / 1e6:.1f} MB) vérifié")
        return 0
    except BackupError as e:
        print(f"ÉCHEC : {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
