"""Another program holds the write lock of listings.db: whoever waits for it gives
this process's side of the file back meanwhile (arpent/dblock.py), so the map is
read all the while."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb
import pytest

from arpent import dblock, duck, insee, liveness, proximity, store
from arpent.schemas import Listing

from .conftest import require_h3

# Generous: what is waited for takes milliseconds, what must not happen lasts as
# long as the other program holds its lock.
_SOON_S = 20.0

# Holds the write lock until its input ends.
_HOLDER = """
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], isolation_level=None)
conn.execute("BEGIN IMMEDIATE")
print("held", flush=True)
sys.stdin.readline()
conn.execute("COMMIT")
"""


@contextmanager
def _another_program_writing(db: Path) -> Iterator[Callable[[], None]]:
    """Yields what ends its transaction."""
    holder = subprocess.Popen([sys.executable, "-c", _HOLDER, str(db)], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def release() -> None:
        holder.communicate(timeout=_SOON_S)

    try:
        assert holder.stdout is not None and holder.stdout.readline() == "held\n"
        yield release
    finally:
        if holder.returncode is None:
            release()


class _Thread(threading.Thread):
    """Runs `work`; `result` raises what it raised."""

    def __init__(self, work: Callable[[], object]) -> None:
        super().__init__(daemon=True)
        self._work = work
        self._done: list[object] = []
        self._failed: list[BaseException] = []
        self.start()

    def run(self) -> None:
        try:
            self._done.append(self._work())
        except BaseException as e:  # noqa: BLE001 — raised again in the test
            self._failed.append(e)

    def result(self) -> object:
        self.join(_SOON_S)
        assert not self.is_alive()
        if self._failed:
            raise self._failed[0]
        return self._done[0]


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A listings.db with one sale, which the map reads through DuckDB."""
    require_h3()
    dvf, path = tmp_path / "dvf.duckdb", tmp_path / "listings.db"
    duckdb.connect(str(dvf)).close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", path)
    with store._connect(path, write=True) as conn:
        conn.execute("INSERT INTO listings (id, site, kind, url, lat, lng, first_seen_at, last_seen_at)"
                     " VALUES ('a', 'leboncoin', 'for_sale', 'a', 48.7, 6.2, 1, 1)")
    duck.close()
    yield path
    duck.close()


