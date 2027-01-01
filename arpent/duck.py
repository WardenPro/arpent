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
import unicodedata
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
# In place of the file's identity in `_opened`: a connection to open again.
_BROKEN = object()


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
    _attach_listings(con)
    _equipped = con


def _attach_listings(con: Any) -> None:
    """The listings cache, as `lbc`, through DuckDB's sqlite scanner."""
    # READ_ONLY so a read can never take a write lock away from the MCP
    # server while it is caching a scrape.
    # ATTACH does not accept a bound parameter. Escape the SQL literal: the
    # path is configurable and may contain an apostrophe (or SQL syntax).
    path_literal = str(LISTINGS_DB).replace("'", "''")
    con.execute(f"ATTACH '{path_literal}' AS lbc (TYPE sqlite, READ_ONLY)")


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
                self._con = _connection(path, grid=grid)
                self._cur = self._con.cursor()
                self._thread = threading.get_ident()
                _running[self._thread] = _running.get(self._thread, 0) + 1
        except BaseException:
            dblock.release(dblock.DUCKDB, side)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cur, name)

    def condemn(self) -> None:
        """Have the next read open the connection again: DuckDB invalidated its
        database. Marked, not closed here: `close` waits for every read,
        this one included."""
        global _opened
        with _lock:
            if _opened is not None and _opened[0] is self._con:
                _opened = (self._con, _BROKEN)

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


def commune_key(name: Optional[str]) -> str:
    """The one form a commune's name is compared in, on both sides.

    INSEE writes « Œuilly », « Saint-Étienne », « L'Haÿ-les-Roses »; a keyboard
    writes « oeuilly », « saint etienne », « l’hay les roses »; the REI writes
    capitals without accents; a web page writes spaces and a hyphen that do not
    break the line. All of them give one key: case and accents dropped
    (`text.fold`), the ligature « œ » unfolded, and every run of hyphens,
    apostrophes (straight or typographic) and spaces of any kind read as one
    space.

    Every lookup of a commune by its name goes through this key, and through
    `commune_sql` for the stored side. No table stores the key: the names stay
    as their source writes them, so a file built earlier reads the same.

    What it leaves alone: « St » is not spelled out (`insee.normalize_name`
    does it for the ads), and « æ », which no commune of France is written
    with, is not unfolded. Whatever reads in Latin reads alike on both sides:
    the characters Unicode keeps for compatibility (« ﬁ », « ² », « ㎡ ») are
    spelled out for DuckDB too (`_COMPATIBILITY_BLOCKS`), and every mark is
    dropped, as `strip_accents` does, not only those `fold` calls combining
    (the selector that makes an emoji of « ❤ »). DuckDB does not fold the other
    scripts as Python does, and no name of a commune is written in one.
    """
    key = "".join(c for c in fold(name) if not unicodedata.category(c).startswith("M"))
    # `fold` already made a plain hyphen of the one that does not break (U+2011).
    return re.sub(r"[-'’\u2010\s]+", " ", key.replace("œ", "oe")).strip()


# What `\s` is to Python, for RE2: its `[:space:]` is ASCII only, `\p{Z}` adds
# the spaces of Unicode (no-break, thin…), and the last five are the controls
# Python also splits on. With the two typographic hyphens, U+2010 and U+2011.
_SEPARATORS_SQL = r"[-''’\x{2010}\x{2011}[:space:]\p{Z}\x{1c}-\x{1f}\x{85}]+"


# Where Unicode holds the characters that NFKD (`text.fold`) spells in Latin and
# DuckDB's `strip_accents` leaves as they are: ligatures, superscripts, circled
# and squared signs (« ㎡ »), full width, the letters of formulas. A test asks
# both sides about every character there is, and names any left out of these.
_COMPATIBILITY_BLOCKS = (
    range(0xA0, 0x250), range(0x2B0, 0x2E4), range(0x37A, 0x386), range(0x1D00, 0x20A9),
    range(0x2100, 0x2190), range(0x2460, 0x24EB), range(0x2A74, 0x2C7E), range(0x3000, 0x3001),
    range(0x309B, 0x309D), range(0x3250, 0x3260), range(0x32B1, 0x32D0), range(0x3371, 0x3400),
    range(0xA7F2, 0xA7FA), range(0xFB00, 0xFB2A), range(0xFC5E, 0xFC64), range(0xFE10, 0xFFE6),
    range(0x10783, 0x107BA), range(0x1D400, 0x1D800), range(0x1F100, 0x1F191),
    range(0x1FBF0, 0x1FBFA))


