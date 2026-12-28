"""The tables ClickHouse holds, and how each one leaves `dvf.duckdb`.

One entry per table, written by hand: its ClickHouse DDL, and the DuckDB
SELECT whose columns are exactly that table's. The loader (`load.py`) exports
the SELECT to Parquet and inserts the file, so a column's type is decided
here twice, on purpose, and a mismatch fails the load instead of a query.

Every column that can be NULL in DuckDB is `Nullable` here: ClickHouse would
otherwise store a NULL as 0 or '' without a word.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Table:
    name: str
    #: `CREATE TABLE {name} …`: the loader fills `{name}` with the table it builds.
    ddl: str
    #: DuckDB SQL, one row per ClickHouse row, the same column names.
    export: str
    #: DuckDB extensions the export calls: (name, from the community repository).
    extensions: tuple[tuple[str, bool], ...] = ()


# The sales grid of the map (docker/dvf/build_h3.py), about 1.3 M rows.
#
# ORDER BY (res, cell): an H3 index sorts cells of one resolution along the
# hierarchy, so neighbours on the map are neighbours on disk. The two minmax
# indexes then drop the granules outside a bounding box on *both* axes, where
# sorting on (res, lat, lng) could only cut on latitude; and the dossier of one
# cell (`res = ? AND cell = ?`) is a primary-key lookup. Small granules: the
# table is tiny, and a street-level box should read a few thousand rows.
#
# One compact part (all columns in one file, up to 1 GiB) rather than a wide
# one: a view reads every column of a few granules, and opening a file per
# column was half of a query's time (docs/PLAN-CLICKHOUSE.md, « Schéma »).
#
# Not partitioned: it is replaced whole at each load (EXCHANGE TABLES), never
# appended to, and six resolutions are already the first key column.
#
# `wkt` is the hexagon's outline, computed once by DuckDB at export rather
# than by `h3ToGeoBoundary` at each read: byte-for-byte what the DuckDB path
# returns, whichever H3 build each engine links.
DVF_H3 = Table(
    name="dvf_h3",
    ddl="""
CREATE TABLE {name} (
    res UInt8,
    cell UInt64,
    lat Float64,
    lng Float64,
    n Int64,
    median_ppsqm Nullable(Float64),
    p25_ppsqm Nullable(Float64),
    p75_ppsqm Nullable(Float64),
    median_price Nullable(Float64),
    median_surface Nullable(Float64),
    n_maison Int64,
    n_appart Int64,
    median_ppsqm_maison Nullable(Float64),
    median_ppsqm_appart Nullable(Float64),
    last_year Nullable(Int32),
    commune Nullable(String),
    code_commune Nullable(String),
    wkt String,
    INDEX lat_box lat TYPE minmax GRANULARITY 1,
    INDEX lng_box lng TYPE minmax GRANULARITY 1
)
ENGINE = MergeTree
ORDER BY (res, cell)
SETTINGS index_granularity = 1024, min_bytes_for_wide_part = 1073741824
""",
    export="""
SELECT res, cell, lat, lng, n, median_ppsqm, p25_ppsqm, p75_ppsqm, median_price,
       median_surface, n_maison, n_appart, median_ppsqm_maison, median_ppsqm_appart,
       last_year, commune, code_commune, h3_cell_to_boundary_wkt(cell) AS wkt
FROM dvf_h3
""",
    extensions=(("h3", True),),
)

TABLES: tuple[Table, ...] = (DVF_H3,)
