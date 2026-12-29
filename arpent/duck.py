"""The joined read model: DVF sales and the listings cache, one query engine.

Two datasets answer almost every question this project asks — notarial sales
(DuckDB) and the ads we scraped (SQLite) — and the interesting questions need
both at once: "these ads, priced against the sales around them", "the rent this
neighbourhood asks against what it sells for". DuckDB `ATTACH`es the SQLite
file, so those stay one query instead of two round-trips joined in Python.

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
from pathlib import Path
from typing import Any, Literal, Optional

from .duckdb_ext import load_extension
from .hedonic import car_fold
from .opendata import DVF_DB_PATH
from .store import _DEFAULT_PATH as LISTINGS_DB, reading
from .text import fold

log = logging.getLogger(__name__)

_con: Any = None
# The connection this module opened, and the identity of the file it reads.
_opened: tuple[Any, Any] | None = None
_lock = threading.Lock()


def _identity() -> Any:
    try:
        st = os.stat(DVF_DB_PATH)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns


def connect() -> Any:
    """The shared read-only connection, opened on first use, and again when
    `arpent-init` swapped a new file in (arpent/bootstrap.py): the old one
    would go on reading the replaced data, kept on disk for it alone.

    ponytail: one connection serialised by `_lock`. Queries measured at
    7-30 ms and this serves a single local user; switch to `con.cursor()` per
    request if it ever fronts more than one browser.
    """
    global _con, _opened
    if _opened is not None and _opened[0] is _con and _identity() != _opened[1]:
        close()
    if _con is None:
        import duckdb

        # Before opening: a swap in between is then seen at the next query.
        opened = _identity()
        con = duckdb.connect(DVF_DB_PATH, read_only=True)
        # LOAD-then-INSTALL: a machine that already has the extensions opens
        # the map with no network round trip, and one that has neither the
        # extension nor a way to fetch it says so instead of dying on a bare
        # HTTP 403 (see duckdb_ext).
        load_extension(con, "h3", community=True)
        load_extension(con, "sqlite")
        # READ_ONLY so a read can never take a write lock away from the MCP
        # server while it is caching a scrape.
        # ATTACH does not accept a bound parameter. Escape the SQL literal: the
        # path is configurable and may contain an apostrophe (or SQL syntax).
        path_literal = str(LISTINGS_DB).replace("'", "''")
        con.execute(f"ATTACH '{path_literal}' AS lbc (TYPE sqlite, READ_ONLY)")
        _con, _opened = con, (con, opened)
    return _con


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
    with _lock:
        cur = connect().execute(sql, list(params))
        cols = [d[0] for d in cur.description]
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
    for (column, match), keys in zip(matches.items(), spellings(*matches), strict=True):
        raws = [raw for raw, key in keys.items() if match(key)]
        # equivalent mutant: SQL keywords are case-insensitive
        conditions.append(f"{column} IN ({','.join('?' * len(raws))})" if raws else "FALSE")
        params += raws
    return " AND ".join(conditions), params


def close() -> None:
    """Drop the connection — for a test fixture, or after a DVF rebuild."""
    global _con, _opened
    if _con is not None:
        _con.close()
        _con = None
    _opened = None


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