def _spelled_out() -> dict[str, str]:
    """What `fold` makes of each of those characters."""
    table: dict[str, str] = {}
    for block in _COMPATIBILITY_BLOCKS:
        for char in map(chr, block):
            spelled = unicodedata.normalize("NFKD", char)
            if spelled != unicodedata.normalize("NFD", char):
                table[char] = "".join(c for c in spelled if not unicodedata.combining(c))
    return table


_SPELLED = _spelled_out()


def _spelled_sql(column: str) -> str:
    """`column` with those characters spelled out. A name without any, nearly
    every one, pays one regular expression. The table goes in as two strings:
    DuckDB binds a list of hundreds of literals in milliseconds, at every query."""
    chars = "\x01".join(_SPELLED)
    # An apostrophe among the spellings is doubled, as SQL quotes it.
    spelled = "\x01".join(_SPELLED.values()).replace("'", "''")
    found = f"list_position(string_split('{chars}', chr(1)), c)"
    each = f"coalesce(string_split('{spelled}', chr(1))[{found}], c)"
    # A comprehension, not a lambda: the two lambda syntaxes of DuckDB exclude
    # each other across the versions we accept.
    # equivalent mutant: a separator in the class only sends more names to the
    # spelling, which leaves every character outside the table as it is
    return (f"CASE WHEN regexp_matches({column}, '[{''.join(_SPELLED)}]') "
            f"THEN array_to_string([{each} FOR c IN string_split({column}, '')], '') "
            f"ELSE {column} END")


# Paris, Lyon and Marseille have communes of their own under them.
_ARRONDISSEMENT_OF = r"^(paris|lyon|marseille) [0-9]+(er|e|eme)? arrondissement$"


def _city_sql(name: str) -> str:
    """`name`, a key in SQL, with an arrondissement read as its city."""
    return f"regexp_replace({name}, '{_ARRONDISSEMENT_OF}', '\\1')"


def commune_sql(column: Literal["commune", "city"], *, parent: bool = False) -> str:
    """The SQL equivalent of commune_key, with optional PLM arrondissement folding.

    It runs a regular expression on every row: fine on a reference table or the
    listings, far too slow on the sales themselves (see `dvf_named`)."""
    name = (f"trim(regexp_replace(replace(lower(strip_accents({_spelled_sql(column)})), 'œ', 'oe'), "
            f"'{_SEPARATORS_SQL}', ' ', 'g'))")
    return _city_sql(name) if parent else name


# What a site writes around the town of an ad, as patterns over a commune key
# (lower case, single plain spaces). Python's `re` and DuckDB's RE2 read each
# of them alike: ASCII classes only, and `\b` taken as ASCII on both sides.
# A postcode is five figures after the name, with whatever follows it.
_POSTCODE_TAIL = r" [0-9]{5}( .*)?$"
_CEDEX_TAIL = r" cedex( [0-9]+)?$"
_SAINT = r"\bst(e?)\b"


def town_key(name: Optional[str]) -> str:
    """The town of an ad, whoever wrote it, as a commune key.

    leboncoin files an ad under « Thonon-les-Bains 74200 Ouest » (the postcode,
    often the neighbourhood), a business under « Lyon CEDEX 03 », a keyboard
    under « st etienne ». `commune_key`, then the postcode and what follows it
    dropped, « CEDEX » dropped, « St » spelled out: « thonon les bains »,
    « lyon », « saint etienne ».

    `listings.city` keeps the site's label and no column stores this key: it is
    `town_sql` for DuckDB and the function `town_key` of every SQLite connection
    (`store.town_key`). An arrondissement stays apart from its city, which
    `town_sql(parent=True)` and `insee.normalize_name` fold in.
    """
    key = commune_key(name)
    for tail in (_POSTCODE_TAIL, _CEDEX_TAIL):
        key = re.sub(tail, "", key)
    return re.sub(_SAINT, r"saint\1", key, flags=re.ASCII)


