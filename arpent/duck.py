"""The joined read model: DVF sales and the listings cache, one query engine.

Two datasets answer almost every question this project asks — notarial sales
(DuckDB) and the ads we scraped (SQLite) — and the interesting questions need
both at once: "these ads, priced against the sales around them", "the rent this
neighbourhood asks against what it sells for". DuckDB `ATTACH`es the SQLite
file, so those stay one query instead of two round-trips joined in Python.

A read holds the DuckDB side of `dblock` for as long as it has its cursor:
the scanner's SQLite and Python's must not have listings.db open together.

Read-only throughout. Nothing here triggers a scrape, and nothing here writes:
the MCP server owns the write side of listings.db, and a read that took its
lock would stall a scrape mid-cache.

Cell ids leave as decimal *strings*: an H3 index is a 64-bit integer and JSON
numbers in JavaScript lose precision above 2^53.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, Literal, Optional

from . import dblock, scoring
from .duckdb_ext import load_extension
from .hedonic import car_fold
from .opendata import DVF_DB_PATH
from .store import _DEFAULT_PATH as LISTINGS_DB, reading
from .text import fold

log = logging.getLogger(__name__)

_con: Any = None
# The connection this module opened, and the identity of the file it reads.
_opened: tuple[Any, Any] | None = None
# The connection that has the map's extras: the grid functions and the ads.
_equipped: Any = None
# Guards the connection's life (open, swap, close) and the two counts below.
# Never held while a read runs: that is what lets reads run side by side.
_lock = threading.Condition()
# Reads holding a cursor, by the thread that took it: from `_Read` to its
# `close`.
_running: dict[int, int] = {}
# `close` calls waiting for those reads to end. No read starts meanwhile.
_closing = 0


def _identity(path: Any = None) -> Any:
    """What tells one build of the DVF file from the next (the one at
    `DVF_DB_PATH` unless `path` says otherwise); None when it is not there.
    Reads no state of this module: callable with or without `_lock`."""
    try:
        st = os.stat(DVF_DB_PATH if path is None else path)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns


def connect() -> Any:
    """The shared read-only connection, opened on first use, and again when
    `arpent-init` swapped a new file in (arpent/bootstrap.py): the old one
    would go on reading the replaced data, kept on disk for it alone.

    It is the only connection this process holds on the DVF file: the map
    (`query`) and the reference reads (`reader`, behind `opendata`) both go
    through it. DuckDB keeps one instance per path for as long as anything
    holds it, so a second connection kept open across a swap would hand the
    old file, already attached, to whoever opens the path next.

    Nothing executes on it: every read takes a cursor of its own, a
    connection to the same database instance (same loaded extensions, same
    attached `lbc`), so reads from several threads run at once. Opening and
    closing stay one at a time, under `_lock`.

    A swap is seen here, by the first read after it. The connection can only
    be replaced once the reads still on the old file have ended: DuckDB
    refuses to close a connection whose cursor is busy, and a connection
    opened before the last of them is gone would be handed the old file
    again. That wait is `close`.
    """
    # `dblock` before `_lock`, here as in `_Read`: the grid attaches listings.db.
    with dblock.using(dblock.DUCKDB), _lock:
        return _connection(DVF_DB_PATH, grid=True)


def _connection(path: Any, *, grid: bool) -> Any:
    """The connection on the file at `path`, once `_lock` is held. `grid`
    asks for the map's extras too."""
    global _con, _opened
    # A thread that already holds a read goes straight on: the close, or the
    # swap, it would wait for is itself waiting for that read to end.
    if threading.get_ident() not in _running:
        # Wait out a close in progress: a read started now would run on the
        # connection being dropped, and keep that close waiting.
        while _closing:
            _lock.wait()
        if _opened is not None and _opened[0] is _con and _identity(path) != _opened[1]:
            close()
    if _con is None:
        import duckdb

        # Before opening: a swap in between is then seen at the next read.
        opened = _identity(path)
        con = duckdb.connect(str(path), read_only=True)
        _con, _opened = con, (con, opened)
    if grid:
        _equip(_con)
    return _con


