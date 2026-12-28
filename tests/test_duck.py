"""`arpent.duck`: reads run side by side, the connection changes one at a time.

Nothing here sleeps to line threads up. A read is held where the test wants it
by a SQL function that waits for the test (`_Gate`), and a thread that has to
wait for another is seen waiting through the module's own condition
(`_Watched`). The timeouts only turn a deadlock into a failure.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future
from typing import Any

import duckdb
import pytest

from arpent import bootstrap, duck

from .sections_world import bordeaux  # noqa: F401

WAIT_S = 10.0
COUNT = "SELECT count(*) AS n FROM dvf"


class _Watched(threading.Condition):
    """`duck._lock`, saying each time a thread starts waiting on it, and able
    to keep a woken thread from going on before the test says so."""

    def __init__(self) -> None:
        super().__init__()
        self.parked = threading.Semaphore(0)
        self._kept: dict[int | None, threading.Event] = {}

    def wait(self, timeout: float | None = None) -> bool:
        self.parked.release()
        woken = super().wait(timeout)
        go = self._kept.get(threading.get_ident())
        # Woken but kept back: the lock goes to the other threads, in turns.
        while go is not None and not go.is_set():
            super().wait(0.01)
        return woken

    def one_more_waits(self) -> bool:
        return self.parked.acquire(timeout=WAIT_S)

    def keep_back(self, thread: threading.Thread) -> threading.Event:
        """The next time `thread` is woken, it goes on only once this is set."""
        go = self._kept[thread.ident] = threading.Event()
        return go


class _Gate:
    """`SELECT hold()` enters, then stays in flight until `open()`."""

    def __init__(self, name: str = "hold") -> None:
        self.entered = threading.Semaphore(0)
        self._open = threading.Event()
        duck.connect().create_function(name, self._hold, [], "BOOLEAN", side_effects=True)

    def _hold(self) -> bool:
        self.entered.release()
        return self._open.wait(WAIT_S)

    def one_more_is_in_flight(self) -> bool:
        return self.entered.acquire(timeout=WAIT_S)

    def open(self) -> None:
        self._open.set()


class _Started(Future):
    thread: threading.Thread


def _start(fn: Any, *args: Any) -> _Started:
    """`fn(*args)` in a thread of its own; `.result(WAIT_S)` gives what it
    returned, or raises what it raised."""
    done = _Started()

    def run() -> None:
        try:
            done.set_result(fn(*args))
        except BaseException as e:  # noqa: BLE001 — handed to the test, never swallowed
            done.set_exception(e)

    done.thread = threading.Thread(target=run, daemon=True)
    done.thread.start()
    return done


def _settle() -> None:
    """Forget the reads a test that failed halfway left counted: the next
    `duck.close()` would wait for them for ever."""
    duck._running.clear()
    duck._closing = 0


def _in_flight() -> int:
    return sum(duck._running.values())


@pytest.fixture(autouse=True)
def _counts():
    yield
    _settle()


@pytest.fixture
def world(bordeaux, monkeypatch):  # noqa: F811
    """The small Bordeaux, with the module's condition watched."""
    watched = _Watched()
    monkeypatch.setattr(duck, "_lock", watched)
    yield bordeaux, watched
    _settle()  # before the `duck.close()` of `bordeaux`


def _one_sale_less(path) -> None:
    """Swap a rebuilt file in, as `arpent-init` does."""
    work = path.with_name(path.name + ".next")
    bootstrap._copy(path, work)
    con = duckdb.connect(str(work))
    con.execute("DELETE FROM dvf WHERE rowid IN (SELECT rowid FROM dvf LIMIT 1)")
    con.close()
    bootstrap._swap(work, path)


# ------------------------------------------------------------------ contract

def test_a_read_returns_one_dict_per_row_keyed_by_column(world):
    got = duck.query(
        "SELECT code_commune AS insee, count(*) AS n FROM dvf WHERE code_commune = ? GROUP BY 1",
        ("33281",))
    assert got == [{"insee": "33281", "n": 3}]


def test_a_read_from_another_thread_sees_the_grid_functions_and_the_ads(world):
    # The extensions and the attached listings belong to the database instance:
    # a cursor taken in any thread has them, whoever opened the connection.
    duck.query("SELECT 1")
    read = _start(duck.query, "SELECT count(*) AS ads, "
                              "count(DISTINCT h3_latlng_to_cell(lat, lng, 8)) AS cells "
                              "FROM lbc.listings")
    assert read.result(WAIT_S) == [{"ads": 5, "cells": 1}]


# ------------------------------------------------------------ side by side

