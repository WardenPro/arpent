#!/usr/bin/env python3
"""Aggregate DVF sales onto an H3 grid, one table for every zoom level.

Why H3 rather than the cadastral sections the reference UI draws: a section
is an administrative shape, so its area swings by three orders of magnitude
between a city block and a rural parcel, and a median computed on it is not
comparable to its neighbour's. H3 cells are equal-area at a given resolution
and nest 1:7, so a coarse cell is exactly the union of its children — the map
can swap resolution on zoom and the numbers still mean the same thing.

Resolutions kept, with the average edge length H3 reports:

    5   9.9 km    region
    6   3.7 km    agglomeration
    7   1.4 km    town / district
    8   531 m     neighbourhood   <- the ~500 m grid the detector uses
    9   201 m     street block
    10   76 m     building cluster

Rows are filtered exactly like `arpent.market`: same multi-lot mutation
exclusion, same €/m² sanity band. A cell median shown on the map and a cohort
median used to score a listing must come from the same population, otherwise
the map contradicts the ranking.

Run after build_dvf.py:

    python docker/dvf/build_h3.py .cache/dvf/dvf.duckdb
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from pathlib import Path

import duckdb

RESOLUTIONS = (5, 6, 7, 8, 9, 10)

# Kept in sync with arpent.market — see the module docstring there for
# why each bound exists.
PPSQM_MIN, PPSQM_MAX = 200.0, 30_000.0
MUTATION_KEY = (
    "date_mutation, valeur_fonciere, code_commune, "
    "adresse_nom_voie, adresse_numero"
)

# The order the rows are stored in. Every read is "the cells of resolution R
# inside this box", and DuckDB keeps the min and max of each column for every
# row group (122 880 rows): it skips the row groups whose range the filter
# cannot match. A GROUP BY leaves the cells in the order of their hashes, so
# every row group held every resolution and every part of France, and a map
# view read all of them. An H3 id sorts along the hierarchy of the grid, so
# cells that are neighbours on the map are neighbours in the file: a view of
# a town reads the row groups of its resolution and of its corner of France.
# Measured on the whole of France (perf/bench_layout.py): 10 times less CPU
# for a map view.
ORDER = "res, cell"
# Written on the table once it is in that order, for `arpent-init` to tell a
# file built before this from one that is (arpent/bootstrap.py). CREATE OR
# REPLACE drops it, so a table rewritten by anything else loses its mark.
MARK = f"rows ordered by {ORDER}"


def _sibling(name: str):
    """A script of this directory, loaded by path: it is not a package, and
    these scripts are themselves loaded by path (build_dvf.py, arpent-init)."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The name of each commune, the same as the site's (arpent/commune_names.py).
# Counted in a statement of its own, before the grid: in one query with it, the
# two passes over the sales ran at once and the memory of one added to the other's.
_names = _sibling("build_names")
NAMES_SQL = f"CREATE OR REPLACE TEMP TABLE commune_names AS {_names.reference_names_sql()}"
_CELL_CODE = _names.most_sales_code("cells.codes")

CLEAN_SQL = f"""
SELECT * FROM (
    SELECT
        latitude, longitude, price_per_sqm, valeur_fonciere,
        surface_reelle_bati, type_local, year, code_commune,
        count(*) OVER (PARTITION BY {MUTATION_KEY}) AS lots
    FROM dvf
    WHERE latitude IS NOT NULL AND longitude IS NOT NULL
      AND price_per_sqm BETWEEN {PPSQM_MIN} AND {PPSQM_MAX}
      AND type_local IN ('Appartement', 'Maison')
      AND surface_reelle_bati > 0
) WHERE lots = 1
"""

BUILD_SQL = f"""
CREATE OR REPLACE TABLE dvf_h3 AS
WITH clean AS ({CLEAN_SQL}),
cells AS (
SELECT
    r.res::UTINYINT                              AS res,
    h3_latlng_to_cell(latitude, longitude, r.res) AS cell,
    h3_cell_to_lat(h3_latlng_to_cell(latitude, longitude, r.res)) AS lat,
    h3_cell_to_lng(h3_latlng_to_cell(latitude, longitude, r.res)) AS lng,
    count(*)                                     AS n,
    median(price_per_sqm)                        AS median_ppsqm,
    quantile_cont(price_per_sqm, 0.25)           AS p25_ppsqm,
    quantile_cont(price_per_sqm, 0.75)           AS p75_ppsqm,
    median(valeur_fonciere)                      AS median_price,
    median(surface_reelle_bati)                  AS median_surface,
    count(*) FILTER (type_local = 'Maison')      AS n_maison,
    count(*) FILTER (type_local = 'Appartement') AS n_appart,
    median(price_per_sqm) FILTER (type_local = 'Maison')      AS median_ppsqm_maison,
    median(price_per_sqm) FILTER (type_local = 'Appartement') AS median_ppsqm_appart,
    max(year)                                    AS last_year,
    -- A cell on a border is the commune of most of its sales (build_names.py).
    histogram(code_commune)                      AS codes
FROM clean, (VALUES (5), (6), (7), (8), (9), (10)) AS r(res)
GROUP BY 1, 2, 3, 4
)
SELECT cells.* EXCLUDE (codes), names.nom_commune AS commune,
       {_CELL_CODE} AS code_commune
FROM cells LEFT JOIN commune_names AS names ON names.code_commune = {_CELL_CODE}
ORDER BY {ORDER}
"""