# What commune_key reads as a space, in a label whose spaces are plain ones.
_LABEL_SEPARATORS = "-'’\u2010\u2011 "


def town_name(label: Optional[str]) -> str:
    """The town of an ad's label as its site spells it, to be shown or looked
    up: what `town_key` drops from the end is dropped, nothing is folded.

    The label is cut where `town_key` itself says the town ends: at the first
    separator before which it reads the same town as in the whole label."""
    name = " ".join((label or "").split()).strip(_LABEL_SEPARATORS)
    key = town_key(name)
    for cut in re.finditer(f"[{_LABEL_SEPARATORS}]+", name):
        if town_key(name[:cut.start()]) == key:
            return name[:cut.start()]
    return name


def town_sql(column: Literal["city"], *, parent: bool = False) -> str:
    """The SQL equivalent of town_key; with `parent`, an arrondissement of
    Paris, Lyon or Marseille is read as its city.

    Four regular expressions on every row: for the listings, not for the sales."""
    name = commune_sql(column)
    for tail in (_POSTCODE_TAIL, _CEDEX_TAIL):
        name = f"regexp_replace({name}, '{tail}', '')"
    name = f"regexp_replace({name}, '{_SAINT}', 'saint\\1', 'g')"
    return _city_sql(name) if parent else name


# The communes of one DVF file by the key of their name, kept for the process:
# (the file it was read from, {parent: {key: codes}}). Folding `nom_commune` on
# every sale takes seconds and grouping the sales a quarter of one: the names
# are read once per file, and the sales are then asked by their code.
_Names = dict[bool, dict[str, list[str]]]
_names: Optional[tuple[Any, _Names]] = None
_names_lock = threading.Lock()


def _read_names(con: Any) -> _Names:
    """One pass over the sales, on a `reader` cursor of the DVF file: it needs
    neither the grid functions nor the listings cache, which the MCP server's
    `dvf` tool runs without."""
    name = commune_sql("commune")  # equivalent mutant: DuckDB ignores identifier case
    city = commune_sql("commune", parent=True)  # equivalent mutant: DuckDB ignores identifier case
    # B608: `name` and `city` are fixed fragments, nothing comes from outside.
    rows = con.execute(
        f"""WITH named AS MATERIALIZED (
                SELECT code_commune, nom_commune AS commune, count(*) AS n FROM dvf
                WHERE code_commune IS NOT NULL AND nom_commune IS NOT NULL GROUP BY ALL
            ), keyed AS (
                SELECT code_commune, {name} AS name, {city} AS city FROM named
            )
            SELECT FALSE, name, list(DISTINCT code_commune ORDER BY code_commune)
            FROM keyed GROUP BY name
            UNION ALL
            -- A city is asked by its name or by an arrondissement's own.
            SELECT TRUE, name, list(DISTINCT code_commune ORDER BY code_commune)
            FROM (SELECT code_commune, name FROM keyed
                  UNION ALL SELECT code_commune, city FROM keyed)
            GROUP BY name""").fetchall()  # nosec B608
    names: _Names = {False: {}, True: {}}
    for parent, key, codes in rows:
        names[parent][key] = codes
    return names


def _dvf_names(path: str) -> _Names:
    """The names of the DVF file at `path`, read again when `arpent-init`
    swapped a new file in (arpent/bootstrap.py).

    They are read on the shared connection (`reader`): after a swap, a second
    one on the same path would be handed the replaced file. Not to be called by
    a thread that holds a read, which would be given that file too."""
    global _names
    try:
        st = os.stat(path)
    except OSError:
        # No file, no commune: the read of the sales that follows says so.
        return {False: {}, True: {}}
    # Before reading: a swap in between is then seen at the next call.
    identity = (path, st.st_ino, st.st_mtime_ns)
    known = _names
    if known is not None and known[0] == identity:
        return known[1]
    # The cursor first: taking it may wait for the reads on a replaced file to
    # end, and nothing waits for another read while it holds `_names_lock`.
    # The lock is held while reading: a second thread waits for the names, it
    # does not read them too.
    with closing(reader(path)) as con, _names_lock:
        if _names is None or _names[0] != identity:
            _names = (identity, _read_names(con))
        return _names[1]


