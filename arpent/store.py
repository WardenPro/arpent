"""Local SQLite cache for scraped listings.

Two purposes:
1. Build LARGE historical cohorts for `detect_underpriced_*` so the
   median converges to a real market price (not a 30-listing snapshot).
2. Track price changes per listing → flag motivated sellers (price
   dropped X% since first seen).

NOT a substitute for live fetches — every detection call still pulls
fresh listings; the DB only AUGMENTS the cohort.

Schema is idempotent (CREATE IF NOT EXISTS). WAL mode for read-heavy
workload + occasional writes from the refresh job. sqlite3 is sync;
callers running under asyncio should wrap calls with `asyncio.to_thread`.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from . import dblock, paths, wordindex
from .filters import furnished_from_text, site_furnished
from .hedonic import car_fold
from .schemas import Listing
from .scoring import SALE_RULES, sale_mark
from .text import fold

_log = logging.getLogger(__name__)

_DEFAULT_PATH = Path(
    os.path.expanduser(os.getenv("ARPENT_CACHE_DB", str(paths.data_home() / "listings.db")))
)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    site TEXT NOT NULL,
    kind TEXT,

    -- Vehicle
    brand TEXT, model TEXT, year INTEGER, mileage_km INTEGER,
    fuel TEXT, gearbox TEXT, vehicle_type TEXT,

    -- Real estate
    property_type TEXT, surface REAL, rooms INTEGER, bedrooms INTEGER,
    dpe TEXT, ges TEXT,

    -- Common
    price REAL,
    seller_kind TEXT,
    title TEXT, url TEXT,

    -- Geo
    lat REAL, lng REAL,
    zipcode TEXT, city TEXT,
    department TEXT,
    region TEXT,
    insee_code TEXT,

    -- Lifecycle
    first_seen_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    removed_at INTEGER,
    -- When the site says the ad was first published (v8), unix seconds. Older
    -- than first_seen_at for an ad already online when we first read it, so
    -- the time on market (`days_online`) starts here when it is known.
    posted_at INTEGER,
    -- The photo check (v8, liveness.py). `check_status` is what the last check
    -- saw: present | missing | unknown. `gone_votes` counts checks in a row that
    -- found every photo gone, `gone_since` is the first of them. A sighting by
    -- a search resets all three: the ad is online, whatever the photos said.
    -- `no_photo` is an ad taken off the site because it has no photo to check.
    checked_at INTEGER,
    check_status TEXT,
    gone_votes INTEGER NOT NULL DEFAULT 0,
    gone_since INTEGER,

    -- Ad body. Replaces the former `raw_json` blob, which nothing ever read
    -- while accounting for 70% of the file. The description does have a
    -- consumer: scoring.text_penalties matches viager / travaux / épave
    -- wording on it, so a cached listing can be re-scored without refetching.
    description TEXT,

    -- Photo URLs, a JSON array (v5). The web explorer's cards are a photo
    -- mosaic; `Listing.images` was parsed on every scrape and then dropped.
    images TEXT,

    -- Straight-line distances (metres) to the nearest train station and
    -- schools, from the DVF file's reference (v7, see proximity.py). NULL
    -- until computed, and beyond proximity.MAX_M.
    station_m INTEGER, station_name TEXT,
    ecole_m INTEGER, maternelle_m INTEGER, elementaire_m INTEGER,
    college_m INTEGER, lycee_m INTEGER,
    proximity_at INTEGER,

    -- Furnished (v9): 1 yes, 0 no, NULL the ad does not say. NULL is not 0.
    furnished INTEGER,
    -- 1 when the site's own field said it, NULL when it was read in the text,
    -- which must not replace it. Internal: no answer shows it.
    furnished_from_site INTEGER,
    -- What the words of a sale say of its price (v10, see scoring.sale_mark):
    -- NULL until read, and again when the words change (trigger sale_reworded).
    sale_read TEXT,
    -- Whose words `description` holds (v11): 1 the ad's own page, the whole text;
    -- 0 a page of results, often its first lines only; NULL, written before v11.
    full_text INTEGER
);

CREATE INDEX IF NOT EXISTS idx_car
    ON listings(kind, brand, model, year, mileage_km);
CREATE INDEX IF NOT EXISTS idx_car_dept
    ON listings(kind, department, brand, model);
CREATE INDEX IF NOT EXISTS idx_immo_zip
    ON listings(kind, property_type, zipcode, surface);
CREATE INDEX IF NOT EXISTS idx_immo_dept
    ON listings(kind, property_type, department, surface);
CREATE INDEX IF NOT EXISTS idx_lifecycle
    ON listings(last_seen_at, removed_at);

-- One row per *price level* a listing has worn, not one per observation.
-- `observed_at` is when we first saw that price, `last_observed_at` the last
-- time it was still displayed. That pair is what makes a cut datable: the
-- seller moved somewhere between the old price's last_observed_at and the new
-- price's observed_at, and the width of that gap is our own blind spot, not
-- the seller's hesitation. Storing only the change instants (as this table did
-- before) made the two indistinguishable.
--
-- Both columns are unix SECONDS, like listings.first_seen_at. Earlier builds
-- wrote time.time_ns() here; _migrate converts those.
CREATE TABLE IF NOT EXISTS price_history (
    listing_id TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    price REAL NOT NULL,
    last_observed_at INTEGER,
    PRIMARY KEY (listing_id, observed_at, price)
);
CREATE INDEX IF NOT EXISTS idx_price_history_listing
    ON price_history(listing_id, observed_at);

-- Durable tier of the response cache (see cache.py). The in-memory TTL
-- cache dies with the process, and an MCP server is restarted on every
-- client session — so without this every restart re-pays BrightData for
-- searches it already fetched minutes ago.
CREATE TABLE IF NOT EXISTS kv_cache (
    key TEXT PRIMARY KEY,
    expires_at REAL NOT NULL,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kv_expires ON kv_cache(expires_at);

-- BrightData usage, accumulated per UTC day (see budget.py). Counting in
-- memory only made the ceiling meaningless: an MCP server restarts on every
-- client session, so the counter reset several times an hour and could never
-- cap a day's spend.
CREATE TABLE IF NOT EXISTS spend (
    day               TEXT PRIMARY KEY,   -- YYYY-MM-DD, UTC
    unlocker_requests INTEGER NOT NULL DEFAULT 0,
    proxy_bytes       INTEGER NOT NULL DEFAULT 0,
    updated_at        INTEGER NOT NULL
);

-- One row per area a live search or a sweep has read (v6, see freshness.py).
-- A search the cache already answers for the same area, with filters at least
-- as narrow and a sweep younger than the freshness window, is not scraped
-- again: two users asking for Metz the same week pay for one search.
-- `scope` is the JSON of the non-location filters, `query` the folded free
-- text ('' for none): both are part of the key, because a sweep for houses
-- under 300 k€ says nothing about flats.
CREATE TABLE IF NOT EXISTS area_sweeps (
    site       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    area_kind  TEXT NOT NULL,          -- department | zipcode | city | near
    area_value TEXT NOT NULL,
    scope      TEXT NOT NULL,
    query      TEXT NOT NULL DEFAULT '',
    swept_at   REAL NOT NULL,          -- unix seconds, sub-second: see sweeps_since
    total      INTEGER,                -- what the site announced
    scanned    INTEGER,                -- distinct ads actually read
    complete   INTEGER NOT NULL DEFAULT 0,
    source     TEXT NOT NULL,          -- search | indexer
    -- The last complete reading, kept when a partial one replaces the row (v12,
    -- see coverage.py): its time, what the site announced, the ads read.
    full_at      REAL,
    full_total   INTEGER,
    full_scanned INTEGER,
    PRIMARY KEY (site, kind, area_kind, area_value, scope, query)
);
CREATE INDEX IF NOT EXISTS idx_area_sweeps_recent ON area_sweeps(site, kind, swept_at);

-- One live search per area at a time, across processes: the MCP server is
-- replicable, and two replicas each holding an in-memory lock would still
-- scrape the same city twice. A lease that outlives its owner (a killed
-- process) simply expires.
CREATE TABLE IF NOT EXISTS search_leases (
    key        TEXT PRIMARY KEY,
    owner      TEXT NOT NULL,
    expires_at REAL NOT NULL
);
"""

