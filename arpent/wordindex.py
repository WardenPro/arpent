"""The words of every ad, indexed beside listings.db.

A keyword search matches a pattern on the folded text of each ad the other
filters kept (`tools.keywords`): 20 µs an ad, five seconds for 300 000 of
them. This keeps the words of each ad in a full-text index, so that a search
reads the text of the ads the index cannot answer for, and of no other.

The answers are those of the pattern, and three things make it so.

**The same words.** The pattern is RE2's, on the text as DuckDB folds it
(`text.sql_fold_spelled`): its `\\w` is `[0-9A-Za-z_]`, so « straße » holds the
words « stra » and « e », « cœur » the word « coeur », and « a̶b » (struck
through) the word « ab ». No tokenizer of SQLite cuts a text that way. So the
index is given the words themselves (`words`), cut by what DuckDB does to each
character, and that is asked of the DuckDB this process runs (`fold_table`)
rather than copied from it. Its `signature` goes with the
index: one written under another fold is not read, and is written again.

**A file of its own.** `<listings.db>.words` holds the FTS5 table. DuckDB's
SQLite scanner opens every table of listings.db to list its columns, with an
SQLite of its own (3.38): a virtual table using anything newer makes each of
those queries fail. Beside the file, nothing of the index is in its reach. The
file is derived: deleted, it is written again.

**Never behind.** Triggers in listings.db, made of plain SQL so that any
program and any earlier build fire them, note in `word_stale` each ad whose
words changed. `drain` indexes those ads and takes them off the list. A search
asks the pattern, not the index, about the ads still on it. The two files
commit one after the other, so each `drain` leaves the same random `mark` in
both: when the marks differ (a write cut short, a file put back from a
snapshot), the index is not read, and the next `drain` starts it over.

Only what the index can hold is asked of it: see `tools.keywords.keyword_sql`.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

from . import dblock
from .text import SPELLED, sql_fold_spelled

log = logging.getLogger(__name__)

# Bumped when `words` cuts a text differently: what was indexed is then indexed again.
# 2: « œ » and « æ » are letters (« oe », « ae »), they used to cut a word in two.
LAYOUT = 2
# Stale ads indexed by one write of the store. A write holds the lock of
# listings.db for about 70 µs an ad: a third of a second at most.
BATCH = 5_000
# Above this many stale ads, their texts cost a search as much as all the texts.
MAX_STALE = 2_000
# How long a write waits for another writer of the index, and a search for a
# file being created: a search would rather read every text than wait.
_WRITE_WAIT_S = 30.0
_READ_WAIT_S = 1.0
_SIGNATURE_LENGTH = 16

# What the fold of a search leaves of each character between two letters, its
# runs of anything but `[0-9a-z_]` as one space. Kept: the characters that are
# neither a separator (« a b ») nor themselves.
# The characters the fold may change: those `strip_accents` or `lower` change,
# and those it spells out. The whole fold is run on these alone, a few thousand:
# on the 1 112 063 of Unicode, its replacements take seconds.
_MAY_CHANGE = f"""
SELECT i FROM (
    SELECT i, lower(strip_accents(chr(i::INTEGER))) AS base
    FROM range(1, 1114112) t(i) WHERE i NOT BETWEEN 55296 AND 57343)
WHERE base <> chr(i::INTEGER) OR base IN ({", ".join(f"'{c}'" for c in SPELLED)})
"""
_FOLD_SQL = f"""
SELECT i, p FROM (
    SELECT i, regexp_replace({sql_fold_spelled("'a' || chr(i::INTEGER) || 'b'")},
                             '[^0-9a-z_]+', ' ', 'g') AS p
    FROM ({_MAY_CHANGE}))
WHERE p <> 'a b' AND p <> 'a' || chr(i::INTEGER) || 'b'
"""
_WORD_CHARS = frozenset("0123456789abcdefghijklmnopqrstuvwxyz_")

# The characters the fold changes, each with what it becomes.
_CHARS_SQL = f"""
SELECT i, f FROM (
    SELECT i, {sql_fold_spelled("chr(i::INTEGER)")} AS f FROM ({_MAY_CHANGE}))
WHERE f <> chr(i::INTEGER)
"""


class _Fold(dict):
    """For `str.translate`: a character DuckDB's fold does not name separates words."""

    def __missing__(self, char: int) -> str:
        return " "