@pytest.fixture()
def waiting(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set once a writer has found the lock taken and waits for it outside SQLite."""
    event, real = threading.Event(), store._sleep

    def sleep(seconds: float) -> None:
        event.set()
        real(seconds)

    monkeypatch.setattr(store, "_sleep", sleep)
    return event


def _map_reads() -> list:
    return duck.query("SELECT id FROM lbc.listings ORDER BY id")


class _Reference:
    def distances(self, lat: float, lng: float) -> dict:
        return dict.fromkeys(proximity.COLUMNS[:-1], 10)


_SALE = Listing(site="leboncoin", id="b", url="b", title="Maison")

# Every write of listings.db.
_WRITES: dict[str, Callable[[Path], object]] = {
    "upsert_listings": lambda db: store.upsert_listings([(_SALE, {"kind": "for_sale"})], path=db),
    "read_sales": lambda db: store.read_sales(path=db),
    "index_words": lambda db: store.index_words(path=db),
    "cache_set": lambda db: store.cache_set("k", "1", 2e9, path=db),
    "cache_purge_expired": lambda db: store.cache_purge_expired(path=db),
    "spend_add": lambda db: store.spend_add(unlocker_requests=1, path=db),
    "spend_clear": lambda db: store.spend_clear(path=db),
    "sweep_record": lambda db: store.sweep_record(
        site="leboncoin", kind="for_sale", area_kind="city", area_value="nancy", scope="{}", path=db),
    "lease_acquire": lambda db: store.lease_acquire("k", "me", 60, path=db),
    "lease_release": lambda db: store.lease_release("k", "me", path=db),
    "mark_missing": lambda db: store.mark_missing(set(), kind="for_sale", max_fraction=1.0, path=db),
    "liveness.record": lambda db: liveness.record({"a": liveness.PRESENT}, {"a": 1}, votes_allowed=True, path=db),
    "liveness.retire_without_photos": lambda db: liveness.retire_without_photos(path=db),
    "proximity.backfill": lambda db: proximity.backfill(db, ref=_Reference()),
    "insee.backfill": lambda db: insee.backfill(db),
    # A reading that must first create or migrate the file writes it too.
    "first opening": lambda db: (store._initialized.discard(str(db)), store.schema_version(path=db)),
}


@pytest.mark.parametrize("write", _WRITES)
def test_the_map_is_read_while_a_write_waits_for_another_program(
        write: str, db: Path, waiting: threading.Event, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(insee, "resolver", lambda: lambda *ad: "54395")
    with store._connect(db, write=True) as conn:
        conn.execute("UPDATE listings SET city = 'Nancy'")
    with _another_program_writing(db) as release:
        writing = _Thread(lambda: _WRITES[write](db))
        assert waiting.wait(_SOON_S)
        assert _Thread(_map_reads).result() == [{"id": "a"}]
        assert writing.is_alive()  # still waiting: nothing was written over the other
        release()
        writing.result()


def test_the_town_labels_are_read_while_a_write_waits_for_another_program(
        db: Path, waiting: threading.Event, monkeypatch: pytest.MonkeyPatch) -> None:
    """The other DuckDB reader of the file (duck.town_labels) is let in too."""
    with store._connect(db, write=True) as conn:
        conn.execute("UPDATE listings SET city = 'Nancy 54000'")
    monkeypatch.setattr(duck, "_labels", (None, {}))
    with _another_program_writing(db) as release:
        writing = _Thread(lambda: store.cache_set("k", "1", 2e9, path=db))
        assert waiting.wait(_SOON_S)
        assert list(_Thread(duck.town_labels).result()) == ["Nancy 54000"]
        assert writing.is_alive()
        release()
        writing.result()


def test_every_write_that_waited_is_in_the_file(db: Path, waiting: threading.Event) -> None:
    def write(n: int) -> None:
        store.cache_set(f"k{n}", str(n), 2e9, path=db)
        store.spend_add(unlocker_requests=1, path=db)

    with _another_program_writing(db) as release:
        writers = [_Thread(lambda n=n: write(n)) for n in range(6)]
        assert waiting.wait(_SOON_S)
        for _ in range(5):
            assert _Thread(_map_reads).result() == [{"id": "a"}]
        release()
        for writer in writers:
            writer.result()
    assert [store.cache_get(f"k{n}", path=db)[0] for n in range(6)] == [str(n) for n in range(6)]
    assert store.spend_today(path=db)["unlocker_requests"] == 6


class _Time:
    """A clock that only the waits move."""

    def __init__(self) -> None:
        self.now, self.waits = 100.0, []

    def sleep(self, seconds: float) -> None:
        assert not dblock._held[dblock.PYTHON], "the side is kept while waiting"
        self.waits.append(seconds)
        self.now += seconds


@pytest.fixture()
def fake_time(monkeypatch: pytest.MonkeyPatch) -> _Time:
    fake = _Time()
    monkeypatch.setattr(store, "_clock", lambda: fake.now)
    monkeypatch.setattr(store, "_sleep", fake.sleep)
    return fake


def test_a_lock_never_given_back_fails_after_thirty_seconds(db: Path, fake_time: _Time) -> None:
    with _another_program_writing(db):
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            store.cache_set("k", "1", 2e9, path=db)
    assert fake_time.waits[:8] == [0.001, 0.002, 0.004, 0.008, 0.016, 0.032, 0.064, 0.1]
    assert set(fake_time.waits[7:]) == {0.1}
    assert 30.0 <= sum(fake_time.waits) < 30.1
    assert not dblock._held[dblock.PYTHON]
    assert store.cache_get("k", path=db) is None


def test_another_failure_to_open_is_not_waited_out(tmp_path: Path, fake_time: _Time) -> None:
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        store.schema_version(path=tmp_path)  # a directory
    assert fake_time.waits == []
    assert not dblock._held[dblock.PYTHON]


def test_a_reading_waits_for_no_writer(db: Path, fake_time: _Time) -> None:
    with _another_program_writing(db):
        assert store.cache_get("k", path=db) is None
    assert fake_time.waits == []


@pytest.mark.parametrize("write", [False, True])
def test_an_open_file_waits_thirty_seconds_for_what_it_still_needs(db: Path, write: bool) -> None:
    with store._connect(db, write=write) as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30_000
        assert conn.in_transaction is write


def test_no_time_to_wait_is_a_single_try(db: Path, fake_time: _Time,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "_BUSY_WAIT_S", 0.0)
    with _another_program_writing(db):
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            store.cache_set("k", "1", 2e9, path=db)
    assert fake_time.waits == []


def test_the_functions_of_a_connection_can_be_indexed(db: Path) -> None:
    """SQLite takes a function in an index only when it is told it is deterministic."""
    with store._connect(db) as conn:
        conn.execute("CREATE INDEX by_fold ON listings (fold(title))")
        conn.execute("CREATE INDEX by_town ON listings (town_key(city))")
        conn.execute("CREATE INDEX by_car_fold ON listings (car_fold(brand))")
        conn.execute("DROP INDEX by_fold")
        conn.execute("DROP INDEX by_town")
        conn.execute("DROP INDEX by_car_fold")