# Views live apart from _SCHEMA and are dropped before each create: a view is
# pure metadata, so recreating it costs nothing, whereas `CREATE VIEW IF NOT
# EXISTS` would keep an outdated definition forever the day this SQL changes —
# silently, with every query still succeeding against the stale shape.
_VIEWS = """
DROP VIEW IF EXISTS price_cuts;

-- Consecutive price levels, paired. Deliberately a view and not a table: a cut
-- IS two adjacent price_history rows, so materialising it would create a second
-- source of truth that can drift from the first. Queryable exactly like a
-- table, and never stale.
--
-- Sign convention: cut_abs and cut_pct are positive for a price DROP. A seller
-- who re-lists higher yields negative values rather than being filtered out —
-- a raise is a signal too, and silently dropping it would make "no cut" and
-- "went up" read the same.
CREATE VIEW price_cuts AS
SELECT
    listing_id,
    prev_price                                              AS old_price,
    price                                                   AS new_price,
    prev_price - price                                      AS cut_abs,
    ROUND((prev_price - price) * 100.0 / prev_price, 2)     AS cut_pct,
    prev_first                                              AS old_price_first_seen_at,
    prev_last                                               AS old_price_last_seen_at,
    observed_at                                             AS new_price_first_seen_at,
    -- How long the old price stood, as far as we actually watched it.
    ROUND((prev_last - prev_first) / 86400.0, 1)            AS days_at_old_price,
    -- Width of the window the cut happened inside. Large means our sweep was
    -- away, not that the seller hesitated. Reporting the cut date without this
    -- would pass our sampling gap off as knowledge.
    ROUND((observed_at - prev_last) / 86400.0, 1)           AS bracket_days
FROM (
    SELECT
        listing_id, observed_at, price, rowid,
        LAG(price) OVER w       AS prev_price,
        LAG(observed_at) OVER w AS prev_first,
        LAG(COALESCE(last_observed_at, observed_at)) OVER w AS prev_last
    FROM price_history
    -- rowid breaks the tie: two levels can share a second (a sweep that
    -- refetches a listing whose price just moved), and an ambiguous order
    -- would pair the wrong prices. rowid is insertion order by definition.
    WINDOW w AS (PARTITION BY listing_id ORDER BY observed_at, rowid)
)
WHERE prev_price IS NOT NULL AND price <> prev_price;

-- Whoever rewrites an ad, an older build included, leaves it to be read again.
-- Not dropped first: words written meanwhile would keep the old answer. A new
-- definition needs a new name.
CREATE TRIGGER IF NOT EXISTS sale_reworded AFTER UPDATE OF title, description ON listings
WHEN NEW.title IS NOT OLD.title OR NEW.description IS NOT OLD.description
BEGIN
    UPDATE listings SET sale_read = NULL WHERE id = NEW.id;
END;
"""

# Bumped whenever _SCHEMA changes in a way a previous build would not have.
# Recorded in SQLite's own `user_version` header field so a future migration
# can tell which shape it is looking at without inspecting every table.
# v4: price_history.last_observed_at + unix-seconds timestamps + price_cuts view.
# v6: area_sweeps + search_leases (freshness of an area, one live search per area).
# v7: distances to the nearest station and schools (proximity.py).
# v8: posted_at, and the photo check's columns (liveness.py).
# v9: furnished, read once from the text of the ads already stored.
# v10: sale_read, whether the text of a sale says its price compares with no other.
# v11: full_text, whether the description is the whole one of the ad's own page.
# v12: the last complete reading of an area, which a partial one used to erase.
# v13: word_stale and its triggers, the ads whose words the index has yet to read (wordindex.py).
SCHEMA_VERSION = 13


def _ensure_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def department_from_zipcode(zipcode: Optional[str]) -> Optional[str]:
    """French postal code → INSEE department code.

    "75001" → "75", "20137" → "2A" / "20200"+ → "2B" (Corsica heuristic),
    "97400" → "974" (DOM). Returns None when the input is empty or not
    obviously a French zipcode.
    """
    if not zipcode:
        return None
    z = str(zipcode).strip()
    if len(z) < 2 or not z[:2].isdigit():
        return None
    if z.startswith("20"):
        try:
            n = int(z[:5]) if len(z) >= 5 and z[:5].isdigit() else int((z + "00000")[:5])
            return "2A" if n < 20200 else "2B"
        except ValueError:
            return "2A"
    if z.startswith(("97", "98")) and len(z) >= 3:
        return z[:3]
    return z[:2]


# Paths whose schema this process has already applied. The DDL is
# idempotent, but running 6 CREATE statements on every single query (and
# `detect_underpriced` issues one per scored listing) is pure overhead.
_initialized: set[str] = set()


_V8_COLUMNS = {
    "posted_at": "INTEGER",
    "checked_at": "INTEGER",
    "check_status": "TEXT",
    "gone_votes": "INTEGER NOT NULL DEFAULT 0",
    "gone_since": "INTEGER",
}


def _add_furnished(conn: sqlite3.Connection) -> None:
    """v9: the column, filled from the words of the ads already stored.

    Both in the one transaction of `_connect`, because the column being there is
    what says the text was read: a file left with an empty column would never be filled.
    """
    # equivalent mutant: SQL keywords and column names are case-insensitive
    conn.execute("ALTER TABLE listings ADD COLUMN furnished INTEGER")
    read = [
        # equivalent mutant: sqlite3.Row finds a column whatever its case
        (furnished_from_text(r["title"], r["description"], for_sale=r["kind"] == "for_sale"), r["id"])
        # equivalent mutant: SQL keywords and column names are case-insensitive
        for r in conn.execute("SELECT id, kind, title, description FROM listings "
                              # equivalent mutant: SQL keywords and column names are case-insensitive
                              "WHERE kind IS NULL OR kind <> 'car'")
    ]
    # equivalent mutant: SQL keywords and column names are case-insensitive
    conn.executemany("UPDATE listings SET furnished=? WHERE id=?",
                     # equivalent mutant: writing NULL where the new column holds NULL changes nothing
                     [r for r in read if r[0] is not None])


def _read_sales(conn: sqlite3.Connection, ids: Optional[Iterable[str]] = None) -> int:
    """Read the words of the sales not read yet, or read with other rules: all of them,
    or those of `ids`; returns how many. Until then a sale compares with no other
    (`duck.comparable_sql`): its price is in no median."""
    # equivalent mutant: SQL keywords and column names are case-insensitive
    unread = ("SELECT id, title, description FROM listings WHERE kind = 'for_sale' "
              # equivalent mutant: SQL keywords and column names are case-insensitive
              "AND coalesce(substr(sale_read, 1, 8), '') <> ?")
    rows = (conn.execute(unread, (SALE_RULES,)) if ids is None else
            (r for i in ids for r in conn.execute(f"{unread} AND id = ?", (SALE_RULES, i))))
    marks = [(sale_mark(title, description), i) for i, title, description in rows]
    # equivalent mutant: SQL keywords and column names are case-insensitive
    conn.executemany("UPDATE listings SET sale_read = ? WHERE id = ?", marks)
    return len(marks)