def _equip(con: Any) -> None:
    """Give `con` the grid functions and the ads, the first time the map
    reads on it. Not at opening: a reference read has to answer on a machine
    that has neither the extensions nor a listings cache. A connection put in
    by hand (a test) is left as it came."""
    global _equipped
    if _equipped is con or _opened is None or _opened[0] is not con:
        return
    # LOAD-then-INSTALL: a machine that already has the extensions opens
    # the map with no network round trip, and one that has neither the
    # extension nor a way to fetch it says so instead of dying on a bare
    # HTTP 403 (see duckdb_ext).
    load_extension(con, "h3", community=True)
    load_extension(con, "sqlite")
    # No listings cache yet (a machine that never searched): nothing to attach,
    # and the next read looks again. DuckDB would attach the missing file all
    # the same, then fail every listing of the catalog (`duckdb_tables()`),
    # the one a reference read does on its cursor included.
    if not os.path.exists(LISTINGS_DB):
        return
    # READ_ONLY so a read can never take a write lock away from the MCP
    # server while it is caching a scrape.
    # ATTACH does not accept a bound parameter. Escape the SQL literal: the
    # path is configurable and may contain an apostrophe (or SQL syntax).
    path_literal = str(LISTINGS_DB).replace("'", "''")
    con.execute(f"ATTACH '{path_literal}' AS lbc (TYPE sqlite, READ_ONLY)")
    _equipped = con


class _Read:
    """A cursor of the shared connection, counted in flight until `close`.

    A swap or a `close` waits for it, so whoever takes one closes it: `query`
    does, and the callers of `reader` do with `contextlib.closing`. One
    dropped unclosed is closed when it is collected.
    """

    def __init__(self, path: Any, *, grid: bool) -> None:
        # equivalent mutant: the first value is only left when opening fails: then
        # __init__ raises, no caller gets the object, and `close` (so `__del__`)
        # returns on `_thread` being None before it touches `_cur`
        self._cur: Any = None
        self._thread: Optional[int] = None  # the thread counted for it
        # Outside `_lock`: the wait for Python's side holds no other read back.
        side = dblock.acquire(dblock.DUCKDB)
        try:
            with _lock:
                self._cur = _connection(path, grid=grid).cursor()
                self._thread = threading.get_ident()
                _running[self._thread] = _running.get(self._thread, 0) + 1
        except BaseException:
            dblock.release(dblock.DUCKDB, side)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)

    def close(self) -> None:
        with _lock:
            thread, self._thread = self._thread, None
        if thread is None:
            return  # closed already, or never opened
        try:
            self._cur.close()
        finally:
            with _lock:
                _running[thread] -= 1
                if not _running[thread]:
                    del _running[thread]
                _lock.notify_all()
            dblock.release(dblock.DUCKDB, thread)

    __del__ = close


def reader(path: Any) -> Any:
    """A cursor on the DVF file at `path`, for a caller that runs its own
    statements (`execute`, `fetchall`…) then closes it.

    It is taken on the map's connection, with the same guarantees as `query`:
    a file swapped in is seen, and a swap waits for the read to end. So it is
    held for the time of its statements, not kept: while it is open, every
    read that saw a new file waits. It comes without the grid functions and
    the ads, unless the map already brought them in.
    """
    # equivalent mutant: `grid` is only tested for truth (`if grid:` in
    # `_connection`), so None asks for the same thing as False
    return _Read(path, grid=False)


def commune_key(name: str) -> str:
    return re.sub(r"[-'’\s]+", " ", fold(name).replace("œ", "oe")).strip()


def commune_sql(column: Literal["commune", "city"], *, parent: bool = False) -> str:
    """The SQL equivalent of commune_key, with optional PLM arrondissement folding."""
    name = (f"trim(regexp_replace(replace(lower(strip_accents({column})), 'œ', 'oe'), "
            "'[-''’[:space:]]+', ' ', 'g'))")
    if parent:
        return (f"regexp_replace({name}, "
                r"'^(paris|lyon|marseille) [0-9]+(er|e|eme)? arrondissement$', '\1')")
    return name


def commune_match(column: Literal["commune", "city"]) -> str:
    """Bind the same name twice so Paris also finds its arrondissements."""
    return f"({commune_sql(column)} = ? OR {commune_sql(column, parent=True)} = ?)"


