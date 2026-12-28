"""Copy the tables of `tables.py` from `dvf.duckdb` into ClickHouse.

    python -m arpent.clickhouse.load            # what changed since the last load
    python -m arpent.clickhouse.load --force    # everything, whatever the journal says

Idempotent: a table whose content is the one already loaded is left alone
(its fingerprint is in the journal, `arpent_loads`), and running it twice in a
row changes nothing the second time.

Atomic, in the spirit of `dvf.duckdb.next` (arpent/bootstrap.py): the rows go
into `<table>_next`, are counted, and only then take the place of `<table>`
in one `EXCHANGE TABLES`. A reader sees the old table or the new one, never a
half-filled one; a load that fails leaves the table being read as it was.

One loader at a time: two at once would fight over `<table>_next`.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from .client import URL_ENV, ClickHouseError, Client, enabled, target
from .tables import TABLES, Table

log = logging.getLogger(__name__)

# One line per load, never rewritten: what each table holds, and since when.
JOURNAL_DDL = """
CREATE TABLE IF NOT EXISTS arpent_loads (
    name String,
    fingerprint String,
    rows UInt64,
    loaded_at DateTime64(6) DEFAULT now64(6)
)
ENGINE = MergeTree
ORDER BY (name, loaded_at)
"""

LAST_LOAD = """
SELECT fingerprint FROM arpent_loads
WHERE name = {name:String}
ORDER BY loaded_at DESC LIMIT 1
"""

RECORD = """
INSERT INTO arpent_loads (name, fingerprint, rows)
VALUES ({name:String}, {fingerprint:String}, {rows:UInt64})
"""

EXISTS = """
SELECT count() AS n FROM system.tables
WHERE database = currentDatabase() AND name = {name:String}
"""

# Read back from the Parquet file: the rows that are about to be loaded, not
# the table they were exported from. Order-free, so the same content exported
# twice has the same fingerprint.
FINGERPRINT = "SELECT count(*), bit_xor(hash(t)) FROM read_parquet(?) AS t"

# The insert must fail rather than repair: a NULL in a column that is not
# Nullable would otherwise become 0, and a column missing from the file its
# default.
INSERT = ("INSERT INTO {name} SETTINGS input_format_null_as_default = 0, "
          "input_format_parquet_allow_missing_columns = 0 FORMAT Parquet")

CHUNK = 1 << 20


def export(duck: Any, table: Table, parquet: Path) -> tuple[int, str]:
    """Write `table` to `parquet`; its row count and content fingerprint."""
    # COPY takes no bound parameter: the path is ours (a temporary directory).
    path_literal = str(parquet).replace("'", "''")
    duck.execute(f"COPY ({table.export}) TO '{path_literal}' (FORMAT parquet, COMPRESSION zstd)")
    rows, digest = duck.execute(FINGERPRINT, [str(parquet)]).fetchone()
    return int(rows), f"{rows}:{digest}"


def _chunks(path: Path) -> Iterator[bytes]:
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            yield chunk


def _exists(client: Client, name: str) -> bool:
    return bool(client.query(EXISTS, {"name": name})[0]["n"])


def loaded(client: Client, table: Table) -> str | None:
    """The fingerprint of what `table` holds, None when it was never loaded."""
    if not _exists(client, table.name):
        return None
    last = client.query(LAST_LOAD, {"name": table.name})
    return last[0]["fingerprint"] if last else None


def replace(client: Client, table: Table, parquet: Path, rows: int) -> None:
    """Fill `<table>_next` from `parquet`, then swap it in."""
    work = f"{table.name}_next"
    client.command(f"DROP TABLE IF EXISTS {work} SYNC")
    client.command(table.ddl.format(name=work))
    client.insert(INSERT.format(name=work), _chunks(parquet))
    # One part, whatever blocks the insert was cut into: the layout a reader
    # gets does not depend on the size of the file.
    client.command(f"OPTIMIZE TABLE {work} FINAL")
    # The name comes from tables.py, not from a caller.
    got = client.query(f"SELECT count() AS n FROM {work}")[0]["n"]  # nosec B608
    if got != rows:
        raise ClickHouseError(f"{work} holds {got} rows, the export has {rows}: not swapped in")
    if _exists(client, table.name):
        client.command(f"EXCHANGE TABLES {work} AND {table.name}")
        # What is now under the work name is the previous content.
        client.command(f"DROP TABLE IF EXISTS {work} SYNC")
    else:
        client.command(f"RENAME TABLE {work} TO {table.name}")


def load(client: Client, duck: Any, table: Table, *, force: bool = False,
         workdir: Path | None = None) -> str:
    """Bring `table` up to date; "loaded" or "current"."""
    with tempfile.TemporaryDirectory(dir=workdir, prefix="arpent-clickhouse-") as tmp:
        parquet = Path(tmp) / f"{table.name}.parquet"
        rows, fingerprint = export(duck, table, parquet)
        client.command(JOURNAL_DDL)
        if not force and loaded(client, table) == fingerprint:
            return "current"
        replace(client, table, parquet, rows)
        client.command(RECORD, {"name": table.name, "fingerprint": fingerprint, "rows": rows})
        log.info("clickhouse: %s loaded, %d rows", table.name, rows)
        return "loaded"


def open_duck(path: str, tables: Sequence[Table]) -> Any:
    """`dvf.duckdb` read-only, with the extensions the exports call."""
    import duckdb

    from ..duckdb_ext import load_extension

    con = duckdb.connect(path, read_only=True)
    for name, community in sorted({ext for table in tables for ext in table.extensions}):
        load_extension(con, name, community=community)
    return con


def main(argv: Sequence[str] | None = None) -> int:
    from ..opendata import DVF_DB_PATH

    parser = argparse.ArgumentParser(
        prog="python -m arpent.clickhouse.load",
        description="Copy the read-model tables from dvf.duckdb into ClickHouse.")
    parser.add_argument("--dvf", default=DVF_DB_PATH, help="the DuckDB file (default: DVF_DB_PATH)")
    parser.add_argument("--table", action="append", choices=[t.name for t in TABLES],
                        help="only this table (repeatable; default: all)")
    parser.add_argument("--workdir", type=Path,
                        help="where the Parquet export is written (default: next to the DuckDB "
                             "file, as dvf.duckdb.next is)")
    parser.add_argument("--force", action="store_true",
                        help="load even when the journal says the content is already there")
    args = parser.parse_args(argv)
    if not enabled():
        print(f"{URL_ENV} is not set: nothing to load into", file=sys.stderr)
        return 2
    if not os.path.exists(args.dvf):
        print(f"no DuckDB file at {args.dvf}", file=sys.stderr)
        return 2
    wanted = [t for t in TABLES if not args.table or t.name in args.table]
    client = Client(target())
    duck = open_duck(args.dvf, wanted)
    try:
        for table in wanted:
            state = load(client, duck, table, force=args.force,
                         workdir=args.workdir or Path(args.dvf).resolve().parent)
            print(f"{table.name}: {state}")
    except ClickHouseError as error:
        # The message is ClickHouse's own, or the class of a transport error:
        # neither carries the URL or the password.
        print(f"load failed: {error}", file=sys.stderr)
        return 1
    finally:
        duck.close()
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
