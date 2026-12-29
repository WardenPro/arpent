#!/usr/bin/env python3
"""Merge the data of two machines: the listings cache, and the DVF database.

Two hosts scraped on their own for months (an old server and the Coder
workspace), so each holds ads the other never saw, and price observations the
other missed. Copying one file over the other loses half of that; this adds
the rows of SOURCE into TARGET instead, and the merge is symmetric: which file
is which only decides where the result is written.

    python scripts/merge_data.py listings SOURCE.db TARGET.db
    python scripts/merge_data.py dvf SOURCE.duckdb TARGET.duckdb

TARGET is modified in place, after a copy is taken next to it
(`<name>.before-merge-<timestamp>`). SOURCE is never written: it is copied to
a temporary file first, because bringing an older schema up to date writes.
Stop whatever writes TARGET (the MCP server, the worker, a scrape) first.

**Listings** (SQLite, `listings.db`):

* both files are brought to the current schema first (`store._connect`
  migrates), so an old server's v4 file merges with a v5 one;
* an ad only SOURCE has is added; an ad both have keeps the version seen most
  recently, field by field falling back on the other one where it is empty (a
  newer sighting from a results page has no description, an older detail fetch
  did), with the earliest `first_seen_at` of the two;
* price levels are unioned, and a level both saw keeps the later
  `last_observed_at`;
* `spend` keeps, per day, the larger count: the two files may share history
  (one started as a copy of the other), and adding would count it twice;
* `kv_cache` is not merged: it is a response cache, rebuilt on demand;
* rows of the test adapter (`site = 'fake'`) are left out.

**DVF** (DuckDB, `dvf.duckdb`): rows come in whole years, each one an Etalab
yearly file, so the merge is per year: a year only SOURCE has is added, and a
year both have keeps the copy holding more rows (the later monthly refresh).
`dvf_h3`, derived from `dvf`, is then stale: rebuild it with
`python docker/dvf/build_h3.py TARGET.duckdb`.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arpent import store  # noqa: E402

# An empty field is NULL or '' (older builds stored a missing description as
# an empty string): either way it gives way to the other file's value.
#
# Columns whose NULL is information, not a gap: a NULL `removed_at` means the
# ad is still online, so the newer row's value wins even when it is NULL.
_NULL_MEANS_SOMETHING = {"removed_at"}


def _backup_path(target: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return target.with_name(f"{target.name}.before-merge-{stamp}")


def _sqlite_copy(src: Path, dst: Path) -> None:
    """A consistent copy of a SQLite file, WAL included (not `cp`)."""
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, \
            sqlite3.connect(str(dst)) as d:
        s.backup(d)


def _counts(conn: sqlite3.Connection, schema: str = "main") -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM {schema}.{t}").fetchone()[0]
            for t in ("listings", "price_history", "spend")}


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({table})")]


def merge_listings(source: Path, target: Path) -> dict:
    """Add SOURCE's listings, price levels and spend into TARGET."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "source.db"
        _sqlite_copy(source, src)
        # Opening through the store brings both files to the current schema.
        for path in (src, target):
            with store._connect(path):
                pass

        backup = _backup_path(target)
        _sqlite_copy(target, backup)

        conn = sqlite3.connect(str(target))
        try:
            conn.execute("ATTACH DATABASE ? AS src", (str(src),))
            before = _counts(conn)
            source_counts = _counts(conn, "src")
            source_cols = set(_columns(conn, "src", "listings"))
            # `sale_read` says what the words of a row say, and a merged row may take its
            # words from both files: the merge leaves it, `store._read_sales` reads again.
            cols = [c for c in _columns(conn, "main", "listings")
                    if c in source_cols and c != "sale_read"]
            col_list = ", ".join(cols)
            conn.execute("BEGIN")

            # Ads both files hold, where SOURCE saw them last: its row wins,
            # falling back on TARGET's value wherever SOURCE's is empty.
            updated = [c for c in cols if c not in ("id", "first_seen_at")]
            sets = ", ".join(
                f"{c} = s.{c}" if c in _NULL_MEANS_SOMETHING
                else f"{c} = coalesce(nullif(s.{c}, ''), listings.{c})"
                for c in updated
            )
            newer = conn.execute(f"""
                UPDATE listings SET {sets}
                FROM src.listings s
                WHERE s.id = listings.id AND s.site <> 'fake'
                  AND s.last_seen_at > listings.last_seen_at
            """).rowcount
            # Where TARGET saw them last, it keeps its row but fills its gaps.
            fills = ", ".join(f"{c} = coalesce(nullif(listings.{c}, ''), s.{c})"
                              for c in updated if c not in _NULL_MEANS_SOMETHING)
            conn.execute(f"""
                UPDATE listings SET {fills}
                FROM src.listings s
                WHERE s.id = listings.id AND s.site <> 'fake'
                  AND s.last_seen_at <= listings.last_seen_at
            """)
            # Either way, the ad was first seen by whichever saw it first.
            conn.execute("""
                UPDATE listings SET first_seen_at = s.first_seen_at
                FROM src.listings s
                WHERE s.id = listings.id AND s.first_seen_at < listings.first_seen_at
            """)
            added = conn.execute(f"""
                INSERT INTO listings ({col_list})
                SELECT {col_list} FROM src.listings s
                WHERE s.site <> 'fake'
                  AND NOT EXISTS (SELECT 1 FROM listings m WHERE m.id = s.id)
            """).rowcount

            store._read_sales(conn)

            # Price levels: the union, the later last sighting of a shared one.
            conn.execute("""
                UPDATE price_history
                SET last_observed_at = s.last_observed_at
                FROM src.price_history s
                WHERE s.listing_id = price_history.listing_id
                  AND s.observed_at = price_history.observed_at
                  AND s.price = price_history.price
                  AND coalesce(s.last_observed_at, 0)
                      > coalesce(price_history.last_observed_at, 0)
            """)
            levels = conn.execute("""
                INSERT OR IGNORE INTO price_history
                    (listing_id, observed_at, price, last_observed_at)
                SELECT s.listing_id, s.observed_at, s.price, s.last_observed_at
                FROM src.price_history s
                WHERE EXISTS (SELECT 1 FROM listings m WHERE m.id = s.listing_id)
            """).rowcount

            conn.execute("""
                INSERT INTO spend (day, unlocker_requests, proxy_bytes, updated_at)
                SELECT day, unlocker_requests, proxy_bytes, updated_at FROM src.spend
                WHERE true
                ON CONFLICT(day) DO UPDATE SET
                    unlocker_requests = max(unlocker_requests, excluded.unlocker_requests),
                    proxy_bytes = max(proxy_bytes, excluded.proxy_bytes),
                    updated_at = max(updated_at, excluded.updated_at)
            """)
            conn.commit()
            check = conn.execute("PRAGMA integrity_check").fetchone()[0]
            after = _counts(conn)
            conn.execute("DETACH DATABASE src")
        finally:
            conn.close()

    return {"backup": str(backup), "source": source_counts, "target_before": before,
            "target_after": after, "listings_added": added,
            "listings_refreshed": newer, "price_levels_added": levels,
            "integrity": check}