def read_sales(*, path: Optional[Path] = None) -> int:
    """Read the sales no write read (`_read_sales`): words changed by a program that
    does not read them, an older build still running during a deployment say."""
    # Locked before the words are read: changed between that and the mark, they
    # would keep the mark of the old ones.
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        return _read_sales(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an existing file up to SCHEMA_VERSION.

    `CREATE TABLE IF NOT EXISTS` cannot add a column to a table that already
    exists, so a database written by an earlier build keeps its old shape
    until this runs. Each step is guarded and idempotent — the version stamp
    is a hint, not a contract, because early builds never wrote one. All of it
    in the caller's transaction: a migration cut short leaves the file as it was.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(listings)")}
    if not cols:
        return  # fresh file, _SCHEMA already applied

    if "description" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN description TEXT")
        cols.add("description")

    # v5: photos. Rows cached before it stay NULL until their next sighting —
    # a search page carries the photo URLs, so a refresh pass fills them for
    # free; the UI shows a placeholder meanwhile.
    if "images" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN images TEXT")
        cols.add("images")

    # v7: distances to the nearest station and schools. NULL until the next
    # write of the ad, or `python -m arpent.proximity` for the whole cache.
    from .proximity import COLUMN_TYPES

    for col, sql_type in COLUMN_TYPES.items():
        if col not in cols:
            # Both from proximity's own constants, never caller input.
            conn.execute(f"ALTER TABLE listings ADD COLUMN {col} {sql_type}")
            cols.add(col)

    # v8: the publication date and the photo check (liveness.py). Every
    # column NULL / 0 until the ad is next seen or checked.
    for col, sql_type in _V8_COLUMNS.items():
        if col not in cols:
            # From `_V8_COLUMNS`, never caller input. Nothing below reads
            # these columns from `cols`.
            conn.execute(f"ALTER TABLE listings ADD COLUMN {col} {sql_type}")

    # v11: NULL on the ads already stored, whose words nobody can place.
    if "full_text" not in cols:
        conn.execute("ALTER TABLE listings ADD COLUMN full_text INTEGER")

    # v12: what the rows already there still say of a complete reading.
    if "full_at" not in {r["name"] for r in conn.execute("PRAGMA table_info(area_sweeps)")}:
        for column in ("full_at REAL", "full_total INTEGER", "full_scanned INTEGER"):
            conn.execute(f"ALTER TABLE area_sweeps ADD COLUMN {column}")
        conn.execute("UPDATE area_sweeps SET full_at = swept_at, full_total = total, "
                     "full_scanned = scanned WHERE complete")

    # v3 replaced the write-only `raw_json` blob with `description`. Recover
    # the descriptions already captured inside those blobs before dropping
    # the column — they cannot be re-scraped for delisted ads.
    if "raw_json" in cols:
        recovered = 0
        for row in conn.execute(
            "SELECT id, raw_json FROM listings "
            "WHERE description IS NULL AND raw_json IS NOT NULL"
        ).fetchall():
            try:
                desc = (json.loads(row["raw_json"]) or {}).get("description")
            except (ValueError, TypeError):
                continue
            if desc:
                conn.execute(
                    "UPDATE listings SET description=? WHERE id=?", (desc, row["id"])
                )
                recovered += 1
        try:
            conn.execute("ALTER TABLE listings DROP COLUMN raw_json")
        except sqlite3.OperationalError as e:
            # SQLite < 3.35 has no DROP COLUMN. Leaving the column costs disk,
            # nothing else — writes stopped targeting it.
            _log.warning("could not drop legacy raw_json column: %s", e)
        _log.info("migrated listings cache to v%d (%d descriptions recovered)",
                  SCHEMA_VERSION, recovered)

    # After v3: the recovered descriptions are part of what it reads.
    if "furnished" not in cols:
        _add_furnished(conn)
    # NULL for what the migration read: words, not the site's field.
    if "furnished_from_site" not in cols:
        # equivalent mutant: SQL keywords and column names are case-insensitive
        conn.execute("ALTER TABLE listings ADD COLUMN furnished_from_site INTEGER")
    if "sale_read" not in cols:
        # equivalent mutant: SQL keywords and column names are case-insensitive
        conn.execute("ALTER TABLE listings ADD COLUMN sale_read TEXT")
    # Not only with the column: the rules change with the code.
    _read_sales(conn)

    _migrate_price_history(conn)


# Any unix timestamp in seconds stays below this until the year 33658, and
# time.time_ns() has been above it since 1970. So the two are told apart by
# magnitude with no ambiguity and no version stamp to trust.
_NS_THRESHOLD = 1_000_000_000_000


def _migrate_price_history(conn: sqlite3.Connection) -> None:
    """Give every price level an end date, and put the clock in seconds.

    Two fixes, both invisible to callers but both load-bearing:

    * `last_observed_at` did not exist, so a price level had a start and no
      end. Backfilled to `observed_at` — the honest value, meaning "we know it
      was live then and have no later sighting", not "it ended immediately".
    * timestamps were written with time.time_ns() while every other table in
      this file uses seconds. Comparing the two silently yields nonsense (a
      `datetime('now')` against nanoseconds matches nothing at all), so they
      are converted in place.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(price_history)")}
    if not cols:
        return  # fresh file, _SCHEMA already applied

    if "last_observed_at" not in cols:
        conn.execute("ALTER TABLE price_history ADD COLUMN last_observed_at INTEGER")
    # Unconditional, not just after the ALTER: a NULL end date can also reach
    # here from a v3 row the ALTER already covered on an earlier run, and the
    # view would then read the level as ending the instant it began.
    conn.execute(
        "UPDATE price_history SET last_observed_at=observed_at "
        "WHERE last_observed_at IS NULL"
    )

    ns = conn.execute(
        "SELECT COUNT(*) c FROM price_history WHERE observed_at > ?", (_NS_THRESHOLD,)
    ).fetchone()["c"]
    if ns:
        # observed_at is part of the primary key, so an in-place rewrite could
        # in principle collide. It cannot here: a row is only written when the
        # price *changes*, so two rows sharing one listing_id and one price
        # inside the same second would need two upserts in that second with a
        # round trip between them. The guard is the WHERE clause — already-
        # converted rows are below the threshold and left alone, which also
        # makes this safe to run twice.
        conn.execute("""
            UPDATE price_history
               SET observed_at = observed_at / 1000000000,
                   last_observed_at = CASE
                       WHEN last_observed_at > ? THEN last_observed_at / 1000000000
                       ELSE last_observed_at END
             WHERE observed_at > ?
        """, (_NS_THRESHOLD, _NS_THRESHOLD))
        _log.info("price_history: %d timestamps converted from ns to seconds", ns)


@lru_cache(maxsize=4096)
def town_key(name: Optional[str]) -> str:
    """`duck.town_key`, the town of an ad or of a search (« Saint-Étienne 42000
    Centre » and « st etienne » alike), kept per label: an area read asks it
    for every ad of a site. Also the SQL function `town_key` of every
    connection, so that no column and no schema version stores the key.
    """
    # Lazy: duck imports this module.
    from .duck import town_key as key

    return key(name)


# How long for a lock another program holds on the file, and the longest pause between
# two tries for it.
_BUSY_WAIT_S = 30.0
_LONGEST_PAUSE_S = 0.1
_clock, _sleep = time.monotonic, time.sleep


def _open(path: Path, write: bool) -> sqlite3.Connection:
    """One try at opening the file, which waits for no other program: it raises
    "database is locked" when one holds a lock it needs. With `write`, the
    connection comes with the write lock taken."""
    existed = path.is_file() and path.stat().st_size > 0
    conn = sqlite3.connect(str(path), timeout=0)
    try:
        conn.row_factory = sqlite3.Row
        # SQLite's own UPPER/LOWER are ASCII-only, so 'CITROËN' and 'citroen' stay
        # different strings however you case them. `fold` is the same normal form
        # the Python matcher uses (see text.fold), which keeps a cohort query and
        # a post-fetch filter agreeing on what "Citroen" or "electrique" means.
        # equivalent mutant: SQL function names are case-insensitive
        conn.create_function("fold", 1, fold, deterministic=True)
        # equivalent mutant: SQL function names are case-insensitive
        conn.create_function("town_key", 1, town_key, deterministic=True)
        # equivalent mutant: SQL function names are case-insensitive
        conn.create_function("car_fold", 1, car_fold, deterministic=True)  # a brand, a model
        # Of two programs creating the file at once, SQLite refuses one without waiting. The
        # mode is the file's, so the other one sets it for both, or else the next opening.
        with suppress(sqlite3.OperationalError):
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        key = str(path)
        # `not exists` covers the file being deleted under a long-running
        # server: sqlite recreates it empty, and skipping the DDL would then
        # fail every query with "no such table".
        if key not in _initialized or not existed:
            # One at a time: the API, the MCP server and the worker start together on this
            # file, and each would add the column or the view another has just added. The
            # lock is taken before the first read: SQLite does not wait for it after one.
            # equivalent mutant: SQL keywords and column names are case-insensitive
            conn.executescript(f"BEGIN IMMEDIATE;{_SCHEMA}")
            if existed:
                _migrate(conn)
            # After _migrate: an ad stale here has every column the index reads.
            wordindex.ensure(conn)
            # After _migrate: the view reads last_observed_at, which the
            # migration may have just added. Creating it first would work
            # (SQLite resolves view bodies lazily) but would leave a window
            # where a concurrent reader sees a view over a missing column.
            # `executescript` commits the migration, hence a second transaction.
            # PRAGMA does not accept a bound parameter; the value is our own
            # module constant, never caller input.
            conn.executescript(
                # equivalent mutant: SQL keywords and column names are case-insensitive
                f"BEGIN IMMEDIATE;{_VIEWS}PRAGMA user_version = {int(SCHEMA_VERSION)};COMMIT;")
            _initialized.add(key)
        if write:
            # equivalent mutant: SQL keywords are case-insensitive
            conn.execute("BEGIN IMMEDIATE")
        # What is still to wait for (a WAL being recovered) is waited for in SQLite.
        conn.execute(f"PRAGMA busy_timeout={int(_BUSY_WAIT_S * 1000)}")
    except BaseException:
        conn.close()  # rolls back what was not committed
        raise
    return conn


def _open_held(path: Path, write: bool) -> tuple[sqlite3.Connection, int]:
    """`_open`, tried until it goes through, with the `sqlite3` side of the file held
    (dblock) and what releases it.

    Another program's lock is waited for with the side given back and the file
    closed: waiting in SQLite would keep this process's map from being read all
    that time (dblock.py).
    """
    deadline = _clock() + _BUSY_WAIT_S
    pause = 0.001
    while True:
        side = dblock.acquire(dblock.PYTHON)
        try:
            return _open(path, write), side
        except BaseException as e:
            dblock.release(dblock.PYTHON, side)
            # equivalent mutant: for what has no code, 0 and 1 both say it is not busy
            busy = getattr(e, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY
            if not busy or _clock() >= deadline:
                raise
        _sleep(pause)
        pause = min(2 * pause, _LONGEST_PAUSE_S)


@contextmanager
def _connect(path: Path = _DEFAULT_PATH, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    """The file, created and migrated if need be; committed on the way out.

    Whoever writes says `write`: the write lock is then taken on the way in, where
    waiting for another program holds nothing up (`_open_held`). Without it, the
    first write statement waits inside SQLite and the map of this process with it.
    """
    _ensure_dir(path)
    conn, side = _open_held(path, write)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
        dblock.release(dblock.PYTHON, side)


# How long a reader waits for a file being created or checkpointed. In WAL, a
# writer in the middle of a transaction does not make it wait at all.
_READ_WAIT_S = 5.0


@dblock.python_side
@contextmanager
def reading(path: Path = _DEFAULT_PATH) -> Iterator[sqlite3.Connection]:
    """The file as it is, for a query that only reads columns every version has.

    Unlike `_connect`, this neither creates nor migrates the file and can take
    no write lock on it: what a page of the site asks on every display must
    not wait for the worker's transaction, nor be the one that migrates.
    Raises sqlite3.OperationalError when the file is not there.
    """
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True,
                           timeout=_READ_WAIT_S)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _listing_to_row(l: Listing, extra: dict[str, Any]) -> dict:
    now = int(time.time())
    loc = l.location
    zipcode = (loc.zipcode if loc else None) or None
    # Zipcode first, caller second. The caller's `department` is the scope it
    # SEARCHED, not where the property is: a dept-74 sweep returns ads whose
    # `near` circle spills into the Ain, and leboncoin's own index answers a
    # city query with neighbouring towns. With the old precedence those rows
    # were filed under the searched department, which put Boulogne-sur-Mer
    # (62200) and Descartes (37160) in a query for Haute-Savoie. The zipcode
    # belongs to the listing; keep the caller's value only as a fallback for
    # ads that carry no postal code at all.
    dept = department_from_zipcode(zipcode) or _normalize_dept(extra.get("department"))
    price = float(l.price.amount) if l.price and l.price.amount is not None else None

    row = {
        "id": l.id,
        "site": l.site,
        "kind": extra.get("kind"),
        "price": price,
        "seller_kind": (l.seller.kind if l.seller else None),
        "title": l.title,
        "url": l.url,
        "lat": (loc.lat if loc else None),
        "lng": (loc.lng if loc else None),
        "zipcode": zipcode,
        "city": (loc.city if loc else None),
        "department": dept,
        "region": (loc.region if loc else None),
        "first_seen_at": now,
        "last_seen_at": now,
        # equivalent mutant: the INSERT names its columns after these keys, and SQLite reads them
        # case-insensitively
        "posted_at": posted_at_seconds(l.posted_at),
        "description": l.description,
        # None rather than "[]": an adapter that parsed no photo must not
        # erase the ones an earlier pass stored (merge goes through COALESCE).
        "images": json.dumps(l.images[:MAX_IMAGES]) if l.images else None,
        "brand": None, "model": None, "year": None, "mileage_km": None,
        "fuel": None, "gearbox": None, "vehicle_type": None,
        "property_type": None, "surface": None, "rooms": None, "bedrooms": None,
        "dpe": None, "ges": None, "insee_code": None, "furnished": None, "furnished_from_site": None,
        "full_text": 0 if l.description else None,
    }
    for k, v in extra.items():
        # `department` is deliberately excluded: it was already resolved above,
        # zipcode first. Letting it through here would put the caller's search
        # scope back on top and undo that — which is exactly what it did.
        if k in row and k != "department" and v is not None:
            row[k] = v
    # Read here, so that no caller has to carry it. NULL rather than 0: a scan
    # that only has words leaves the mark alone (COALESCE).
    if row["furnished"] is not None and site_furnished(l) is not None:
        row["furnished_from_site"] = 1
    return row


# leboncoin writes `first_publication_date` as "2026-11-02 14:23:11", Paris
# time without an offset; SeLoger writes ISO 8601, usually with one.
_SITE_TZ = ZoneInfo("Europe/Paris")


def posted_at_seconds(value: Optional[str]) -> Optional[int]:
    """The site's publication date as unix seconds, or None when unreadable."""
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value).strip())  # Z read since 3.11
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=_SITE_TZ)
    return int(when.timestamp())


