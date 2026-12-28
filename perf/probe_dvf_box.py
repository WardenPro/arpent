#!/usr/bin/env python3
"""A probe for the plan (docs/PLAN-CLICKHOUSE.md), not a benchmark of the site:
would the `dvf` table gain from ClickHouse on the question the site asks it
most, "the sales around this point, their median per year"?

    ARPENT_CLICKHOUSE_URL=http://user:password@127.0.0.1:8123/arpent \\
        .venv/bin/python perf/probe_dvf_box.py --dvf /data/dvf.duckdb

It copies `dvf` into a scratch ClickHouse table (`probe_dvf`, dropped at the
end unless `--keep`), then:

  1. asks both engines the same boxes and checks they agree (years, counts,
     medians), which pins the quantile function and the window semantics a
     port of `arpent/market.py` would rely on;
  2. checks that ClickHouse's `geoToH3` puts every sale in the cell DuckDB put
     it in, at the six resolutions of the map: the grid `dvf_h3` holds;
  3. times the question on each engine, alone and with 16 clients.

The SQL is a reduction of `market.yearly_prices` (box, one sale per mutation,
median per year), not its text: no port is shipped here.
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import synthetic_dvf  # noqa: E402

from arpent import clickhouse  # noqa: E402
from arpent.clickhouse import load as clickhouse_load  # noqa: E402

COLUMNS = ("date_mutation, year, valeur_fonciere, code_commune, adresse_nom_voie, "
           "adresse_numero, type_local, surface_reelle_bati, longitude, latitude, price_per_sqm")

# Sorted along the H3 hierarchy at resolution 7 (cells of about 5 km2): the
# sales of a neighbourhood are neighbours on disk, as in `dvf_h3`, and the two
# minmax indexes cut a box on both axes.
DDL = """
CREATE TABLE probe_dvf (
    date_mutation Nullable(Date32),
    year Nullable(Int32),
    valeur_fonciere Nullable(Float64),
    code_commune Nullable(String),
    adresse_nom_voie Nullable(String),
    adresse_numero Nullable(String),
    type_local LowCardinality(Nullable(String)),
    surface_reelle_bati Nullable(Float64),
    longitude Nullable(Float64),
    latitude Nullable(Float64),
    price_per_sqm Nullable(Float64),
    cell7 UInt64 MATERIALIZED ifNull(geoToH3(latitude, longitude, 7), 0),
    INDEX lat_box latitude TYPE minmax GRANULARITY 1,
    INDEX lng_box longitude TYPE minmax GRANULARITY 1
)
ENGINE = MergeTree
ORDER BY (cell7, ifNull(date_mutation, toDate32('1970-01-01')))
SETTINGS index_granularity = 2048
"""

BOX = """latitude BETWEEN {s} AND {n} AND longitude BETWEEN {w} AND {e}
      AND price_per_sqm BETWEEN 200 AND 30000 AND type_local IN ('Appartement', 'Maison')"""
NEAR = """
WITH near AS (
    SELECT price_per_sqm AS value, year,
           count(*) OVER (PARTITION BY date_mutation, valeur_fonciere, code_commune,
                                       adresse_nom_voie, adresse_numero) AS lots
    FROM {table} WHERE """ + BOX + """
)
SELECT year, count(*) AS n, {median} AS median FROM near WHERE lots = 1
GROUP BY year ORDER BY year
"""
DUCK = NEAR.format(table="dvf", median="median(value)", s="?", n="?", w="?", e="?")
CLICK = NEAR.format(table="probe_dvf", median="quantileExactInclusive(0.5)(value)",
                    s="{s:Float64}", n="{n:Float64}", w="{w:Float64}", e="{e:Float64}")

# The grid as build_h3.py computes it, recomputed by ClickHouse from the sales.
GRID = """
CREATE TABLE probe_grid ENGINE = MergeTree ORDER BY (res, cell) AS
SELECT toInt64(res) AS res, assumeNotNull(cell) AS cell, toInt64(count()) AS n FROM (
    SELECT arrayJoin([5, 6, 7, 8, 9, 10]) AS res, geoToH3(latitude, longitude, toUInt8(res)) AS cell
    FROM (
        SELECT latitude, longitude,
               count(*) OVER (PARTITION BY date_mutation, valeur_fonciere, code_commune,
                                           adresse_nom_voie, adresse_numero) AS lots
        FROM probe_dvf
        WHERE latitude IS NOT NULL AND longitude IS NOT NULL AND price_per_sqm BETWEEN 200 AND 30000
          AND type_local IN ('Appartement', 'Maison') AND surface_reelle_bati > 0
    ) WHERE lots = 1
) GROUP BY res, cell
"""
GRID_DIFF = """
SELECT countIf(theirs.n = 0) AS only_duckdb, countIf(ours.n = 0) AS only_clickhouse,
       countIf(ours.n != theirs.n AND ours.n != 0 AND theirs.n != 0) AS other_count, count() AS cells