@lru_cache(maxsize=1)
def fold_table() -> tuple[_Fold, str]:
    """What this process's DuckDB makes of each character, and its signature.

    About 3 000 characters are not separators: the letters that lose an accent
    (« é », « Å ») or their capital, the ligatures written out (« œ », « Æ »),
    and the marks that vanish (combining accents, emoji variation selectors).
    0.4 s, once per process.
    """
    import duckdb

    con = duckdb.connect()
    try:
        rows = con.execute(_FOLD_SQL).fetchall()
    finally:
        con.close()
    table = _Fold({ord(c): c if c in _WORD_CHARS else " " for c in map(chr, range(128))})
    for char, folded in rows:
        # A character that changed the letter before or after it would not be
        # read one at a time: no DuckDB does it, and none is trusted to.
        if len(folded) < 2 or folded[0] != "a" or folded[-1] != "b":
            raise RuntimeError(f"DuckDB folds U+{char:04X} with its neighbours: {folded!r}")
        table[char] = folded[1:-1]
    digest = hashlib.sha256(repr((LAYOUT, sorted(rows))).encode()).hexdigest()
    return table, digest[:_SIGNATURE_LENGTH]


@lru_cache(maxsize=1)
def _char_folds() -> dict[int, str]:
    """What this process's DuckDB makes of each character it changes."""
    import duckdb

    con = duckdb.connect()
    try:
        return dict(con.execute(_CHARS_SQL).fetchall())
    finally:
        con.close()


def folded(text: str) -> str:
    """`text` as the keyword pattern reads it in DuckDB (`text.sql_fold_spelled`),
    for what Python says of an ad the pattern kept."""
    # DuckDB cuts a text that holds both a NUL and a non-ASCII character there.
    if "\x00" in text and not text.isascii():
        text = text.partition("\x00")[0]
    # As DuckDB does, what the accents left apart is composed again (« 가 »).
    return unicodedata.normalize("NFC", text.translate(_char_folds()))


def words(title: Optional[str], description: Optional[str]) -> Optional[str]:
    """The words the pattern can see in an ad, in order, one space apart.

    None when they cannot be told: DuckDB cuts a text that holds both a NUL and
    a non-ASCII character at the NUL. Such an ad is left to the pattern."""
    text = f"{title or ''} {description or ''}"
    if "\x00" in text:
        return None
    return " ".join(text.translate(fold_table()[0]).split())


def side_path(path: Path) -> Path:
    return path.with_name(path.name + ".words")


# ------------------------------------------------------------ listings.db

# `held`: 1 for an ad `words` could not read, which `drain` then leaves here
# until its text changes.
_MAIN = {
    "word_stale": """CREATE TABLE word_stale (
        id TEXT PRIMARY KEY, held INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID""",
    "word_sync": "CREATE TABLE word_sync (mark TEXT NOT NULL)",
    # DELETE then INSERT, not INSERT OR REPLACE: the conflict clause of the
    # statement that fires a trigger replaces the trigger's own.
    "word_stale_insert": """CREATE TRIGGER word_stale_insert AFTER INSERT ON listings BEGIN
        DELETE FROM word_stale WHERE id = NEW.id;
        INSERT INTO word_stale (id) VALUES (NEW.id);
    END""",
    "word_stale_update": """CREATE TRIGGER word_stale_update
    AFTER UPDATE OF id, title, description ON listings
    WHEN NEW.id IS NOT OLD.id OR NEW.title IS NOT OLD.title
      OR NEW.description IS NOT OLD.description BEGIN
        DELETE FROM word_stale WHERE id IN (OLD.id, NEW.id);
        INSERT INTO word_stale (id) VALUES (NEW.id);
        INSERT INTO word_stale (id) SELECT OLD.id WHERE OLD.id IS NOT NEW.id;
    END""",
    "word_stale_delete": """CREATE TRIGGER word_stale_delete AFTER DELETE ON listings BEGIN
        DELETE FROM word_stale WHERE id = OLD.id;
        INSERT INTO word_stale (id) VALUES (OLD.id);
    END""",
}
_TRIGGERS = tuple(name for name, sql in _MAIN.items() if sql.startswith("CREATE TRIGGER"))
_NAMES = ", ".join(f"'{name}'" for name in _MAIN)

_SIDE = """
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(
    body, content='', contentless_delete=1, tokenize="ascii tokenchars '_'");
CREATE TABLE IF NOT EXISTS docs (docid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS sync (mark TEXT NOT NULL, signature TEXT NOT NULL);
"""


def ensure(conn: sqlite3.Connection) -> None:
    """The stale list and its triggers, in the caller's transaction.

    Whatever is missing is made, and every ad is then stale: nothing says
    which words changed while a trigger was not there to note it (a file from
    before the index, a `listings` table that was rebuilt)."""
    # B608: `_NAMES` is this module's own table and trigger names.
    have = {r[0] for r in conn.execute(
        # equivalent mutant: SQL keywords and names are case-insensitive
        f"SELECT name FROM sqlite_master WHERE name IN ({_NAMES})")}  # nosec B608
    if len(have) == len(_MAIN):
        return
    for name, sql in _MAIN.items():
        if name not in have:
            conn.execute(sql)
    _all_stale(conn)