# `check_status` of an ad taken off the site for want of a photo to check
# (liveness.retire_without_photos): nobody knows when it really left.
NO_PHOTO = "no_photo"


def days_online(row: dict[str, Any], now: Optional[float] = None) -> Optional[float]:
    """How long the ad has been (or was) on the market, in days.

    From the site's publication date when known, else from our first sighting
    (later than the real start: a floor, not the figure). To `removed_at` for a
    removed ad, to now for an active one. None for a `NO_PHOTO` ad.
    """
    if row.get("check_status") == NO_PHOTO:
        return None
    start = row.get("posted_at")
    if start is None:
        start = row.get("first_seen_at")
    if start is None:
        return None
    end = row.get("removed_at")
    if end is None:
        end = now if now is not None else time.time()
    # equivalent mutant: max(1.0, ...) adds at most a second, 1.2e-5 day, under the rounding to a
    # tenth
    return round(max(0.0, float(end) - float(start)) / 86400, 1)


# An ad that left the site is still a price someone asked for. Kept out of
# what is *for sale* (explorer, map, search), it stays in what measures the
# *market* — the comparables of the décote, the rents of the yield, the asking
# prices of the dossier — for this long after it left, like a year of DVF.
MARKET_WINDOW_DAYS = 365


def market_window_sql(now: Optional[float] = None) -> str:
    """WHERE fragment: the active ads, plus those removed within the window.

    The cutoff is an int computed here, never caller input, so it is inlined:
    the fragment then drops into SQLite and DuckDB queries alike.
    """
    cutoff = int((now if now is not None else time.time()) - MARKET_WINDOW_DAYS * 86400)
    return f"(removed_at IS NULL OR removed_at >= {cutoff})"


