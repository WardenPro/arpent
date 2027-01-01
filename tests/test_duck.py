"""`arpent.duck`: reads run side by side, the connection changes one at a time.

Nothing here sleeps to line threads up. A read is held where the test wants it
by a SQL function that waits for the test (`_Gate`), and a thread that has to
wait for another is seen waiting through the module's own condition
(`_Watched`). The timeouts only turn a deadlock into a failure.
"""
from __future__ import annotations

import ast
import gc
import sqlite3
import sys
import threading
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
from typing import Any

import duckdb
import pytest

import arpent
from arpent import bootstrap, duck, insee, opendata, proximity

from .conftest import BoundedCondition
from .sections_world import bordeaux  # noqa: F401

WAIT_S = 10.0
COUNT = "SELECT count(*) AS n FROM dvf"


class _Watched(BoundedCondition):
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


def _rebuilt(path, statement: str) -> None:
    """Swap a rebuilt file in, as `arpent-init` does."""
    work = path.with_name(path.name + ".next")
    bootstrap._copy(path, work)
    con = duckdb.connect(str(work))
    con.execute(statement)
    con.close()
    bootstrap._swap(work, path)


def _one_sale_less(path) -> None:
    _rebuilt(path, "DELETE FROM dvf WHERE rowid IN (SELECT rowid FROM dvf LIMIT 1)")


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

        def close(self) -> None:
            pass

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


# ------------------------------------------------- a database DuckDB gave up on

ADS = "SELECT id FROM lbc.listings ORDER BY id"
LOWERED = "SELECT lower(description) AS d FROM lbc.listings"


def _not_utf8() -> None:
    """One ad of listings.db whose text is not UTF-8. The store cannot write
    one (Python's sqlite3 encodes strictly): a damaged file can hold it."""
    with closing(sqlite3.connect(duck.LISTINGS_DB)) as con, con:
        con.execute("UPDATE listings SET description = CAST(X'76756520ff6d6572' AS TEXT) "
                    "WHERE rowid = (SELECT min(rowid) FROM listings)")


def test_a_text_that_is_not_utf8_fails_its_read_and_not_the_next_ones(world):
    sales = duck.query(COUNT)
    _not_utf8()
    with pytest.raises(duckdb.InternalException):
        duck.query(LOWERED)
    assert duck.query(COUNT) == sales
    assert duck.query("SELECT count(*) AS n FROM lbc.listings")[0]["n"] > 0


def test_a_database_invalidated_by_another_cursor_is_opened_again(world):
    _not_utf8()
    duck.query(COUNT)
    with closing(duck.reader(duck.DVF_DB_PATH)) as cur, pytest.raises(duckdb.InternalException):
        cur.execute(LOWERED)
    with pytest.raises(duckdb.FatalException):
        duck.query(COUNT)
    assert duck.query(COUNT)[0]["n"] > 0


def test_a_late_failure_leaves_the_new_connection_in_place(world):
    with closing(duck._Read(duck.DVF_DB_PATH, grid=True)) as old:
        pass
    duck.close()
    new = duck.connect()
    sales = duck.query(COUNT)[0]["n"]
    old.condemn()
    assert duck.connect() is new
    # Nor is the new one lost track of: a file swapped in is still seen.
    _one_sale_less(Path(duck.DVF_DB_PATH))
    assert duck.query(COUNT) == [{"n": sales - 1}]


def test_an_ordinary_error_keeps_the_connection(world):
    con = duck.connect()
    with pytest.raises(duckdb.CatalogException):
        duck.query("SELECT * FROM nowhere")
    assert duck.connect() is con


# ------------------------------------------- the other readers of the file

ADS = ("SELECT count(*) AS ads, count(DISTINCT h3_latlng_to_cell(lat, lng, 8)) AS cells "
       "FROM lbc.listings")


def _reference(sql: str = COUNT) -> list[tuple]:
    """One reference read, the way the callers of `opendata` do it."""
    with closing(opendata._open_duckdb()) as con:
        return con.execute(sql).fetchall()