def _all_stale(conn: sqlite3.Connection) -> None:
    # equivalent mutant: SQL keywords and names are case-insensitive
    conn.execute("INSERT OR REPLACE INTO word_stale (id, held) SELECT id, 0 FROM listings")


# ------------------------------------------------------------------ writing

_unavailable: set[str] = set()


def _open_side(path: Path) -> sqlite3.Connection:
    side = sqlite3.connect(str(side_path(path)), timeout=_WRITE_WAIT_S, isolation_level=None)
    try:
        # equivalent mutant: SQL keywords and pragma values are case-insensitive
        side.execute("PRAGMA journal_mode=WAL")
        # equivalent mutant: SQL keywords and pragma values are case-insensitive
        side.execute("PRAGMA synchronous=NORMAL")
        side.executescript(_SIDE)
    except BaseException:
        side.close()
        raise
    return side


def _text(stored: Optional[bytes]) -> str:
    # equivalent mutant: codec names are case-insensitive
    return (stored or b"").decode("utf-8")


def drain(conn: sqlite3.Connection, path: Path, limit: Optional[int] = None) -> int:
    """Index up to `limit` stale ads (BATCH by default), in the caller's
    transaction on listings.db.

    Returns how many were read. Never fails the write it rides on: without
    FTS5, or with an SQLite before 3.43, the ads stay stale and every search
    reads their text, as it did before there was an index.
    """
    try:
        table_signature = fold_table()[1]
        side = _open_side(path)
    except Exception as e:  # noqa: BLE001 — no DuckDB, no FTS5, a disk that is full…
        if type(e).__name__ not in _unavailable:
            _unavailable.add(type(e).__name__)
            log.warning("word index: not written (%s: %s)", type(e).__name__, e)
        return 0
    # listings.db first, then the index: two writers in the other order would wait for each other.
    if not conn.in_transaction:
        # equivalent mutant: SQL keywords and names are case-insensitive
        conn.execute("BEGIN IMMEDIATE")
    # equivalent mutant: SQL keywords and names are case-insensitive
    conn.execute("SAVEPOINT word_index")
    try:
        # equivalent mutant: SQL keywords and names are case-insensitive
        side.execute("BEGIN IMMEDIATE")
        done = _drain(conn, side, table_signature, BATCH if limit is None else limit)
        side.execute("COMMIT")  # equivalent mutant: SQL keywords and names are case-insensitive
    except Exception as e:  # noqa: BLE001 — the ads are worth more than their index
        if side.in_transaction:
            # equivalent mutant: SQL keywords and names are case-insensitive
            side.execute("ROLLBACK")
        # equivalent mutant: SQL keywords and names are case-insensitive
        conn.execute("ROLLBACK TO word_index")
        log.warning("word index: write undone (%s: %s)", type(e).__name__, e)
        done = 0
    finally:
        # equivalent mutant: SQL keywords and names are case-insensitive
        conn.execute("RELEASE word_index")
        side.close()
    return done


def _drain(conn: sqlite3.Connection, side: sqlite3.Connection, signature: str, limit: int) -> int:
    # equivalent mutant: SQL keywords and names are case-insensitive
    here = conn.execute("SELECT mark FROM word_sync").fetchone()
    # equivalent mutant: SQL keywords and names are case-insensitive
    there = side.execute("SELECT mark, signature FROM sync").fetchone()
    agree = here is not None and there is not None and (here[0], signature) == tuple(there)
    if not agree:
        # The two files do not tell the same story, or tell it in another fold.
        # equivalent mutant: SQL keywords, names and FTS5 commands are case-insensitive
        side.execute("INSERT INTO words (words) VALUES ('delete-all')")
        # equivalent mutant: SQL keywords and names are case-insensitive
        side.execute("DELETE FROM docs")
        _all_stale(conn)
    stale = [r[0] for r in conn.execute(
        # equivalent mutant: SQL keywords and names are case-insensitive
        "SELECT id FROM word_stale WHERE held = 0 LIMIT ?", (limit,))]
    if agree and not stale:
        return 0
    for listing_id in stale:
        _index(conn, side, listing_id)
    # equivalent mutant: a mark of any length is one no earlier write left
    mark = secrets.token_hex(8)
    # equivalent mutant: SQL keywords and names are case-insensitive
    side.execute("DELETE FROM sync")
    # equivalent mutant: SQL keywords and names are case-insensitive
    side.execute("INSERT INTO sync (mark, signature) VALUES (?, ?)", (mark, signature))
    # equivalent mutant: SQL keywords and names are case-insensitive
    conn.execute("DELETE FROM word_sync")
    # equivalent mutant: SQL keywords and names are case-insensitive
    conn.execute("INSERT INTO word_sync (mark) VALUES (?)", (mark,))
    return len(stale)