def query(sql: str, params: tuple = ()) -> list[dict]:
    """One read, on a cursor of its own. `_lock` covers taking the cursor, not
    the query: DuckDB runs the queries of separate cursors in parallel, and
    refuses a second call on a connection that is busy with one."""
    with closing(_Read(DVF_DB_PATH, grid=True)) as cur:
        cur.execute(sql, list(params))
        cols = [d[0] for d in cur.description]
        # equivalent mutant: a row has one value per described column, so
        # `strict` never has anything to refuse
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


# The columns of a car's ad compared as folded text: brand, model, fuel, gearbox and
# vehicle_type. Only a car has them.
def car_key(column: str) -> Callable[[Optional[str]], str]:
    """How `column` is compared: brand and model as the price model keys them."""
    return car_fold if column in ("brand", "model") else fold


# Reading the spellings takes as long as the cars are many (75 ms for 20 000 on the
# columns without an index), so each column's are kept. An ad written with a spelling
# never read before is found `SPELLINGS_TTL_S` later at most; one written as others
# already are, at once. The age alone, not the file's date: the indexer writes all
# day, and each of its writes would have every request read again.
SPELLINGS_TTL_S = 30.0
_clock = time.monotonic
_spellings_kept: dict[tuple[str, str], tuple[float, dict[str, str]]] = {}
_spellings_lock = threading.Lock()


def _kept(path: str, column: str) -> Optional[dict[str, str]]:
    # equivalent mutant: the default age is never read, there are no keys to go with it
    at, keys = _spellings_kept.get((path, column), (0.0, None))
    # equivalent mutant: <= differs only at an age of exactly the TTL, to the nanosecond
    return keys if keys is not None and _clock() - at < SPELLINGS_TTL_S else None


def _read_spellings(columns: list[str]) -> tuple[dict[str, dict[str, str]], bool]:
    """Read by SQLite itself, not through DuckDB. For brand and model idx_car holds
    the answer (2 ms for 5 000 cars); the other columns are read from the car rows.

    Returns them, and whether there is any car. A file that is not there yet, or
    holds no ads table, has none: the query that follows fails on it as it always did.
    """
    # equivalent mutant: SQL keywords and column names are case-insensitive
    sql = f"SELECT DISTINCT {', '.join(columns)} FROM listings WHERE kind = 'car'"
    try:
        with reading(Path(LISTINGS_DB)) as con:
            rows = con.execute(sql).fetchall()
    except sqlite3.OperationalError as e:
        if os.path.exists(LISTINGS_DB) and "no such table" not in str(e):
            raise
        rows = []
    # equivalent mutant: without the test NULL would have a key, and NULL is in no IN
    return {column: {r[column]: car_key(column)(r[column]) for r in rows if r[column] is not None}
            for column in columns}, bool(rows)


def spellings(*columns: str) -> list[dict[str, str]]:
    """For each of `columns`, each value the car ads carry in it, with its `car_key`.

    SQL cannot fold as Python does (DuckDB has no NFKD, its spaces are not
    Python's): a second rule written in SQL files « Land  Rover » apart from
    « Land Rover ». So Python folds the spellings, and a query compares the
    stored values themselves.
    """
    path = str(LISTINGS_DB)
    found = {column: _kept(path, column) for column in columns}
    if None in found.values():
        with _spellings_lock:  # requests arriving together read once
            found = {column: _kept(path, column) for column in columns}
            stale = [column for column, keys in found.items() if keys is None]
            if stale:
                at = _clock()  # before the read: what is written during it is not older
                read, any_car = _read_spellings(stale)
                for column, keys in read.items():
                    found[column] = keys
                    if any_car:  # none yet: the first search of a machine is about to write
                        _spellings_kept[path, column] = (at, keys)
    return [found[column] or {} for column in columns]


def spelled(**matches: Callable[[str], bool]) -> tuple[str, list]:
    """The condition « each named column, folded, satisfies its test », and its
    parameters: `spelled(brand=…, fuel=…)`, in one read of the ads."""
    conditions, params = [], []
    # equivalent mutant: spellings answers one per column asked, strict never refuses
    for (column, match), keys in zip(matches.items(), spellings(*matches), strict=True):
        raws = [raw for raw, key in keys.items() if match(key)]
        # No spelling at all: DuckDB 1.1, which pyproject.toml still allows, refuses `IN ()`.
        # equivalent mutant: on the tests' DuckDB (2.0) and on SQLite, `IN ()` is false
        # too; the guard is for the older DuckDB.
        conditions.append(f"{column} IN ({','.join('?' * len(raws))})" if raws
                          # equivalent mutant: SQL keywords are case-insensitive
                          else "FALSE")
        params += raws
    # equivalent mutant: SQL keywords are case-insensitive
    return " AND ".join(conditions), params