def test_two_reads_run_at_the_same_time(world):
    # Each read waits, inside DuckDB, for the other one to be there too: read
    # one after the other, neither would ever find it.
    together = threading.Barrier(2, timeout=WAIT_S)

    def meet() -> bool:
        together.wait()
        return True

    duck.connect().create_function("meet", meet, [], "BOOLEAN", side_effects=True)
    reads = [_start(duck.query, "SELECT meet() AS met") for _ in range(2)]
    assert [r.result(WAIT_S * 2) for r in reads] == [[{"met": True}]] * 2


def test_each_read_in_flight_is_counted_until_it_ends(world):
    gate = _Gate()
    reads = [_start(duck.query, "SELECT hold() AS held") for _ in range(2)]
    assert gate.one_more_is_in_flight() and gate.one_more_is_in_flight()
    assert _in_flight() == 2
    gate.open()
    assert [r.result(WAIT_S) for r in reads] == [[{"held": True}]] * 2
    assert duck._running == {}


class _Spy:
    """A connection that keeps the cursors it hands out."""

    def __init__(self, con: Any) -> None:
        self.con = con
        self.cursors: list[Any] = []

    def cursor(self) -> Any:
        self.cursors.append(self.con.cursor())
        return self.cursors[-1]

    def close(self) -> None:
        self.con.close()


def _is_closed(con: Any) -> bool:
    try:
        con.execute("SELECT 1")
    except duckdb.ConnectionException:
        return True
    return False


@pytest.fixture
def spy(monkeypatch):
    spied = _Spy(duckdb.connect())
    monkeypatch.setattr(duck, "_con", spied)
    yield spied
    _settle()
    duck.close()


def test_each_read_takes_its_own_cursor_and_closes_it(spy):
    assert duck.query("SELECT 1 AS one") == [{"one": 1}]
    assert duck.query("SELECT 2 AS two") == [{"two": 2}]
    first, second = spy.cursors
    assert first is not second
    assert _is_closed(first) and _is_closed(second)
    assert not _is_closed(spy.con)


def test_a_read_that_fails_gives_its_cursor_back(spy):
    with pytest.raises(duckdb.CatalogException):
        duck.query("SELECT * FROM no_such_table")
    assert _is_closed(spy.cursors[0])
    assert duck._running == {}
    assert duck.query("SELECT 1 AS one") == [{"one": 1}]


def test_a_cursor_that_fails_to_close_is_still_counted_out(monkeypatch):
    class Cursor:
        description = [("n",)]

        def execute(self, sql: str, params: list) -> None:
            pass

        def fetchall(self) -> list[tuple]:
            return [(1,)]

        def close(self) -> None:
            raise RuntimeError("cursor refused to close")

    class Connection:
        def cursor(self) -> Cursor:
            return Cursor()

    monkeypatch.setattr(duck, "_con", Connection())
    with pytest.raises(RuntimeError, match="cursor refused to close"):
        duck.query("SELECT 1")
    assert duck._running == {}


# ------------------------------------------------------------------- swap

def test_a_swap_under_a_read_in_flight_waits_for_it_then_reads_the_new_file(world):
    path, watched = world[0] / "dvf.duckdb", world[1]
    before = duck.query(COUNT)[0]["n"]
    old = duck.connect()
    gate = _Gate()
    slow = _start(duck.query, f"SELECT hold() AS held, ({COUNT}) AS n")
    assert gate.one_more_is_in_flight()

    _one_sale_less(path)
    after = _start(duck.query, COUNT)
    # The next read saw the new file, and waits: the old connection is left
    # alone for as long as a read runs on it.
    assert watched.one_more_waits()
    assert duck._con is old and not _is_closed(old.cursor())
    assert not after.done()

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True, "n": before}]
    assert after.result(WAIT_S) == [{"n": before - 1}]
    assert duck._con is not old and _is_closed(old)


def test_reads_arriving_during_a_swap_share_one_new_connection(world, monkeypatch):
    path, watched = world[0] / "dvf.duckdb", world[1]
    before = duck.query(COUNT)[0]["n"]
    gate = _Gate()
    slow = _start(duck.query, "SELECT hold() AS held")
    assert gate.one_more_is_in_flight()
    _one_sale_less(path)

    opened: list[str] = []
    connect = duckdb.connect

    def counted(*args: Any, **kwargs: Any) -> Any:
        opened.append(str(args[0]))
        return connect(*args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", counted)
    late = []
    for _ in range(3):
        late.append(_start(duck.query, COUNT))
        assert watched.one_more_waits()
    assert opened == []

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True}]
    assert [r.result(WAIT_S) for r in late] == [[{"n": before - 1}]] * 3
    assert opened == [str(path)]


# ------------------------------------------------------------------ close

