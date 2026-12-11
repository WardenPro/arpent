"""Backups of what cannot be rebuilt, read back, rotated, and restored."""
from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from arpent import backup
from arpent.worker import __main__ as worker


def _db(path: Path, rows: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")  # as the live databases are
    con.execute("CREATE TABLE price_history (id INTEGER, price INTEGER)")
    con.executemany("INSERT INTO price_history VALUES (?, ?)", [(i, i * 10) for i in range(rows)])
    con.commit()
    con.close()
    return path


def _rows(path: Path) -> int:
    con = sqlite3.connect(path)
    try:
        return int(con.execute("SELECT COUNT(*) FROM price_history").fetchone()[0])
    finally:
        con.close()


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A host with all three sources (app.db and documents come from conftest)."""
    monkeypatch.setenv("ARPENT_CACHE_DB", str(_db(tmp_path / "live" / "listings.db", 30)))
    _db(Path(os.environ["ARPENT_APP_DB_URL"].removeprefix("sqlite:///")), 7)
    docs = Path(os.environ["ARPENT_DOCUMENTS_DIR"])
    (docs / "u1").mkdir(parents=True)
    (docs / "u1" / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (docs / "u1" / "b.pdf").write_bytes(b"%PDF-1.4 b")
    return tmp_path


def test_backup_all_snapshots_and_publishes_each_source(site):
    out = site / "backups"
    made = backup.backup_all(out)
    assert sorted(p.name.split("-")[0] for p in made) == ["app", "documents", "listings"]  # no vault yet
    assert _rows(out / "listings-latest.db") == 30 and _rows(out / "app-latest.db") == 7
    # One self-contained file per snapshot: no WAL sidecars to copy along.
    assert not list(out.glob("*-wal"))


def test_restore_round_trip_and_refusal_to_overwrite(site, monkeypatch):
    out = site / "backups"
    backup.backup_all(out)
    with pytest.raises(backup.BackupError, match="--force"):
        backup.restore(out)
    # A fresh machine: every target elsewhere and empty.
    fresh = site / "fresh"
    monkeypatch.setenv("ARPENT_CACHE_DB", str(fresh / "listings.db"))
    monkeypatch.setenv("ARPENT_APP_DB_URL", f"sqlite:///{fresh / 'app.db'}")
    monkeypatch.setenv("ARPENT_DOCUMENTS_DIR", str(fresh / "documents"))
    backup.restore(out)
    assert _rows(fresh / "listings.db") == 30 and _rows(fresh / "app.db") == 7
    assert (fresh / "documents" / "u1" / "b.pdf").read_bytes() == b"%PDF-1.4 b"


def test_rotation_keeps_the_newest_and_never_the_runs_own_output(tmp_path):
    src = _db(tmp_path / "listings.db", 3)
    out = tmp_path / "b"
    made = []
    for n in range(4):
        made.append(backup.snapshot_sqlite(src, out, "listings", keep=2))
        os.utime(made[-1], (time.time() + n, time.time() + n))  # distinct mtimes
    left = sorted(out.glob("listings-20*.db"))
    assert len(left) == 2 and made[-1] in left
    # Named snapshots are not rotation candidates.
    (out / "listings-before-migration.db").write_bytes(b"x")
    backup.snapshot_sqlite(src, out, "listings", keep=1)
    assert (out / "listings-before-migration.db").exists()


def test_an_unreadable_source_writes_nothing(tmp_path):
    bad = tmp_path / "listings.db"
    bad.write_bytes(b"not a database at all, just bytes")
    out = tmp_path / "b"
    out.mkdir()
    with pytest.raises(backup.BackupError, match="nothing written"):
        backup.snapshot_sqlite(bad, out, "listings")
    assert list(out.iterdir()) == []


def test_missing_sources_are_skipped_but_failures_are_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("ARPENT_CACHE_DB", str(tmp_path / "absent.db"))
    assert backup.backup_all(tmp_path / "b") == []  # a bare install: nothing yet
    monkeypatch.setenv("ARPENT_APP_DB_URL", "postgresql+psycopg://arpent@db/arpent")
    monkeypatch.setattr(backup.shutil, "which", lambda _name: None)
    with pytest.raises(backup.BackupError, match="pg_dump"):
        backup.backup_all(tmp_path / "b")


@contextmanager
def _disk_full_past(size: int) -> Iterator[None]:
    """Within the block, writing a file past `size` bytes fails with EFBIG, as on a
    full disk (RLIMIT_FSIZE; SIGXFSZ ignored, or it would kill the test run)."""
    resource = pytest.importorskip("resource")
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
        signal.signal(signal.SIGXFSZ, handler)


def test_a_publish_cut_short_leaves_the_previous_latest_whole_and_the_backup_due(tmp_path):
    out = tmp_path / "b"
    backup.snapshot_sqlite(_db(tmp_path / "app.db", 3), out, "app")
    latest = out / "app-latest.db"
    yesterday = latest.read_bytes()
    os.utime(latest, (time.time() - 30 * 3600,) * 2)
    snapshot = out / "app-20990101-000000.db"
    snapshot.write_bytes(os.urandom(1 << 20))
    files = sorted(out.iterdir())
    with _disk_full_past(len(yesterday) + (1 << 18)), pytest.raises(OSError):
        backup._publish(snapshot, latest, "app-20*.db", keep=14)
    # What a restore would read is still yesterday's whole snapshot, nothing is
    # left beside it, and the backup that did not happen is still due.
    assert latest.read_bytes() == yesterday
    assert sorted(out.iterdir()) == files
    assert backup.due(out, 24)


# Python ignores SIGXFSZ; left to its default, the signal kills the process at the
# write past the limit, before any cleanup can run, as a kill -9 or the OOM killer.
KILLED_MIDWAY = """
import resource, signal, sys
from pathlib import Path
from arpent import backup
size, snapshot, latest = int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_FSIZE, (size, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
backup._publish(snapshot, latest, "app-20*.db", keep=14)
"""


def test_a_publish_killed_midway_leaves_the_latest_whole_and_no_snapshot_behind(tmp_path):
    pytest.importorskip("resource")
    out = tmp_path / "b"
    backup.snapshot_sqlite(_db(tmp_path / "app.db", 3), out, "app")
    latest = out / "app-latest.db"
    yesterday = latest.read_bytes()
    snapshot = out / "app-20990101-000000.db"
    snapshot.write_bytes(os.urandom(1 << 20))
    snapshots = sorted(out.glob("app-20*.db"))
    killed = subprocess.run([sys.executable, "-c", KILLED_MIDWAY, str(len(yesterday) + (1 << 18)),
                             str(snapshot), str(latest)], cwd=tmp_path, check=False)
    assert killed.returncode == -signal.SIGXFSZ
    assert latest.read_bytes() == yesterday
    assert sorted(out.glob("app-20*.db")) == snapshots  # what it left is no snapshot to rotate
    # The next run publishes over what the killed one left, and leaves nothing beside.
    backup._publish(snapshot, latest, "app-20*.db", keep=14)
    assert latest.read_bytes() == snapshot.read_bytes()
    assert sorted(out.iterdir()) == sorted([latest, *snapshots])


def test_publishing_replaces_the_latest_without_writing_into_it(tmp_path):
    latest = tmp_path / "app-latest.db"
    latest.write_bytes(b"yesterday")
    snapshot = tmp_path / "app-20990101-000000.db"
    snapshot.write_bytes(b"today's snapshot")
    with open(latest, "rb") as reader:  # a restore or a copy offsite, reading meanwhile
        backup._publish(snapshot, latest, "app-20*.db", keep=14)
        assert reader.read() == b"yesterday"
    assert latest.read_bytes() == b"today's snapshot"
    assert sorted(p.name for p in tmp_path.iterdir()) == [snapshot.name, latest.name]


def test_a_snapshot_gone_before_publishing_raises_its_own_error(tmp_path):
    snapshot = tmp_path / "app-20990101-000000.db"
    with pytest.raises(FileNotFoundError) as e:
        backup._publish(snapshot, tmp_path / "app-latest.db", "app-20*.db", keep=14)
    assert e.value.filename == str(snapshot)
    assert list(tmp_path.iterdir()) == []


def test_due(tmp_path):
    assert backup.due(tmp_path, 24)
    latest = tmp_path / "app-latest.db"
    latest.write_bytes(b"")
    assert not backup.due(tmp_path, 24)
    assert backup.due(tmp_path, 24, now=time.time() + 25 * 3600)


def test_cli(site, capsys):
    out = site / "backups"
    assert backup.main([str(out)]) == 0
    assert "vérifié" in capsys.readouterr().out
    assert backup.main(["restore", str(out)]) == 1  # live data present
    assert "--force" in capsys.readouterr().err
    assert backup.main(["restore", str(out), "--force"]) == 0


def test_the_worker_takes_the_daily_backup_when_configured(site, monkeypatch):
    monkeypatch.delenv("ARPENT_BACKUP_DIR", raising=False)
    assert worker.maybe_backup() is False
    monkeypatch.setenv("ARPENT_BACKUP_DIR", str(site / "daily"))
    assert worker.maybe_backup() is True
    assert worker.maybe_backup() is False  # not due again for a day
    assert worker.maybe_backup(now=time.time() + 25 * 3600) is True


def test_a_failing_backup_never_stops_the_worker(site, monkeypatch, caplog):
    monkeypatch.setenv("ARPENT_BACKUP_DIR", str(site / "daily"))
    monkeypatch.setattr(backup, "backup_all", lambda _d: (_ for _ in ()).throw(backup.BackupError("disk full")))
    assert worker.maybe_backup() is False
    assert "backup FAILED: disk full" in caplog.text


def test_the_brightdata_vault_is_backed_up_encrypted_and_restored(site, monkeypatch):
    from arpent import brd_secrets

    monkeypatch.setenv("ARPENT_SECRET_KEY", "k" * 40)
    token = "t" * 20 + "1234"  # low entropy: not a key to gitleaks
    brd_secrets.update({"BRD_TOKEN": token})
    out = site / "backups"
    made = backup.backup_all(out)
    assert "brightdata" in {p.name.split("-")[0] for p in made}
    saved = out / "brightdata-latest.secret"
    assert token.encode() not in saved.read_bytes()  # copied encrypted, as is
    assert saved.stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("ARPENT_SECRETS_FILE", str(site / "fresh" / "brightdata.secret"))
    monkeypatch.setenv("ARPENT_CACHE_DB", str(site / "fresh" / "listings.db"))
    monkeypatch.setenv("ARPENT_APP_DB_URL", f"sqlite:///{site / 'fresh' / 'app.db'}")
    monkeypatch.setenv("ARPENT_DOCUMENTS_DIR", str(site / "fresh" / "documents"))
    backup.restore(out)
    assert brd_secrets.get("BRD_TOKEN") == token