def close() -> None:
    """Drop the connection — for a test fixture, or after a DVF rebuild.

    Waits for the reads in flight to end, and holds back the ones that
    arrive meanwhile (see `connect`): closing under a busy cursor raises.
    """
    global _con, _opened, _closing
    with _lock:
        _closing += 1
        try:
            while _running:
                _lock.wait()
            # Forgotten before it is closed: a close that raises must not leave
            # a dead connection behind for every later query.
            con, _con, _opened = _con, None, None
            if con is not None:
                con.close()
        finally:
            _closing -= 1
            _lock.notify_all()


# A column a newer build added to listings.db. This connection attaches the
# file read-only and cannot migrate it, so a query naming the column must first
# ask whether it is there. A miss is asked again after `_RECHECK_S` (a writer
# migrates the file while the site runs: the MCP server, the worker, or the
# site's own spend ledger through `store`); a hit stays.
_columns_seen: dict[tuple[str, str], tuple[float, bool]] = {}
_RECHECK_S = 60.0


def has_listing_column(column: str) -> bool:
    key = (str(LISTINGS_DB), column)
    # equivalent mutant: a 1.0 default asks just as well: time.monotonic() is far past 1 s
    at, found = _columns_seen.get(key, (0.0, False))
    # equivalent mutant: <= differs only at exactly _RECHECK_S, to the nanosecond
    if found or (at and time.monotonic() - at < _RECHECK_S):
        return found
    rows = query(
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "SELECT 1 FROM duckdb_columns() WHERE database_name = 'lbc' "
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "AND table_name = 'listings' AND column_name = ?", (column,))
    _columns_seen[key] = (time.monotonic(), bool(rows))
    return bool(rows)


def furnished_sql() -> str:
    """The `furnished` column (1, 0 or NULL), or NULL for a file not migrated
    to v9 yet: the site opens it read-only and cannot add the column."""
    # equivalent mutant: DuckDB ignores the case of identifiers and types
    return "furnished" if has_listing_column("furnished") else "NULL::INTEGER"


def comparable_sql() -> str:
    """Whether an ad's price compares with others. For a sale, its price is not a
    placeholder and the store read its words and found them ordinary (`sale_read`): what
    warns is written once, in `scoring.sale_warning`. A sale not read yet, or read with
    other rules, compares with none until the store reads it (`store.read_sales`), and so
    does every sale of a file not migrated to v10 yet, which the site opens read-only."""
    ordinary = (f"sale_read = '{scoring.ORDINARY_WORDS}'"
                # equivalent mutant: SQL keywords are case-insensitive
                if has_listing_column("sale_read") else "false")
    return f"(kind <> 'for_sale' OR (price > {scoring.SYMBOLIC_PRICE} AND {ordinary}))"


def unread_sale_sql() -> str:
    """Whether an ad is a sale the store has not read with the current rules
    (`store.read_sales`): `comparable_sql` leaves it out of the medians until then."""
    read_by = (scoring.UNREAD_WORDS_SQL
               # equivalent mutant: SQL keywords are case-insensitive
               if has_listing_column("sale_read") else "true")
    return f"(kind = 'for_sale' AND {read_by})"


def full_text_sql() -> str:
    """The `full_text` column (v11), or NULL for a file not migrated yet."""
    return "full_text" if has_listing_column("full_text") else "NULL::INTEGER"


def as_bool(stored: Any) -> Optional[bool]:
    """SQLite's 1 / 0 / NULL as true / false / unknown."""
    return None if stored is None else bool(stored)


def started_at_sql() -> str:
    """When an ad went on the market: its publication date once the file has
    one (v8), else our first sighting."""
    return "coalesce(posted_at, first_seen_at)" if has_listing_column("posted_at") \
        else "first_seen_at"