def commune_codes(name: Optional[str], *, parent: bool = False,
                  path: Optional[str] = None) -> list[str]:
    """The INSEE codes of the communes DVF files under `name`, whatever its
    spelling (`commune_key`), in order; with `parent`, a city also names its
    arrondissements (Paris, Lyon, Marseille). Empty when DVF knows no such name.

    `path` is the DVF file, for a caller that reads another one than this module."""
    return list(_dvf_names(path or DVF_DB_PATH)[parent].get(commune_key(name), ()))


def dvf_named(name: Optional[str], *, parent: bool = False,
              path: Optional[str] = None) -> tuple[str, list[str]]:
    """WHERE fragment over `dvf` and the values it binds: the sales of the
    communes named `name` (see `commune_codes`), read by their code."""
    codes = commune_codes(name, parent=parent, path=path)
    if not codes:
        # equivalent mutant: SQL keywords are case-insensitive
        return "FALSE", []
    return f"code_commune IN ({', '.join('?' * len(codes))})", codes


def commune_match(column: Literal["commune", "city"]) -> str:
    """Bind the same name twice so Paris also finds its arrondissements."""
    return f"({commune_sql(column)} = ? OR {commune_sql(column, parent=True)} = ?)"


# The town of each label of the listings cache, kept for the process and read
# again once the file or its write-ahead log has changed, whoever wrote.
#
# Never through Python's `sqlite3`: DuckDB's sqlite scanner is a second copy of
# SQLite, and the locks of a file are held by the process, so neither copy sees
# the other's. A Python connection kept open here (for `PRAGMA data_version`)
# had the files of its write-ahead log truncated or removed under it: the
# process died of a bus error, or the next write of the store failed with « disk
# I/O error ».
_Labels = dict[str, tuple[str, str]]  # label -> (town, the city of an arrondissement)
_Stamp = tuple[Any, ...]
_labels: tuple[Optional[_Stamp], _Labels] = (None, {})  # (the file's stamp, labels)
_labels_lock = threading.Lock()
# A file written this recently is read again: two writes within one tick of its
# clock can leave the same stamp.
_SETTLED_NS = 100_000_000


def _listings_stamp() -> Optional[tuple[_Stamp, int]]:
    """What changes with every commit to the listings cache, and when it last
    did; None without a file. `stat` only: opening and closing one of these files
    would drop the locks this process holds on it."""
    path = str(LISTINGS_DB)
    try:
        db = os.stat(path)
    except OSError:
        return None
    stamp: _Stamp = (db.st_ino, db.st_size, db.st_mtime_ns)
    written = db.st_mtime_ns
    try:
        wal = os.stat(path + "-wal")
    except OSError:
        return stamp, written
    # An empty log holds no write: every reader creates and removes one.
    if wal.st_size:
        stamp += (wal.st_ino, wal.st_size, wal.st_mtime_ns)
        written = max(written, wal.st_mtime_ns)
    return stamp, written


# A connection to a database in memory, for the labels alone: neither the shared
# one, which needs a DVF file, nor the callers' `query`. Kept, because loading
# the scanner into a new database costs hundreds of milliseconds. Used under
# `_labels_lock`; it holds no file between two reads.
_private: Any = None


def _labels_connection() -> Any:
    global _private
    if _private is None:
        import duckdb

        con = duckdb.connect()
        load_extension(con, "sqlite")
        _private = con
    return _private


