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
import unicodedata
from pathlib import Path
from typing import Any, Literal, Optional

from .duckdb_ext import load_extension
from .opendata import DVF_DB_PATH
from .store import _DEFAULT_PATH as LISTINGS_DB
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
    with, is not unfolded. The characters Unicode keeps for compatibility
    (« ﬁ », « ² », full width) are spelled out on both sides for the Latin
    script (`_COMPATIBILITY_BLOCKS`); DuckDB does not fold the other scripts
    as Python does, and no name of a commune is written in one.
    """
    # `fold` already made a plain hyphen of the one that does not break (U+2011).
    return re.sub(r"[-'’\u2010\s]+", " ", fold(name).replace("œ", "oe")).strip()


# What `\s` is to Python, for RE2: its `[:space:]` is ASCII only, `\p{Z}` adds
# the spaces of Unicode (no-break, thin…), and the last five are the controls
# Python also splits on. With the two typographic hyphens, U+2010 and U+2011.
_SEPARATORS_SQL = r"[-''’\x{2010}\x{2011}[:space:]\p{Z}\x{1c}-\x{1f}\x{85}]+"


# Where a Latin text holds characters that NFKD (`text.fold`) spells out and
# DuckDB's `strip_accents` leaves as they are: signs and ligatures of Latin,
# punctuation, superscripts, letter-like signs, full width.
_COMPATIBILITY_BLOCKS = (range(0xA0, 0x250), range(0x2000, 0x20A0), range(0x2100, 0x2190),
                         range(0xFB00, 0xFB07), range(0xFF00, 0xFF5F))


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


def _read_names(path: str) -> _Names:
    """One pass over the sales of `path`, on a connection of its own: neither
    the shared one nor the listings cache, which the MCP server's `dvf` tool
    runs without."""
    import duckdb

    name = commune_sql("commune")  # equivalent mutant: DuckDB ignores identifier case
    city = commune_sql("commune", parent=True)  # equivalent mutant: DuckDB ignores identifier case
    con = duckdb.connect(path, read_only=True)
    try:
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
    finally:
        con.close()
    names: _Names = {False: {}, True: {}}
    for parent, key, codes in rows:
        names[parent][key] = codes
    return names


def _dvf_names(path: str) -> _Names:
    """The names of the DVF file at `path`, read again when `arpent-init`
    swapped a new file in (arpent/bootstrap.py)."""
    global _names
    try:
        st = os.stat(path)
    except OSError:
        # No file, no commune: the read of the sales that follows says so.
        return {False: {}, True: {}}
    # Before reading: a swap in between is then seen at the next call.
    identity = (path, st.st_ino, st.st_mtime_ns)
    # Held while reading: a second thread waits for the names, it does not read them too.
    with _names_lock:
        if _names is None or _names[0] != identity:
            _names = (identity, _read_names(path))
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
# again once anyone, in any process, has committed to the file: `PRAGMA
# data_version` of a connection that never writes says so.
_Labels = dict[str, tuple[str, str]]  # label -> (town, the city of an arrondissement)
_watched: Optional[tuple[tuple[str, int], Any]] = None  # (file, its connection)
_labels: tuple[Optional[int], _Labels] = (None, {})  # (data_version, labels)
_labels_lock = threading.Lock()


def _label_keys(labels: list[str]) -> _Labels:
    """The two town keys (`town_sql`) of each label, on a connection of its own:
    neither the shared one, which needs a DVF file, nor the callers' `query`."""
    import duckdb

    town = town_sql("city")  # equivalent mutant: DuckDB ignores identifier case
    parent = town_sql("city", parent=True)  # equivalent mutant: DuckDB ignores identifier case
    con = duckdb.connect()
    try:
        # B608: two fixed fragments, the labels are bound.
        rows = con.execute(f"SELECT city, {town}, {parent} FROM (SELECT unnest(?) AS city)",  # nosec B608
                           [labels]).fetchall()
    finally:
        con.close()
    return {label: (key, city) for label, key, city in rows}


def town_labels() -> _Labels:
    """The two town keys of every label `listings.city` holds in the cache.

    A label's keys are computed once: `town_sql` costs some microseconds a row
    and a cache holds thousands of labels, few of them new after a scrape."""
    global _watched, _labels
    with _labels_lock:
        try:
            file = (str(LISTINGS_DB), os.stat(LISTINGS_DB).st_ino)
        except OSError:
            return {}
        if _watched is None or _watched[0] != file:
            if _watched is not None:
                _watched[1].close()
            # The open connection pins the inode: a new file cannot take it.
            uri = Path(LISTINGS_DB).resolve().as_uri() + "?mode=ro"
            _watched = (file, sqlite3.connect(uri, uri=True, check_same_thread=False))
            _labels = (None, {})
        con = _watched[1]
        # Before reading: a commit in between is then seen at the next call.
        version = con.execute("PRAGMA data_version").fetchone()[0]
        if _labels[0] != version:
            # A file nothing has written the ads to yet holds no label.
            # equivalent mutant: SQL keywords and column names are case-insensitive
            if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'listings'").fetchall():
                return {}
            # equivalent mutant: SQL keywords and column names are case-insensitive
            stored = [city for city, in con.execute(
                "SELECT DISTINCT city FROM listings WHERE city IS NOT NULL")]
            known = _labels[1]
            new = [label for label in stored if label not in known]
            if new:
                known = known | _label_keys(new)
            _labels = (version, {label: known[label] for label in stored})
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
    with _lock:
        cur = connect().execute(sql, list(params))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def close() -> None:
    """Drop the connection — for a test fixture, or after a DVF rebuild."""
    global _con, _opened
    if _con is not None:
        _con.close()
        _con = None
    _opened = None


# A column a newer build added to listings.db. The site opens the file
# read-only and never migrates it, so a query naming the column must first ask
# whether it is there. A miss is asked again after `_RECHECK_S` (the MCP server
# or the worker migrates the file while the site runs); a hit stays.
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
