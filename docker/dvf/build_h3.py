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

CLEAN_SQL = f"""
SELECT * FROM (
    SELECT
        latitude, longitude, price_per_sqm, valeur_fonciere,
        surface_reelle_bati, type_local, year, nom_commune, code_commune,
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
WITH clean AS ({CLEAN_SQL})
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
    any_value(nom_commune)                       AS commune,
    any_value(code_commune)                      AS code_commune
FROM clean, (VALUES (5), (6), (7), (8), (9), (10)) AS r(res)
GROUP BY 1, 2, 3, 4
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
    con.execute(BUILD_SQL)
    # Every read is "cells of resolution R inside this bbox".
    con.execute("CREATE INDEX IF NOT EXISTS dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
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
    args = ap.parse_args()
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db)


if __name__ == "__main__":
    raise SystemExit(main())