def _opens(monkeypatch) -> list[str]:
    """The files DuckDB is asked to open from now on."""
    opened: list[str] = []
    connect = duckdb.connect

    def counted(*args: Any, **kwargs: Any) -> Any:
        opened.append(str(args[0]))
        return connect(*args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", counted)
    return opened


def _opens_a_duckdb_file(source: str) -> bool:
    """Does `source` call `duckdb.connect` on a database that may be a file?
    Without one, or on a literal ":memory:", it opens nothing on disk; anything
    else, a variable included, counts."""
    nodes = list(ast.walk(ast.parse(source)))
    modules = {a.asname or a.name for n in nodes if isinstance(n, ast.Import)
               for a in n.names if a.name == "duckdb"}
    functions = {a.asname or a.name for n in nodes
                 if isinstance(n, ast.ImportFrom) and n.module == "duckdb"
                 for a in n.names if a.name == "connect"}
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Attribute(value=ast.Name(id=name), attr="connect") if name in modules:
                pass
            case ast.Name(id=name) if name in functions:
                pass
            case _:
                continue
        database = node.args[:1] or [k.value for k in node.keywords if k.arg in ("database", None)]
        match database:
            case [] | [ast.Constant(value=":memory:")]:
                continue
        return True
    return False


@pytest.mark.parametrize(("source", "opens"), [
    ("import duckdb\nduckdb.connect()", False),
    ("import duckdb\nduckdb.connect(':memory:')", False),
    ("import duckdb\nduckdb.connect(database=':memory:', config={})", False),
    ("import sqlite3\nsqlite3.connect('listings.db')", False),
    ("import duckdb\nduckdb.connect(str(path))", True),
    ("import duckdb\nduckdb.connect(database=path, read_only=True)", True),
    ("import duckdb\nduckdb.connect(**options)", True),
    ("def f():\n    import duckdb as db\n    db.connect('dvf.duckdb')", True),
    ("from duckdb import connect as open_db\nopen_db(path)", True),
])
def test_what_counts_as_opening_a_duckdb_file(source, opens):
    assert _opens_a_duckdb_file(source) is opens


def test_only_the_owner_and_the_builder_open_a_duckdb_file():
    # A second connection kept on the DVF file would keep the replaced file
    # alive across a swap, and DuckDB would hand it to the next open. A database
    # in memory (wordindex.py) holds no file.
    package = Path(arpent.__file__).parent
    opening = {str(p.relative_to(package)) for p in package.rglob("*.py")
               if _opens_a_duckdb_file(p.read_text(encoding="utf-8"))}
    assert opening == {"duck.py", "bootstrap.py"}


def test_the_connection_itself_comes_with_the_grid_functions_and_the_ads(world):
    assert duck.connect().cursor().execute(ADS).fetchall() == [(5, 1)]


def test_the_file_is_opened_read_only(world):
    with pytest.raises(duckdb.Error, match="read-only"):
        duck.query("CREATE TABLE scratch AS SELECT 1 AS x")
    with pytest.raises(duckdb.Error, match="read-only"), closing(opendata._open_duckdb()) as con:
        con.execute("CREATE TABLE scratch AS SELECT 1 AS x")


def test_the_commune_index_is_built_from_the_file_swapped_in(world):
    path = world[0] / "dvf.duckdb"
    assert duck.query(COUNT) == [{"n": 36}]  # the map has the file open
    assert "33281" in insee.build_index(str(path)).boxes
    _rebuilt(path, "DELETE FROM dvf WHERE code_commune = '33281'")
    assert "33281" not in insee.build_index(str(path)).boxes


def test_the_stations_are_loaded_from_the_file_swapped_in(world):
    path = world[0] / "dvf.duckdb"
    assert duck.query(COUNT) == [{"n": 36}]  # the map has the file open
    assert proximity.load(str(path)) is None
    _rebuilt(path, "CREATE TABLE ref_stations AS "
                   "SELECT 44.84 AS lat, -0.57 AS lng, 'Bordeaux Saint-Jean' AS name")
    found = proximity.load(str(path))
    assert found is not None and found.stations.size == 1


def test_reference_reads_and_the_map_share_one_connection(world, monkeypatch):
    path = world[0] / "dvf.duckdb"
    opened = _opens(monkeypatch)
    assert _reference() == [(36,)] and _reference() == [(36,)]
    assert duck.query(COUNT) == [{"n": 36}]
    assert _reference() == [(36,)]
    assert opened == [str(path)]
    assert duck._running == {}


def test_a_reference_read_needs_neither_the_grid_functions_nor_the_ads(world, monkeypatch):
    def unavailable(con: Any, name: str, **_: Any) -> None:
        raise RuntimeError(f"no {name} extension here")

    monkeypatch.setattr(duck, "load_extension", unavailable)
    assert _reference() == [(36,)]
    # The map says what it lacks, and leaves the connection to the others.
    with pytest.raises(RuntimeError, match="no h3 extension here"):
        duck.query(COUNT)
    assert _reference() == [(36,)]
    assert duck._running == {}


def test_the_map_equips_once_a_connection_a_reference_read_opened(world, monkeypatch):
    loaded: list[str] = []
    load = duck.load_extension

    def counted(con: Any, name: str, **kwargs: Any) -> None:
        loaded.append(f"{name} {kwargs}")
        load(con, name, **kwargs)

    monkeypatch.setattr(duck, "load_extension", counted)
    assert _reference() == [(36,)]
    opened = duck._con
    assert loaded == []
    assert duck.query(ADS) == [{"ads": 5, "cells": 1}]
    assert duck.query(ADS) == [{"ads": 5, "cells": 1}]
    assert duck.connect() is opened
    assert loaded == ["h3 {'community': True}", "sqlite {}"]


def test_without_a_listings_cache_nothing_is_attached_until_there_is_one(world):
    ads = world[0] / "listings.db"
    away = ads.with_name("away.db")
    ads.rename(away)
    assert duck.query(COUNT) == [{"n": 36}]  # the sales read without the ads
    # Attached all the same, the missing file would fail this listing of the
    # catalog, which is how the reference reads look for their tables.
    assert _reference("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'dvf'") == [(1,)]
    with pytest.raises(duckdb.Error, match="lbc"):
        duck.query(ADS)
    away.rename(ads)
    assert duck.query(ADS) == [{"ads": 5, "cells": 1}]


def test_the_ads_of_a_cache_whose_folder_has_an_apostrophe_are_read(world, monkeypatch):
    folder = world[0] / "l'index"
    folder.mkdir()
    ads = (world[0] / "listings.db").rename(folder / "listings.db")
    monkeypatch.setattr(duck, "LISTINGS_DB", ads)
    assert duck.query("SELECT count(*) AS ads FROM lbc.listings") == [{"ads": 5}]


@pytest.mark.parametrize("ours_first", [False, True])
def test_a_connection_put_in_by_hand_is_not_equipped(world, monkeypatch, ours_first):
    if ours_first:
        duck.query(COUNT)  # `_opened` then names another connection
    else:
        assert duck._opened is None
    monkeypatch.setattr(duck, "load_extension", lambda *a, **k: pytest.fail("equipped"))
    mine = duckdb.connect(":memory:")
    monkeypatch.setattr(duck, "_con", mine)
    assert duck.query("SELECT 7 AS n") == [{"n": 7}]
    assert duck._con is mine


def test_a_read_of_another_file_replaces_the_connection(world, tmp_path):
    other = tmp_path / "other.duckdb"
    with closing(duckdb.connect(str(other))) as con:
        con.execute("CREATE TABLE dvf AS SELECT 1 AS x UNION ALL SELECT 2")
    assert duck.query(COUNT) == [{"n": 36}]
    with closing(duck.reader(other)) as cur:
        assert cur.execute(COUNT).fetchall() == [(2,)]
    assert duck.query(COUNT) == [{"n": 36}]


def test_the_identity_of_the_file_is_asked_with_or_without_its_path(world):
    path = world[0] / "dvf.duckdb"
    st = path.stat()
    assert duck._identity() == duck._identity(path) == (st.st_ino, st.st_mtime_ns)
    assert duck._identity(world[0] / "none.duckdb") is None
    _one_sale_less(path)
    assert duck._identity() != (st.st_ino, st.st_mtime_ns)


def test_reads_are_counted_for_the_thread_that_took_them(world):
    path = world[0] / "dvf.duckdb"
    me = threading.get_ident()
    first, second = duck.reader(path), duck.reader(path)
    assert duck._running == {me: 2}
    _start(first.close).result(WAIT_S)  # whoever closes it
    assert duck._running == {me: 1} and _is_closed(first._cur)
    second.close()
    second.close()  # closed twice, counted out once
    assert duck._running == {}


def test_a_read_dropped_unclosed_is_closed_when_collected(world):
    read = duck.reader(world[0] / "dvf.duckdb")
    cur = read._cur
    assert not _is_closed(cur)
    del read
    gc.collect()
    assert duck._running == {} and _is_closed(cur)


def test_a_read_that_cannot_open_its_file_is_not_counted(world, tmp_path, monkeypatch):
    broken = tmp_path / "broken.duckdb"
    broken.write_text("not a database")
    gc.collect()  # what earlier tests left behind is not this test's
    unraisable: list[str] = []
    monkeypatch.setattr(sys, "unraisablehook", lambda u: unraisable.append(str(u.exc_value)))
    with pytest.raises(duckdb.Error):
        duck.reader(broken)
    gc.collect()
    assert unraisable == []  # the read half made is collected without a sound
    assert duck._running == {} and duck._con is None
    assert duck.query(COUNT) == [{"n": 36}]


def test_a_swap_under_a_reference_read_left_open_then_reads_the_new_file(world):
    # `arpent-init` swaps the file while a reference read (opendata) holds it
    # open. DuckDB keeps one instance per path: opened again before that read
    # is over, the file is the old one still, with `lbc` already attached.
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


def test_a_swap_under_a_map_read_and_a_reference_read_waits_for_both(world):
    path, watched = world[0] / "dvf.duckdb", world[1]
    gate = _Gate()
    reference = opendata._open_duckdb()
    assert reference.execute(COUNT).fetchall() == [(36,)]
    slow = _start(duck.query, f"SELECT hold() AS held, ({COUNT}) AS n")
    assert gate.one_more_is_in_flight()

    _one_sale_less(path)
    on_the_map = _start(duck.query, COUNT)
    assert watched.one_more_waits()  # it saw the new file, and waits to close
    in_reference = _start(_reference)
    assert watched.one_more_waits()  # behind that close

    gate.open()
    assert slow.result(WAIT_S) == [{"held": True, "n": 36}]
    # One of the two reads is over: both wait again, for the other one.
    assert watched.one_more_waits() and watched.one_more_waits()
    assert not on_the_map.done() and not in_reference.done()
    assert reference.execute(COUNT).fetchall() == [(36,)]

    reference.close()
    assert on_the_map.result(WAIT_S) == [{"n": 35}]
    assert in_reference.result(WAIT_S) == [(35,)]
    assert duck._running == {}


def test_a_thread_holding_a_read_takes_another_on_the_same_file_despite_a_swap(world):
    # It cannot wait for the swap: the swap waits for the read it holds.
    path = world[0] / "dvf.duckdb"
    assert duck.query(COUNT) == [{"n": 36}]

    def priced_with_the_ads() -> list[dict]:
        with closing(opendata._open_duckdb()):
            _one_sale_less(path)
            return duck.query(COUNT)

    assert _start(priced_with_the_ads).result(WAIT_S) == [{"n": 36}]
    assert duck.query(COUNT) == [{"n": 35}]


def test_a_thread_holding_a_read_takes_another_while_a_close_waits_for_it(world):
    watched = world[1]
    held, go = threading.Event(), threading.Event()

    def priced_with_the_ads() -> list[dict]:
        with closing(opendata._open_duckdb()):
            held.set()
            assert go.wait(WAIT_S)
            return duck.query(COUNT)

    reads = _start(priced_with_the_ads)
    assert held.wait(WAIT_S)
    closed = _start(duck.close)
    assert watched.one_more_waits()
    go.set()
    assert reads.result(WAIT_S) == [{"n": 36}]
    closed.result(WAIT_S)
    assert duck._con is None and duck._running == {}