def test_close_waits_for_the_reads_in_flight_and_holds_back_new_ones(world):
    watched = world[1]
    before = duck.query(COUNT)[0]["n"]
    old = duck.connect()
    gate = _Gate()
    slow = _start(duck.query, f"SELECT hold() AS held, ({COUNT}) AS n")
    assert gate.one_more_is_in_flight()

    closing = _start(duck.close)
    assert watched.one_more_waits()
    assert duck._closing == 1
    late = _start(duck.query, COUNT)
    assert watched.one_more_waits()
    assert _in_flight() == 1  # the late read has not started
    assert duck._con is old and not closing.done() and not late.done()

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True, "n": before}]
    assert closing.result(WAIT_S) is None
    assert _is_closed(old)
    # The late read opened the file again.
    assert late.result(WAIT_S) == [{"n": before}]
    assert duck._con is not old
    assert (duck._running, duck._closing) == ({}, 0)


def test_a_read_that_waits_again_behind_a_close_is_woken_when_it_ends(world):
    # The read that ends wakes the close and the late read together. When the
    # late read gets the lock first, it finds the close still pending and
    # waits again: from then on only the close can wake it.
    watched = world[1]
    before = duck.query(COUNT)[0]["n"]
    gate = _Gate()
    slow = _start(duck.query, "SELECT hold() AS held")
    assert gate.one_more_is_in_flight()
    closing = _start(duck.close)
    assert watched.one_more_waits()
    go_on = watched.keep_back(closing.thread)
    late = _start(duck.query, COUNT)
    assert watched.one_more_waits()

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True}]
    assert watched.one_more_waits()  # the late read, a second time
    go_on.set()
    assert closing.result(WAIT_S) is None
    assert late.result(WAIT_S) == [{"n": before}]


def test_close_waits_for_the_last_read_in_flight(world):
    watched = world[1]
    old = duck.connect()
    first, last = _Gate("hold"), _Gate("hold_longer")
    reads = [_start(duck.query, "SELECT hold() AS held"),
             _start(duck.query, "SELECT hold_longer() AS held")]
    assert first.one_more_is_in_flight() and last.one_more_is_in_flight()
    closing = _start(duck.close)
    assert watched.one_more_waits()

    first.open()
    assert reads[0].result(WAIT_S) == [{"held": True}]
    # Woken by the read that ended, it found the other one and waits again.
    assert watched.one_more_waits()
    assert not closing.done() and not _is_closed(old.cursor())

    last.open()
    assert reads[1].result(WAIT_S) == [{"held": True}]
    assert closing.result(WAIT_S) is None
    assert _is_closed(old)


def test_two_closes_at_once_both_end_and_reads_go_on(world):
    watched = world[1]
    before = duck.query(COUNT)[0]["n"]
    gate = _Gate()
    slow = _start(duck.query, "SELECT hold() AS held")
    assert gate.one_more_is_in_flight()
    closing = [_start(duck.close), _start(duck.close)]
    assert watched.one_more_waits() and watched.one_more_waits()
    assert duck._closing == 2

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True}]
    assert [c.result(WAIT_S) for c in closing] == [None, None]
    assert duck._closing == 0
    assert duck.query(COUNT) == [{"n": before}]


def test_close_without_a_connection_does_nothing(monkeypatch):
    monkeypatch.setattr(duck, "_con", None)
    duck.close()
    assert (duck._con, duck._opened, duck._closing) == (None, None, 0)


def test_a_close_that_raises_forgets_the_connection(monkeypatch):
    # DuckDB refuses to close under a busy cursor; the connection is then
    # closed all the same, and kept it would fail every later read.
    class Refusing:
        def close(self) -> None:
            raise RuntimeError("busy")

    monkeypatch.setattr(duck, "_con", Refusing())
    with pytest.raises(RuntimeError, match="busy"):
        duck.close()
    assert (duck._con, duck._opened, duck._closing) == (None, None, 0)


# ------------------------------------------- the other readers of the file

def test_a_swap_under_a_reference_read_left_open_then_reads_the_new_file(world):
    # `arpent-init` swaps the file while a reference read (opendata) holds it
    # open. DuckDB keeps one instance per path: opened again before that read
    # is over, the file is the old one still, with `lbc` already attached.
    from arpent import opendata

    path, watched = world[0] / "dvf.duckdb", world[1]
    assert duck.query(COUNT) == [{"n": 36}]
    reference = opendata._open_duckdb()
    try:
        assert reference.execute(COUNT).fetchall() == [(36,)]
        _one_sale_less(path)
        swapped = _start(duck.query, COUNT)
        # The read that saw the new file waits for the reference read...
        assert watched.one_more_waits(), swapped.exception(0)
        assert reference.execute(COUNT).fetchall() == [(36,)]
    finally:
        reference.close()
    assert swapped.result(WAIT_S) == [{"n": 35}]  # ...then reads the new file