def _normalize_dept(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    s = str(s).strip().upper()
    return s or None


# Columns an update is allowed to blank. Everything else is merged with
# COALESCE so a re-index that carries less detail than the first one cannot
# destroy it. This matters because callers extract different field sets:
# `detect_underpriced_cars` records year/mileage/fuel, a plain `search`
# records far less — and a car row with year or mileage_km NULL drops out
# of `query_cohort_cars` entirely, silently shrinking every later cohort.
_ALWAYS_OVERWRITE = frozenset({"last_seen_at"})

# Enough for the card mosaic (1 + 3 + "+N") and a detail gallery; leboncoin
# ads top out around 20 and each URL is ~120 bytes.
MAX_IMAGES = 30

# Columns a *non-empty* value may replace, but a blank one must not touch.
# `description` needs this and COALESCE is not enough on its own: a search page
# carries no ad body, so re-indexing an area would blank every description a
# detail fetch had paid for — and those cost a Web Unlocker request each. An
# adapter that yields "" rather than None would slip past COALESCE too, hence
# NULLIF. A fresh non-empty body still replaces an older one.
_KEEP_IF_BLANK = frozenset({"description"})


def _fill_insee(rows: list[dict]) -> None:
    """The INSEE code of each row that has none, from its postcode and town.

    No adapter knows it, and every reader that joins an ad to its commune
    (yield, commune map, Géorisques) needs it — see `insee`. Never fails a
    write: without DVF, or on any error, the rows keep a NULL code.
    """
    missing = [r for r in rows if not r.get("insee_code") and (r.get("zipcode") or r.get("city"))]
    if not missing:
        return
    try:
        from .insee import resolver

        resolve = resolver()
        if resolve is None:
            return
        for r in missing:
            r["insee_code"] = resolve(r.get("zipcode"), r.get("city"), r.get("lat"), r.get("lng"))
    except Exception as e:  # noqa: BLE001 — a missing code must not lose the ads
        _log.warning("insee: resolution skipped (%s: %s)", type(e).__name__, e)


def _fill_proximity(rows: list[dict]) -> None:
    """The distances of each row to the nearest station and schools.

    Same contract as `_fill_insee`: never fails a write. Without the reference
    (no DVF file, or one built before build_pois.py), the columns stay NULL —
    and on an update, whatever an earlier pass stored stays (COALESCE).
    """
    try:
        from .proximity import fill

        fill(rows)
    except Exception as e:  # noqa: BLE001 — a missing distance must not lose the ads
        _log.warning("proximity: distances skipped (%s: %s)", type(e).__name__, e)


def _assignment(col: str) -> str:
    if col in _ALWAYS_OVERWRITE:
        return f"{col}=?"
    if col in _KEEP_IF_BLANK:
        return f"{col}=COALESCE(NULLIF(?,''),{col})"
    return f"{col}=COALESCE(?,{col})"


def _begins(stored: Optional[str], fresh: Optional[str]) -> bool:
    """Whether `fresh` says no more than the beginning of the `stored` words: the
    extract of a page of results, beside the text its own page gave. Other words
    are an ad its seller rewrote, and replace the old ones."""
    # equivalent mutant: with nothing fresh, the merge keeps the stored words either way
    extract = " ".join((fresh or "").split()).rstrip(".… ")
    # equivalent mutant: no ad begins with the made-up words put for a missing text
    return " ".join((stored or "").split()).startswith(extract)


@lru_cache(maxsize=2)  # rows with and without proximity columns
def _update_sql(keys: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """The merge statement and its parameter order, shared by rows with the same keys."""
    cols = tuple(k for k in keys if k not in ("id", "first_seen_at"))
    assignments = ",".join(_assignment(k) for k in cols)
    # A sighting resets removal and photo votes while preserving first_seen_at.
    sql = (f"UPDATE listings SET {assignments}, removed_at=NULL, "
           # equivalent mutant: SQL keywords and column names are case-insensitive
           "gone_votes=0, gone_since=NULL, check_status=NULL WHERE id=?")
    return sql, (*cols, "id")


def _record_price(
    conn: sqlite3.Connection, listing_id: str, price: Optional[float],
    existing: Optional[sqlite3.Row], now: int,
) -> bool:
    """Record the observation and report a change from a previously known price."""
    if price is None:
        return False

    # equivalent mutant: sqlite3.Row matches ASCII column names case-insensitively
    old_price = existing["price"] if existing is not None else None
    changed = old_price is not None and abs(old_price - price) > 0.5
    start = now
    if existing is not None and not changed:
        # Extending the current level narrows the time window of the next cut.
        touched = conn.execute(
            # equivalent mutant: SQLite ignores case in keywords and identifiers
            """UPDATE price_history SET last_observed_at=?
               WHERE listing_id=? AND price=? AND observed_at=(
                 SELECT MAX(observed_at) FROM price_history WHERE listing_id=?)""",
            (now, listing_id, price, listing_id),
        ).rowcount
        if touched:
            return False
        # Backdate only an ad without history, or LAG would pair the wrong levels.
        if not conn.execute(
            # equivalent mutant: SQLite ignores case in keywords and identifiers
            "SELECT 1 FROM price_history WHERE listing_id=? LIMIT 1", (listing_id,)
        ).fetchone():
            # equivalent mutant: sqlite3.Row matches FIRST_SEEN_AT to first_seen_at
            start = int(existing["first_seen_at"])

    conn.execute(
        # equivalent mutant: SQLite ignores case in keywords and identifiers
        """INSERT OR IGNORE INTO price_history
           (listing_id, observed_at, price, last_observed_at) VALUES(?,?,?,?)""",
        (listing_id, start, price, now),
    )
    return changed


def upsert_listings(
    items: Iterable[tuple[Listing, dict]],
    *,
    path: Path = _DEFAULT_PATH,
) -> dict:
    """Insert or update listings; append to price_history on price change.

    `items` is an iterable of (Listing, extra) tuples where `extra` is a dict
    of pre-extracted typed fields ({kind, brand, model, year, mileage_km,
    fuel, gearbox, vehicle_type, property_type, surface, rooms, bedrooms,
    dpe, ges, insee_code, department, furnished}). Adapters know their data better
    than a generic re-parser, so they pass the typed values directly.

    Updates are merge-only: a field absent from `extra` leaves the stored
    value untouched rather than nulling it. Pass a real value to change one.
    `furnished` read in the ad's words does not replace the site's own field.

    Returns: {inserted, updated, price_changed}.
    """
    inserted = updated = price_changed = 0
    rows = [_listing_to_row(listing, extra) for listing, extra in items]
    if not rows:
        return {"inserted": 0, "updated": 0, "price_changed": 0}
    _fill_insee(rows)
    _fill_proximity(rows)
    now = int(time.time())
    with _connect(path, write=True) as conn:
        for row in rows:
            existing = conn.execute(
                # equivalent mutant: SQL keywords and column names are case-insensitive
                "SELECT price, first_seen_at, furnished_from_site, description FROM listings WHERE id=?",
                (row["id"],)
            ).fetchone()
            if existing is None:
                cols = ",".join(row.keys())
                placeholders = ",".join("?" * len(row))
                conn.execute(
                    f"INSERT INTO listings({cols}) VALUES({placeholders})",
                    tuple(row.values()),
                )
                inserted += 1
            else:
                # equivalent mutant: sqlite3.Row finds a column whatever its case
                if existing["furnished_from_site"] and not row["furnished_from_site"]:
                    # equivalent mutant: SQLite ignores the case of a column and keeps the last of its two assignments
                    row["furnished"] = None  # words do not replace the site's field
                if not row["full_text"] and _begins(existing["description"], row["description"]):
                    row["description"] = row["full_text"] = None  # the whole text stays
                sql, params = _update_sql(tuple(row))
                conn.execute(sql, [row[k] for k in params])
                updated += 1
            if _record_price(conn, row["id"], row["price"], existing, now):
                price_changed += 1
        _read_sales(conn, [row["id"] for row in rows])
        # Last: the index commits before this transaction does, and one undone
        # after that would have the whole index written again.
        wordindex.drain(conn, path)
    return {"inserted": inserted, "updated": updated, "price_changed": price_changed}


def index_words(*, path: Optional[Path] = None) -> int:
    """Index the words of every ad not indexed yet (wordindex.py); returns how many.

    A batch per transaction: after a migration, which leaves every ad to
    index, no other writer waits for more than one batch."""
    total = 0
    while True:
        with _connect(path or _DEFAULT_PATH, write=True) as conn:
            done = wordindex.drain(conn, path or _DEFAULT_PATH)
        if not done:
            return total
        total += done


def id_at(url: str, *, path: Path = _DEFAULT_PATH) -> Optional[str]:
    """The id of the ad stored with this address, the last seen of them, or None."""
    with _connect(path) as conn:
        row = conn.execute("SELECT id FROM listings WHERE url = ? ORDER BY last_seen_at DESC LIMIT 1",
                           (url,)).fetchone()
    return row["id"] if row is not None else None


def query_cohort_cars(
    *,
    brand: str,
    model: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    mileage_max: Optional[int] = None,
    fuel: Optional[str] = None,
    geo: Optional[dict] = None,
    max_age_days: int = 30,
    limit: int = 2000,
    path: Path = _DEFAULT_PATH,
) -> list[dict]:
    """Cars cohort sample from the cache.

    `geo`: {"department": "75"} | {"departments": ["75","92","93"]} |
           {"region": "Île-de-France"} | None (national).
    """
    since = int(time.time()) - max_age_days * 86400
    where: list[str] = [
        # No `removed_at IS NULL`: an ad sold last week is still a comparable,
        # and `last_seen_at >= since` already keeps the cohort recent.
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "kind='car'", "price IS NOT NULL",
        "year IS NOT NULL", "mileage_km IS NOT NULL",
        "last_seen_at >= ?",
        # equivalent mutant: SQL column and function names are case-insensitive
        "car_fold(brand)=car_fold(?)",
    ]
    params: list[Any] = [since, brand]
    if model:
        # instr, not LIKE: a « % » or « _ » of the model asked for is that character.
        # equivalent mutant: SQL column and function names are case-insensitive
        where.append("instr(car_fold(model), car_fold(?))"); params.append(model)
    if year_min is not None:
        where.append("year >= ?"); params.append(year_min)
    if year_max is not None:
        where.append("year <= ?"); params.append(year_max)
    if mileage_max is not None:
        where.append("mileage_km <= ?"); params.append(mileage_max)
    if fuel:
        # equivalent mutant: SQL column and function names are case-insensitive
        where.append("instr(fold(fuel), fold(?))"); params.append(fuel)
    if geo:
        if geo.get("department"):
            where.append("department = ?"); params.append(geo["department"])
        elif geo.get("departments"):
            ph = ",".join("?" * len(geo["departments"]))
            where.append(f"department IN ({ph})"); params.extend(geo["departments"])
        elif geo.get("region"):
            where.append("region = ?"); params.append(geo["region"])

    sql = f"""
        SELECT id, title, url, price, year, mileage_km, brand, model, fuel,
               gearbox, seller_kind, city, zipcode, department, region,
               first_seen_at, last_seen_at
        FROM listings
        WHERE {' AND '.join(where)}
        ORDER BY last_seen_at DESC
        LIMIT ?
    """
    params.append(limit)
    with _connect(path) as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def query_cohort_immo(
    *,
    property_type: Optional[str] = None,
    city: Optional[str] = None,
    zipcode: Optional[str] = None,
    department: Optional[str] = None,
    surface_min: Optional[float] = None,
    surface_max: Optional[float] = None,
    max_age_days: int = 60,
    limit: int = 2000,
    path: Path = _DEFAULT_PATH,
) -> list[dict]:
    """Immo (for_sale) cohort sample. Use the finest geo key the caller has.

    Order of selectivity (most → least precise):
      zipcode > city > department > national
    """
    since = int(time.time()) - max_age_days * 86400
    where: list[str] = [
        # Removed ads included, as for the cars: `last_seen_at` bounds them.
        # equivalent mutant: SQL keywords and column names are case-insensitive
        "kind='for_sale'", "price IS NOT NULL",
        "surface IS NOT NULL", "surface > 0",
        "last_seen_at >= ?",
    ]
    params: list[Any] = [since]
    if property_type:
        where.append("property_type = ?"); params.append(property_type)
    if zipcode:
        where.append("zipcode = ?"); params.append(zipcode)
    elif city:
        # The site's label (« Épinal 88000 Centre ») against the town as asked.
        # NULLIF: a name with no key (« - ») is not the ads that carry no town.
        # equivalent mutant: SQLite ignores the case of a function and of a column
        where.append("nullif(town_key(city), '') = ?"); params.append(town_key(city))
    elif department:
        where.append("department = ?"); params.append(department)
    if surface_min is not None:
        where.append("surface >= ?"); params.append(surface_min)
    if surface_max is not None:
        where.append("surface <= ?"); params.append(surface_max)

    sql = f"""
        SELECT id, kind, title, description, url, price, surface, rooms, bedrooms, dpe, ges,
               property_type, city, zipcode, department, region,
               first_seen_at, last_seen_at
        FROM listings
        WHERE {' AND '.join(where)}
        ORDER BY last_seen_at DESC, id
        LIMIT ?
    """
    params.append(limit)
    with _connect(path) as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def price_cuts(
    listing_ids: Iterable[str], *, path: Path = _DEFAULT_PATH,
) -> dict[str, list[dict]]:
    """Map listing_id → its price cuts, oldest first.

    Each entry is one row of the `price_cuts` view: old_price, new_price,
    cut_abs, cut_pct, the dates bracketing the change, and how long the old
    price had stood. Listings that never moved are absent rather than mapped to
    an empty list, so `in` answers "did this seller ever budge".
    """
    ids = list(listing_ids)
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    out: dict[str, list[dict]] = {}
    with _connect(path) as conn:
        for r in conn.execute(
            f"SELECT * FROM price_cuts WHERE listing_id IN ({placeholders}) "
            "ORDER BY listing_id, new_price_first_seen_at",
            ids,
        ):
            out.setdefault(r["listing_id"], []).append(dict(r))
    return out


def decote(
    listing_ids: Iterable[str], *, path: Path = _DEFAULT_PATH,
) -> dict[str, dict]:
    """Seller-discount summary per listing — what a negotiator actually needs.

    `price_drop_pct_since_post` answered one question: how far below the launch
    price is it now. That conflates three different sellers:

      * one who cut 20 % last week — moving, and moving now;
      * one who cut 20 % five months ago and has sat there since — the new
        price is stuck too, and the next concession is the one to ask for;
      * one who cut 4 % five times — capitulating steadily, and likely to
        continue.

    So this reports the total *and* its shape: how many cuts, the size and age
    of the most recent one, and the pace. Everything is derived from the
    `price_cuts` view, so there is no second copy of the truth to keep in sync.

    Keys per listing:
        initial_price, current_price, total_pct, total_abs
        n_cuts, n_raises
        last_cut_pct, last_cut_abs, days_since_last_cut, last_cut_bracket_days
        days_on_market, pct_per_month
        stalled_days   -- time at the current price, i.e. how long the last
                          move has failed to sell it

    Absent from the result: listings we have never priced. A listing we have
    priced but never seen move IS present, with n_cuts=0 — "never budged" is
    an answer, and folding it into "unknown" is what made the old field
    ambiguous.
    """
    ids = list(listing_ids)
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    now = int(time.time())
    out: dict[str, dict] = {}
    with _connect(path) as conn:
        base = conn.execute(
            f"""SELECT l.id, l.price AS current_price, l.first_seen_at,
                       (SELECT h.price FROM price_history h
                         WHERE h.listing_id=l.id
                         ORDER BY h.observed_at ASC, h.rowid ASC LIMIT 1) AS initial_price,
                       (SELECT MAX(h.observed_at) FROM price_history h
                         WHERE h.listing_id=l.id)                AS current_level_since
                FROM listings l
                WHERE l.id IN ({placeholders})""",
            ids,
        ).fetchall()
        cuts = price_cuts(ids, path=path)

    for r in base:
        if r["initial_price"] is None:
            continue
        initial = float(r["initial_price"])
        # A missing current price still leaves the age and history usable.
        current = float(r["current_price"]) if r["current_price"] is not None else None
        discount = initial - current if current is not None else None
        discount_pct = discount / initial * 100.0 if discount is not None and initial > 0 else None
        moves = cuts.get(r["id"], [])
        # A "cut" is a drop; a re-list upwards is counted separately rather
        # than averaged in, which would let a raise mask a cut.
        drops = [m for m in moves if (m["cut_abs"] or 0) > 0]
        days_market = max(0, now - int(r["first_seen_at"])) / 86400.0
        last = moves[-1] if moves else None
        since = r["current_level_since"]
        out[r["id"]] = {
            "initial_price": initial,
            "current_price": current,
            "total_abs": round(discount, 2) if discount is not None else None,
            "total_pct": round(discount_pct, 2) if discount_pct is not None else None,
            "n_cuts": len(drops),
            "n_raises": len(moves) - len(drops),
            "last_cut_pct": last["cut_pct"] if last else None,
            "last_cut_abs": last["cut_abs"] if last else None,
            "days_since_last_cut": (
                round((now - int(last["new_price_first_seen_at"])) / 86400.0, 1)
                if last else None),
            # How wide the window around that cut was. A 40-day bracket means
            # the date is a guess, and callers should say so rather than print it.
            "last_cut_bracket_days": last["bracket_days"] if last else None,
            "days_on_market": round(days_market, 1),
            # Pace of capitulation. Only meaningful once the ad has some age:
            # a 5 % cut on day 2 does not annualise to 75 %/month.
            "pct_per_month": (
                round(discount_pct / (days_market / 30.44), 2)
                if discount_pct is not None and days_market >= 14 else None),
            "stalled_days": (
                round((now - int(since)) / 86400.0, 1) if since is not None else None),
        }
    return out


# ---------- durable response cache (backing store for cache.TTLCache) ----------
# These resolve `path` at call time rather than binding _DEFAULT_PATH as a
# default argument: cache.py calls them with no path at all, so an
# import-time binding would make the target DB impossible to redirect.

def cache_get(key: str, *, path: Optional[Path] = None) -> Optional[tuple[str, float]]:
    """Return (json_text, expires_at) for `key`, or None when absent/expired.

    Raw text rather than a decoded object so a legitimately-cached `null`
    stays distinguishable from a miss.
    """
    with _connect(path or _DEFAULT_PATH) as conn:
        row = conn.execute(
            "SELECT value, expires_at FROM kv_cache WHERE key=? AND expires_at>?",
            (key, time.time()),
        ).fetchone()
    return (row["value"], float(row["expires_at"])) if row else None


def cache_set(key: str, value: str, expires_at: float, *, path: Optional[Path] = None) -> None:
    """Store JSON text under `key` until `expires_at` (unix seconds)."""
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute(
            "INSERT INTO kv_cache(key, expires_at, value) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET "
            "expires_at=excluded.expires_at, value=excluded.value",
            (key, expires_at, value),
        )


def cache_purge_expired(*, path: Optional[Path] = None) -> int:
    """Drop expired rows. Returns how many were removed."""
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        return conn.execute(
            "DELETE FROM kv_cache WHERE expires_at<=?", (time.time(),)
        ).rowcount


def cache_disk_stats(*, path: Optional[Path] = None) -> dict:
    """Row counts + payload size of the durable cache tier."""
    with _connect(path or _DEFAULT_PATH) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, "
            "       SUM(CASE WHEN expires_at>? THEN 1 ELSE 0 END) AS live, "
            "       COALESCE(SUM(LENGTH(value)), 0) AS bytes "
            "FROM kv_cache",
            (time.time(),),
        ).fetchone()
    return {
        "entries": row["total"] or 0,
        "live_entries": row["live"] or 0,
        "payload_bytes": row["bytes"] or 0,
    }


# ------------------------- persisted BrightData usage -------------------------

def _utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def spend_add(
    *,
    unlocker_requests: int = 0,
    proxy_bytes: int = 0,
    day: Optional[str] = None,
    path: Optional[Path] = None,
) -> None:
    """Accumulate usage onto today's row, creating it on first write.

    The UPSERT increments in SQL rather than read-modify-write so two server
    processes scraping at once cannot lose each other's counts.
    """
    if unlocker_requests <= 0 and proxy_bytes <= 0:
        return
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute(
            "INSERT INTO spend(day, unlocker_requests, proxy_bytes, updated_at) "
            "VALUES(?,?,?,?) "
            "ON CONFLICT(day) DO UPDATE SET "
            "  unlocker_requests = unlocker_requests + excluded.unlocker_requests,"
            "  proxy_bytes       = proxy_bytes       + excluded.proxy_bytes,"
            "  updated_at        = excluded.updated_at",
            (day or _utc_day(), int(unlocker_requests), int(proxy_bytes),
             int(time.time())),
        )


def spend_today(*, day: Optional[str] = None, path: Optional[Path] = None) -> dict:
    """{day, unlocker_requests, proxy_bytes} — zeros when nothing spent yet."""
    d = day or _utc_day()
    with _connect(path or _DEFAULT_PATH) as conn:
        row = conn.execute(
            "SELECT unlocker_requests, proxy_bytes FROM spend WHERE day=?", (d,)
        ).fetchone()
    return {
        "day": d,
        "unlocker_requests": int(row["unlocker_requests"]) if row else 0,
        "proxy_bytes": int(row["proxy_bytes"]) if row else 0,
    }


def spend_history(*, days: int = 14, path: Optional[Path] = None) -> list[dict]:
    """Most recent days first."""
    with _connect(path or _DEFAULT_PATH) as conn:
        return [
            {"day": r["day"], "unlocker_requests": int(r["unlocker_requests"]),
             "proxy_bytes": int(r["proxy_bytes"])}
            for r in conn.execute(
                "SELECT day, unlocker_requests, proxy_bytes FROM spend "
                "ORDER BY day DESC LIMIT ?", (int(days),)
            ).fetchall()
        ]


def spend_clear(*, path: Optional[Path] = None) -> None:
    """Wipe the usage table. For tests; the server never calls this."""
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute("DELETE FROM spend")


# ---------- area sweeps and search leases (backing store for freshness.py) ----------

def sweep_record(
    *,
    site: str,
    kind: str,
    area_kind: str,
    area_value: str,
    scope: str,
    query: str = "",
    total: Optional[int] = None,
    scanned: Optional[int] = None,
    complete: bool = False,
    source: str = "search",
    swept_at: Optional[float] = None,
    path: Optional[Path] = None,
) -> None:
    """Record that `site` was read for this area and scope, now. A partial
    reading replaces the last one but keeps its `full_*`: the area was still
    read whole that day."""
    at = float(swept_at if swept_at is not None else time.time())
    full = (at, total, scanned) if complete else (None, None, None)
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute(
            "INSERT INTO area_sweeps(site, kind, area_kind, area_value, scope, query,"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " swept_at, total, scanned, complete, source, full_at, full_total, full_scanned)"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(site, kind, area_kind, area_value, scope, query) DO UPDATE SET"
            " swept_at=excluded.swept_at, total=excluded.total, scanned=excluded.scanned,"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " complete=excluded.complete, source=excluded.source,"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " full_total=CASE WHEN excluded.complete THEN excluded.full_total ELSE full_total END,"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " full_scanned=CASE WHEN excluded.complete THEN excluded.full_scanned"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " ELSE full_scanned END,"
            # equivalent mutant: SQL keywords and column names are case-insensitive
            " full_at=coalesce(excluded.full_at, full_at)",
            (site, kind, area_kind, area_value, scope, query, at,
             total, scanned, int(bool(complete)), source, *full),
        )


def sweeps_since(
    site: str, kind: str, since: float, *, path: Optional[Path] = None,
) -> list[dict]:
    """Every sweep of `site`/`kind` at or after `since`, newest first.

    Compared to the sub-second: a `refresh` accepts only a sweep finished after
    it arrived, and one finished earlier in the same second is not that."""
    with _connect(path or _DEFAULT_PATH) as conn:
        rows = conn.execute(
            "SELECT * FROM area_sweeps WHERE site=? AND kind=? AND swept_at>=?"
            " ORDER BY swept_at DESC",
            (site, kind, float(since)),
        ).fetchall()
    return [dict(r) for r in rows]


def lease_acquire(key: str, owner: str, ttl_s: float, *, path: Optional[Path] = None) -> bool:
    """Take the lease on `key` for `ttl_s` seconds. True when `owner` holds it.

    One statement, so two processes racing for a free or expired lease cannot
    both win: SQLite serialises writers, and the losing upsert's WHERE leaves
    the winner's row alone.
    """
    now = time.time()
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute(
            "INSERT INTO search_leases(key, owner, expires_at) VALUES(?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET owner=excluded.owner,"
            " expires_at=excluded.expires_at"
            " WHERE search_leases.expires_at<=? OR search_leases.owner=excluded.owner",
            (key, owner, now + ttl_s, now),
        )
        row = conn.execute("SELECT owner FROM search_leases WHERE key=?", (key,)).fetchone()
    return bool(row) and row["owner"] == owner


def lease_release(key: str, owner: str, *, path: Optional[Path] = None) -> None:
    """Give the lease back — only if `owner` still holds it."""
    with _connect(path or _DEFAULT_PATH, write=True) as conn:
        conn.execute("DELETE FROM search_leases WHERE key=? AND owner=?", (key, owner))


def schema_version(*, path: Optional[Path] = None) -> int:
    """The `user_version` stamped on the database file."""
    with _connect(path or _DEFAULT_PATH) as conn:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])


