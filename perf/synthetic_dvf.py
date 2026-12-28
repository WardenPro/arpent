#!/usr/bin/env python3
"""A synthetic `dvf.duckdb` of a realistic size, for benchmarks without the real file.

    .venv/bin/python perf/synthetic_dvf.py /tmp/bench/dvf.duckdb

Sales are drawn around 6 000 made-up towns spread over mainland France, with
Zipf-like weights: a few big cities whose sales scatter over kilometres, a long
tail of villages. Then the real builder (`docker/dvf/build_h3.py`) aggregates
them, so `dvf_h3` has the shape, the index and the column types of production.
Deterministic: same DuckDB version, same file.

The real file holds about 7.2 M sales and 632 k cells at resolution 10. The
default here, 4 M usable sales snapped to a 220 m grid, gives about as many.

Without the DuckDB `h3` extension (no network), the Python substitutes of
`tests/h3_shim.py` are used, as in the test suite: slower, same cell ids.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "docker" / "dvf"))

TOWNS = 6000

DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
)
"""

# One thread and a fixed seed: `random()` is then the same sequence every run.
GENERATE = """
CREATE TEMP TABLE towns AS
SELECT i AS town, 42.5 + 8.5 * random() AS lat, -4.5 + 12.5 * random() AS lng,
       1.0 / pow(i, 0.9) AS w, 900 + 7000 * pow(random(), 3) AS ppsqm
FROM range(1, {towns} + 1) t(i);

INSERT INTO dvf
WITH sized AS (
    SELECT *, greatest(1, round({sales} * w / (SELECT sum(w) FROM towns)))::BIGINT AS sales,
           0.3 + 5.0 * sqrt(w) AS sigma_km
    FROM towns
), drawn AS (
    SELECT town, lat, lng, ppsqm, sigma_km, unnest(range(sales)) AS k,
           random() AS u1, random() AS u2, random() AS u3, random() AS u4,
           random() AS u5, random() AS u6
    FROM sized
)
SELECT DATE '2020-01-01' + CAST(floor(u5 * 1826) AS INTEGER) AS date_mutation,
       year(DATE '2020-01-01' + CAST(floor(u5 * 1826) AS INTEGER)) AS year,
       'Vente' AS nature_mutation,
       round(ppsqm * exp(0.35 * (u3 - 0.5)) * (20 + round(160 * u4))) AS valeur_fonciere,
       lpad(town::VARCHAR, 5, '0') AS code_commune,
       'Ville ' || town AS nom_commune,
       'RUE ' || (k % 97) AS adresse_nom_voie,
       -- A street number of its own: the builder drops multi-lot mutations.
       (town * 1000000 + k)::VARCHAR AS adresse_numero,
       CASE WHEN u6 < 0.55 THEN 'Appartement' ELSE 'Maison' END AS type_local,
       20 + round(160 * u4) AS surface_reelle_bati,
       NULL AS surface_terrain,
       -- Snapped to a grid of about 220 m: sales pile up on addresses, as the
       -- real ones do, instead of each landing in a cell of its own.
       round((lng + sigma_km / (111.0 * cos(radians(lat)))
              * sqrt(-2 * ln(u1 + 1e-12)) * sin(2 * pi() * u2)) / 0.003) * 0.003 AS longitude,
       round((lat + sigma_km / 111.0
              * sqrt(-2 * ln(u1 + 1e-12)) * cos(2 * pi() * u2)) / 0.002) * 0.002 AS latitude,
       round(ppsqm * exp(0.35 * (u3 - 0.5)), 2) AS price_per_sqm
FROM drawn;
"""


def h3_ready() -> str:
    """Make `h3_*` callable in DuckDB: the extension, else the test substitutes."""
    import duckdb

    from arpent.duckdb_ext import ExtensionUnavailable, load_extension

    try:
        con = duckdb.connect()
        load_extension(con, "h3", community=True)
        con.close()
        return "extension DuckDB h3"
    except ExtensionUnavailable:
        from tests import h3_shim

        real_connect = duckdb.connect
        duckdb.connect = lambda *a, **kw: h3_shim._Connection(real_connect(*a, **kw))
        return "substituts Python de tests/h3_shim.py (pas d'extension h3 : pas de réseau)"


def build(path: Path, sales: int) -> None:
    import build_h3
    import duckdb

    path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (path, path.with_name(path.name + ".wal")):
        stale.unlink(missing_ok=True)
    started = time.monotonic()
    con = duckdb.connect(str(path))
    con.execute("SET threads = 1")
    con.execute("SELECT setseed(0.42)")
    con.execute(DDL)
    con.execute(GENERATE.format(towns=TOWNS, sales=int(sales)))
    con.close()
    print(f"ventes générées en {time.monotonic() - started:.0f} s", flush=True)
    if build_h3.build(path) != 0:
        raise SystemExit("build_h3 a échoué")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", type=Path)
    parser.add_argument("--sales", type=int, default=4_000_000)
    args = parser.parse_args()
    print(f"h3 : {h3_ready()}", flush=True)
    build(args.path, args.sales)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