def _load_h3(con) -> None:
    """Make the h3 extension available, preferring the already-installed copy.

    Delegates to `arpent.duckdb_ext` when this runs from a checkout, which
    is where the LOAD-first / local-mirror handling lives. Inside the DVF
    container there is no such package — this directory is a Docker build
    context, not an installed one — so fall back to the plain upstream install.
    """
    # The checkout root is two levels up (docker/dvf/). In the builder image
    # the script sits at /app/build_h3.py, which has no such ancestor: indexing
    # it raised IndexError and the grid was silently skipped on every build.
    parents = Path(__file__).resolve().parents
    if len(parents) > 2:
        root = str(parents[2])
        if root not in sys.path:
            sys.path.insert(0, root)
    try:
        from arpent.duckdb_ext import load_extension
    except ImportError:
        con.execute("INSTALL h3 FROM community")
        con.execute("LOAD h3")
    else:
        load_extension(con, "h3", community=True)


def _mark(con) -> None:
    con.execute(f"COMMENT ON TABLE dvf_h3 IS '{MARK}'")


def is_tidy(con) -> bool:
    """Whether the grid of this file is stored in `ORDER`."""
    row = con.execute(
        "SELECT comment FROM duckdb_tables() WHERE table_name = 'dvf_h3'").fetchone()
    return row is not None and row[0] == MARK


def tidy(path: Path) -> None:
    """Rewrite the grid a file already holds in `ORDER`: the same cells, read
    faster. For a file built before the rows were ordered; no sale is read
    again and h3 is not needed. The index of that time goes with the old table."""
    con = duckdb.connect(str(path))
    try:
        con.execute(f"CREATE OR REPLACE TABLE dvf_h3 AS SELECT * FROM dvf_h3 ORDER BY {ORDER}")
        _mark(con)
    finally:
        con.close()


def build(path: Path) -> int:
    con = duckdb.connect(str(path))
    _load_h3(con)

    total = con.execute("SELECT count(*) FROM dvf").fetchone()[0]
    kept = con.execute(f"SELECT count(*) FROM ({CLEAN_SQL})").fetchone()[0]
    print(f"dvf rows      : {total:,}")
    print(f"usable sales  : {kept:,} ({kept / total:.0%} — dwellings, "
          f"single-lot, {PPSQM_MIN:.0f}-{PPSQM_MAX:.0f} €/m²)")
    if kept == 0:
        print("nothing to aggregate", file=sys.stderr)
        return 1

    t0 = time.time()
    # No index on (res, lat, lng) any more: DuckDB never read it (a rectangle
    # is a sequential scan with or without it, an ART index on several columns
    # serves no range), and it weighed nearly as much as the table.
    con.execute(NAMES_SQL)
    con.execute(BUILD_SQL)
    _mark(con)
    print(f"built in {time.time() - t0:.1f}s")

    print(f"{'res':>4} {'edge':>9} {'cells':>10} {'median €/m²':>12}")
    for res, edge, cells, med in con.execute("""
        SELECT res,
               h3_get_hexagon_edge_length_avg(res, 'm'),
               count(*),
               median(median_ppsqm)
        FROM dvf_h3 GROUP BY 1, 2 ORDER BY 1
    """).fetchall():
        unit = f"{edge / 1000:.1f} km" if edge >= 1000 else f"{edge:.0f} m"
        print(f"{res:>4} {unit:>9} {cells:>10,} {med:>12,.0f}")

    con.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--tidy", action="store_true",
                    help="only rewrite the grid already there in the order of its readers")
    args = ap.parse_args()
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    if args.tidy:
        tidy(args.db)
        return 0
    return build(args.db)


if __name__ == "__main__":
    raise SystemExit(main())