# A sweep is evidence that a listing is gone only if the sweep was exhaustive
# for its scope. Refuse to mark more than this share of a scope's active rows:
# past it, the likely explanation is a partial sweep, not a mass delisting.
# Without this guard, `refresh_pool`'s 2 pages (~70 ads) against the 11 553
# active for_sale rows of one department concluded that 11 343 had vanished, and
# every read path filters on removed_at — so the map, the cohorts and the
# rankings would all have emptied on the first scheduled run.
MAX_MISSING_FRACTION = 0.20


def mark_missing(
    seen_ids: set[str],
    *,
    kind: Optional[str] = None,
    department: Optional[str] = None,
    older_than_hours: int = 12,
    max_fraction: float = MAX_MISSING_FRACTION,
    path: Path = _DEFAULT_PATH,
) -> int:
    """Mark listings absent from the current refresh sweep as removed.

    Callers MUST scope by (kind, department) — otherwise you'd flag every
    listing outside the search as removed. Only listings whose last_seen_at
    is older than `older_than_hours` are eligible (i.e. they were not just
    upserted during this very refresh pass).

    Scoping is necessary but not sufficient: the sweep must also have *covered*
    that scope. `max_fraction` is the backstop — when the proportion about to be
    marked exceeds it, nothing is marked and a warning is logged, because a
    partial sweep cannot prove absence. Pass 1.0 to disable, which is only
    honest for a sweep that really did enumerate the whole scope.
    """
    cutoff = int(time.time()) - older_than_hours * 3600
    # equivalent mutant: SQLite ignores case in the column name and IS NULL
    scope = "removed_at IS NULL"
    scope_params: list[str] = []
    if kind:
        # equivalent mutant: SQLite ignores the case of AND and the kind column
        scope += " AND kind = ?"
        scope_params.append(kind)
    if department:
        # equivalent mutant: SQLite ignores the case of AND and the department column
        scope += " AND department = ?"
        scope_params.append(department)

    # The ceiling applies to all active ads in scope, including fresh and seen ads.
    # equivalent mutant: SQLite ignores the case of AND and the last_seen_at column
    clause = scope + " AND last_seen_at < ?"
    params: list[Any] = [*scope_params, cutoff]
    if seen_ids:
        ph = ",".join("?" * len(seen_ids))
        clause += f" AND id NOT IN ({ph})"
        params.extend(seen_ids)

    with _connect(path, write=True) as conn:
        would = conn.execute(
            f"SELECT COUNT(*) c FROM listings WHERE {clause}", params
        ).fetchone()["c"]
        active = conn.execute(
            f"SELECT COUNT(*) c FROM listings WHERE {scope}", scope_params
        ).fetchone()["c"]
        if would and active and (would / active) > max_fraction:
            _log.error(
                "refusing to mark %d of %d active listings as removed "
                "(kind=%s department=%s, %.0f%% > %.0f%% ceiling): the sweep saw "
                "%d ids, too few to prove the rest are gone. Nothing marked.",
                would, active, kind or "*", department or "*",
                would / active * 100, max_fraction * 100, len(seen_ids),
            )
            return 0
        cur = conn.execute(
            f"UPDATE listings SET removed_at=CAST(strftime('%s','now') AS INTEGER) "
            f"WHERE {clause}",
            params,
        )
        return cur.rowcount


def stats(*, path: Path = _DEFAULT_PATH) -> dict:
    """DB summary for observability / the `cache_stats` MCP tool."""
    with _connect(path) as conn:
        out: dict[str, Any] = {"db_path": str(path)}
        out["total_active"] = conn.execute(
            "SELECT COUNT(*) c FROM listings WHERE removed_at IS NULL"
        ).fetchone()["c"]
        out["total_removed"] = conn.execute(
            "SELECT COUNT(*) c FROM listings WHERE removed_at IS NOT NULL"
        ).fetchone()["c"]
        out["price_history_rows"] = conn.execute(
            "SELECT COUNT(*) c FROM price_history"
        ).fetchone()["c"]
        out["by_kind"] = {
            r["kind"]: r["c"] for r in conn.execute(
                "SELECT kind, COUNT(*) c FROM listings WHERE removed_at IS NULL GROUP BY kind"
            ).fetchall()
        }
        out["by_department_top10"] = [
            {"department": r["department"], "count": r["c"]}
            for r in conn.execute(
                "SELECT department, COUNT(*) c FROM listings "
                "WHERE removed_at IS NULL AND department IS NOT NULL "
                "GROUP BY department ORDER BY c DESC LIMIT 10"
            ).fetchall()
        ]
        return out