def merge_dvf(source: Path, target: Path) -> dict:
    """Add SOURCE's DVF years into TARGET, keeping the fuller copy of a year."""
    import duckdb

    backup = _backup_path(target)
    shutil.copy2(target, backup)
    con = duckdb.connect(str(target))
    try:
        con.execute(f"ATTACH '{source}' AS src (READ_ONLY)")

        def per_year(table: str) -> dict[int, int]:
            return dict(con.execute(
                f"SELECT year, count(*) FROM {table} GROUP BY year").fetchall())

        mine, theirs = per_year("main.dvf"), per_year("src.main.dvf")
        taken: dict[int, str] = {}
        con.execute("BEGIN")
        for year, n in sorted(theirs.items()):
            if year in mine and mine[year] >= n:
                continue
            taken[year] = "replaced" if year in mine else "added"
            con.execute("DELETE FROM main.dvf WHERE year = ?", [year])
            con.execute("INSERT INTO main.dvf BY NAME "
                        "SELECT * FROM src.main.dvf WHERE year = ?", [year])
        if taken:
            # The years taken land after the rows already there: the sales are
            # no longer in the order build_dvf.py marks them with, and
            # `arpent-init` puts them back in order at its next run.
            con.execute("COMMENT ON TABLE main.dvf IS NULL")
            # Nor are the names of the communes counted on these sales: the
            # site counts them itself until `arpent-init` writes them again.
            con.execute("DROP TABLE IF EXISTS main.dvf_communes")
        con.execute("COMMIT")
        con.execute("CHECKPOINT")
        after = per_year("main.dvf")
        has_h3 = bool(con.execute(
            "SELECT count(*) FROM duckdb_tables() "
            "WHERE database_name = 'main' AND table_name = 'dvf_h3'").fetchone()[0])
    finally:
        con.close()
    return {"backup": str(backup), "source_years": theirs, "target_years_before": mine,
            "target_years_after": after, "years_taken": taken,
            "rebuild_h3": has_h3 and bool(taken)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("listings", "dvf"))
    ap.add_argument("source", type=Path, help="file whose rows are added (never written)")
    ap.add_argument("target", type=Path, help="file merged into, in place, after a backup")
    args = ap.parse_args()
    for p in (args.source, args.target):
        if not p.is_file():
            print(f"no such file: {p}", file=sys.stderr)
            return 1
    if args.source.resolve() == args.target.resolve():
        print("source and target are the same file", file=sys.stderr)
        return 1

    report = (merge_listings if args.what == "listings" else merge_dvf)(
        args.source, args.target)
    for key, value in report.items():
        print(f"{key:>20} : {value}")
    if report.get("integrity", "ok") != "ok":
        print("integrity check FAILED: restore the backup", file=sys.stderr)
        return 1
    if report.get("rebuild_h3"):
        print(f"\ndvf_h3 is stale: python docker/dvf/build_h3.py {args.target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