def _stored_labels() -> list[str]:
    """Every label `listings.city` holds, read by DuckDB."""
    con = _labels_connection()
    _attach_listings(con)
    try:
        # A file nothing has written the ads to yet holds no label.
        # equivalent mutant: SQL keywords and column names are case-insensitive
        if not con.execute("SELECT 1 FROM duckdb_tables() WHERE database_name = 'lbc' "
                           # equivalent mutant: SQL keywords and column names are case-insensitive
                           "AND table_name = 'listings'").fetchall():
            return []
        return [city for city, in con.execute(
            # equivalent mutant: SQL keywords and column names are case-insensitive
            "SELECT DISTINCT city FROM lbc.listings WHERE city IS NOT NULL").fetchall()]
    finally:
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        con.execute("DETACH lbc")


def _label_keys(labels: list[str]) -> _Labels:
    """The two town keys (`town_sql`) of each label."""
    town = town_sql("city")  # equivalent mutant: DuckDB ignores identifier case
    parent = town_sql("city", parent=True)  # equivalent mutant: DuckDB ignores identifier case
    # B608: two fixed fragments, the labels are bound.
    rows = _labels_connection().execute(
        f"SELECT city, {town}, {parent} FROM (SELECT unnest(?) AS city)",  # nosec B608
        [labels]).fetchall()
    return {label: (key, city) for label, key, city in rows}


def town_labels() -> _Labels:
    """The two town keys of every label `listings.city` holds in the cache.

    A label's keys are computed once: `town_sql` costs some microseconds a row
    and a cache holds thousands of labels, few of them new after a scrape."""
    global _labels
    # The read is DuckDB's: it holds that side of `dblock`, taken before
    # `_labels_lock` as before `_lock` in `_Read`, or a thread reading through
    # DuckDB while it waits for the lock would close the door on its holder.
    with dblock.using(dblock.DUCKDB), _labels_lock:
        # Before reading: a commit in between is then seen at the next call.
        found = _listings_stamp()
        if found is None:
            return {}
        stamp, written = found
        if _labels[0] != stamp:
            stored = _stored_labels()
            known = _labels[1]
            new = [label for label in stored if label not in known]
            if new:
                known = known | _label_keys(new)
            settled = time.time_ns() - written >= _SETTLED_NS
            _labels = (stamp if settled else None, {label: known[label] for label in stored})
        return _labels[1]


def town_match(name: Optional[str], *, parent: bool = True) -> tuple[str, list[list[str]]]:
    """WHERE fragment over the ads (`lbc.listings`, or rows that kept its
    `city`) and the values it binds: those of the town `name` (see `town_key`).
    With `parent`, an arrondissement also answers for Paris, Lyon or Marseille.
    """
    key = town_key(name)
    labels = [label for label, (town, city) in town_labels().items()
              if key == town or (parent and key == city)]
    if not labels:
        # equivalent mutant: SQL keywords are case-insensitive
        return "FALSE", []
    # One list, not one marker per label: DuckDB is slow to bind thousands.
    # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
    return "city IN (SELECT unnest(?))", [labels]


def query(sql: str, params: tuple = ()) -> list[dict]:
    """One read, on a cursor of its own. `_lock` covers taking the cursor, not
    the query: DuckDB runs the queries of separate cursors in parallel, and
    refuses a second call on a connection that is busy with one.

    An internal error invalidates the whole database: every later read, the
    sales included, would fail until the process restarts. A text of
    listings.db that is not UTF-8 does that to a keyword search (`lower`). The
    query still fails; the next read opens a new connection."""
    import duckdb

    with closing(_Read(DVF_DB_PATH, grid=True)) as cur:
        try:
            cur.execute(sql, list(params))
            cols = [d[0] for d in cur.description]
            # equivalent mutant (3): a row has one value per described column, so
            # `strict` never has anything to refuse
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
        except (duckdb.InternalException, duckdb.FatalException):
            cur.condemn()
            raise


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
    # equivalent mutant (2): DuckDB and SQLite ignore the case of identifiers and types
    # CAST, not `::`: `cache_search` gives these columns to SQLite too.
    return "furnished" if has_listing_column("furnished") else "CAST(NULL AS INTEGER)"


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