def _index(conn: sqlite3.Connection, side: sqlite3.Connection, listing_id: str) -> None:
    # As bytes: a text another program stored badly must not stop the others.
    row = conn.execute(
        # equivalent mutant: SQL keywords and names are case-insensitive
        "SELECT CAST(title AS BLOB), CAST(description AS BLOB) FROM listings WHERE id = ?",
        (listing_id,)).fetchone()
    # equivalent mutant: SQL keywords and names are case-insensitive
    doc = side.execute("SELECT docid FROM docs WHERE id = ?", (listing_id,)).fetchone()
    if doc:
        # equivalent mutant: SQL keywords and names are case-insensitive
        side.execute("DELETE FROM words WHERE rowid = ?", doc)
    body = None
    if row is not None:
        try:
            body = words(_text(row[0]), _text(row[1]))
        except UnicodeDecodeError:
            pass
    if body is None:
        if doc:
            # equivalent mutant: SQL keywords and names are case-insensitive
            side.execute("DELETE FROM docs WHERE docid = ?", doc)
        if row is None:  # the ad is gone
            # equivalent mutant: SQL keywords and names are case-insensitive
            conn.execute("DELETE FROM word_stale WHERE id = ?", (listing_id,))
        else:
            # equivalent mutant: SQL keywords and names are case-insensitive
            conn.execute("UPDATE word_stale SET held = 1 WHERE id = ?", (listing_id,))
        return
    docid = doc[0] if doc else side.execute(
        # equivalent mutant: SQL keywords and names are case-insensitive
        "INSERT INTO docs (id) VALUES (?)", (listing_id,)).lastrowid
    # equivalent mutant: SQL keywords and names are case-insensitive
    side.execute("INSERT INTO words (rowid, body) VALUES (?, ?)", (docid, body))
    # equivalent mutant: SQL keywords and names are case-insensitive
    conn.execute("DELETE FROM word_stale WHERE id = ?", (listing_id,))


# ------------------------------------------------------------------ reading

def _read_only(path: Path) -> sqlite3.Connection:
    # mode=ro: a search never takes a write lock on either file.
    con = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro",
        # equivalent mutant: it only says whether sqlite3 adds a BEGIN before a
        # write; this connection writes nothing and begins its own transaction
        isolation_level=None,
        uri=True, timeout=_READ_WAIT_S)
    con.execute("BEGIN")  # equivalent mutant: SQL keywords are case-insensitive
    return con


def lookup(path: Path, match: str) -> Optional[tuple[list[str], list[str]]]:
    """The ads whose indexed words answer the FTS5 query `match`, and the ads
    the index cannot answer for (stale, or held): their text must be read.

    None when there is no index to trust: none written yet, one written under
    another fold, the two files out of step, or too many stale ads.
    """
    try:
        with dblock.using(dblock.PYTHON):  # `path` is listings.db
            main = _read_only(path)
            try:
                # B608: `_NAMES` is this module's own table and trigger names.
                triggers = main.execute(
                    # equivalent mutant: SQL keywords and names are case-insensitive
                    "SELECT count(*) FROM sqlite_master "  # nosec B608
                    f"WHERE type = 'trigger' AND name IN ({_NAMES})").fetchone()[0]
                # equivalent mutant: SQL keywords and names are case-insensitive
                mark = main.execute("SELECT mark FROM word_sync").fetchone()
                # One more than what is read, to tell that there are more.
                stale = [r[0] for r in main.execute(
                    # equivalent mutant: SQL keywords and names are case-insensitive
                    "SELECT id FROM word_stale LIMIT ?",
                    # equivalent mutant: any limit above MAX_STALE tells that there are more
                    (MAX_STALE + 1,))]
            finally:
                main.close()
        if triggers != len(_TRIGGERS) or mark is None or len(stale) > MAX_STALE:
            return None
        side = _read_only(side_path(path))
        try:
            # equivalent mutant: SQL keywords and names are case-insensitive
            synced = side.execute("SELECT mark, signature FROM sync").fetchone()
            if synced != (mark[0], fold_table()[1]):
                return None
            found = [r[0] for r in side.execute(
                # equivalent mutant: SQL keywords and names are case-insensitive
                "SELECT d.id FROM words JOIN docs d ON d.docid = words.rowid "
                # equivalent mutant: SQL keywords and names are case-insensitive
                "WHERE words MATCH ?", (match,))]
        finally:
            side.close()
    except Exception as e:  # noqa: BLE001 — no index, or one that cannot be read: the pattern answers
        log.debug("word index: not read (%s: %s)", type(e).__name__, e)
        return None
    unsure = set(stale)
    return [i for i in found if i not in unsure], stale