FROM (SELECT toInt64(res) AS res, cell, n FROM dvf_h3) AS ours
FULL JOIN probe_grid AS theirs ON ours.res = theirs.res AND ours.cell = theirs.cell
"""


def boxes(con, count: int, half: float) -> list[tuple[float, float, float, float]]:
    """(south, north, west, east) around `count` places that have sales."""
    rows = con.execute("SELECT lat, lng FROM dvf_h3 WHERE res = 8 ORDER BY hash(cell), cell LIMIT ?",
                       [count]).fetchall()
    return [(lat - half, lat + half, lng - half * 1.5, lng + half * 1.5) for lat, lng in rows]


def timed(ask, todo: list, clients: int, seconds: float) -> tuple[float, float, float]:
    """(requests/s, p50 ms, p95 ms) of `ask(box)` from `clients` threads."""
    took: list[list[float]] = [[] for _ in range(clients)]
    start = threading.Event()

    def work(slot: int) -> None:
        for box in todo[:5]:
            ask(box)
        start.wait()
        deadline, i = time.perf_counter() + seconds, slot
        while (began := time.perf_counter()) < deadline:
            ask(todo[i % len(todo)])
            took[slot].append(time.perf_counter() - began)
            i += 7

    threads = [threading.Thread(target=work, args=(slot,)) for slot in range(clients)]
    for t in threads:
        t.start()
    time.sleep(1.0)
    began = time.perf_counter()
    start.set()
    for t in threads:
        t.join()
    flat = sorted(t for one in took for t in one)
    cuts = statistics.quantiles(flat, n=100, method="inclusive")
    return len(flat) / (time.perf_counter() - began), cuts[49] * 1000, cuts[94] * 1000


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dvf", required=True)
    parser.add_argument("--boxes", type=int, default=200)
    parser.add_argument("--half", type=float, default=0.02, help="half-height of a box, in degrees")
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--keep", action="store_true", help="leave probe_dvf in ClickHouse")
    args = parser.parse_args()

    import duckdb

    print("h3 :", synthetic_dvf.h3_ready())
    workdir = Path(args.dvf).resolve().parent
    con = duckdb.connect(args.dvf, read_only=True)
    client = clickhouse.connect()
    parquet = workdir / "probe_dvf.parquet"
    try:
        con.execute(f"COPY (SELECT {COLUMNS} FROM dvf) TO '{parquet}' (FORMAT parquet, COMPRESSION zstd)")
        client.command("DROP TABLE IF EXISTS probe_dvf SYNC")
        client.command(DDL)
        began = time.perf_counter()
        client.insert(f"INSERT INTO probe_dvf ({COLUMNS}) FORMAT Parquet", clickhouse_load._chunks(parquet))
        client.command("OPTIMIZE TABLE probe_dvf FINAL")
        sales = client.query("SELECT count() AS n FROM probe_dvf")[0]["n"]
        assert sales == con.execute("SELECT count(*) FROM dvf").fetchone()[0]
        print(f"{sales:,} ventes chargées et fusionnées en {time.perf_counter() - began:.0f} s")
    finally:
        parquet.unlink(missing_ok=True)

    todo = boxes(con, args.boxes, args.half)

    def from_duck(box, cursor=None):
        return (cursor or con).execute(DUCK, list(box)).fetchall()

    def from_click(box):
        rows = client.query(CLICK, dict(zip("snwe", box, strict=True)))
        return [(r["year"], r["n"], r["median"]) for r in rows]

    seen = 0
    for box in todo:
        ours, theirs = from_duck(box), from_click(box)
        same = len(ours) == len(theirs) and all(
            a[:2] == b[:2] and math.isclose(a[2], b[2], rel_tol=1e-12) for a, b in zip(ours, theirs, strict=True))
        if not same:
            raise SystemExit(f"les deux moteurs divergent pour {box} :\n  DuckDB     {ours}\n  ClickHouse {theirs}")
        seen += sum(n for _, n, _ in ours)
    print(f"mêmes années, mêmes comptes, mêmes médianes sur {len(todo)} zones "
          f"({seen / len(todo):.0f} ventes retenues par zone en moyenne)")

    if client.query(clickhouse_load.EXISTS, {"name": "dvf_h3"})[0]["n"]:
        client.command("DROP TABLE IF EXISTS probe_grid SYNC")
        client.command(GRID)
        diff = client.query(GRID_DIFF)[0]
        client.command("DROP TABLE IF EXISTS probe_grid SYNC")
        print(f"grille recalculée par geoToH3 : {diff['cells']:,} cellules, {diff['only_duckdb']} que DuckDB "
              f"seul a, {diff['only_clickhouse']} que ClickHouse seul a, {diff['other_count']} au compte différent")

    # The generated file holds its sales in no order at all, which real DVF
    # does not: Etalab publishes a file per year, a department after the
    # other, and DuckDB's min/max per row group then skips most of a year. A
    # copy sorted by year, then by 1-degree square, stands for that.
    sorted_path = workdir / "probe_dvf_sorted.duckdb"
    sorted_path.unlink(missing_ok=True)
    con.execute(f"COPY (SELECT * FROM dvf ORDER BY year, floor(latitude), floor(longitude), date_mutation) "
                f"TO '{parquet}' (FORMAT parquet)")
    by_year = duckdb.connect(str(sorted_path))
    by_year.execute(f"CREATE TABLE dvf AS SELECT * FROM read_parquet('{parquet}')")
    parquet.unlink()
    # And a copy sorted by place alone, squares of 0.1 degree (about 10 km):
    # what DuckDB does with the layout the ClickHouse table was given.
    tiles_path = workdir / "probe_dvf_tiles.duckdb"
    tiles_path.unlink(missing_ok=True)
    con.execute(f"COPY (SELECT * FROM dvf ORDER BY floor(latitude * 10), floor(longitude * 10), date_mutation) "
                f"TO '{parquet}' (FORMAT parquet)")
    by_place = duckdb.connect(str(tiles_path))
    by_place.execute(f"CREATE TABLE dvf AS SELECT * FROM read_parquet('{parquet}')")
    parquet.unlink()
    local = threading.local()

    def duck_thread(source, key):
        def ask(box):
            if not hasattr(local, key):
                setattr(local, key, source.cursor())
            return from_duck(box, getattr(local, key))
        return ask

    engines = (("duckdb, ventes sans ordre", duck_thread(con, "unsorted")),
               ("duckdb, ventes par année puis par carré de 1°", duck_thread(by_year, "sorted")),
               ("duckdb, ventes par carré de 0,1°", duck_thread(by_place, "tiles")),
               ("clickhouse", from_click))
    for box in todo[:50]:
        assert engines[1][1](box) == engines[2][1](box) == from_duck(box)
    print("\n| moteur | clients | requêtes/s | p50 ms | p95 ms |\n|---|---:|---:|---:|---:|")
    for clients in (1, 16):
        for name, ask in engines:
            per_second, p50, p95 = timed(ask, todo, clients, args.seconds)
            print(f"| {name} | {clients} | {per_second:.0f} | {p50:.1f} | {p95:.1f} |", flush=True)
    by_year.close()
    by_place.close()
    sorted_path.unlink()
    tiles_path.unlink()
    if not args.keep:
        client.command("DROP TABLE IF EXISTS probe_dvf SYNC")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
