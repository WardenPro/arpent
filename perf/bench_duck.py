"""How many map reads per second does `arpent.duck` serve to N threads at once?

    .venv/bin/python perf/bench_duck.py                       # 1, 4, 16, 32 threads
    .venv/bin/python perf/bench_duck.py --query summary --threads 1,2,4,8
    .venv/bin/python perf/bench_duck.py --query cells --sales 2000000 --sorted

The web layer runs every read through `asyncio.to_thread`, so N browsers
panning the map are N threads inside `duck.query` at the same time. This
script puts N threads on the functions those requests call, over a world
built here (synthetic sales on the real schema, the grid built by
`docker/dvf/build_h3.py`, a listings.db of the real schema), and prints the
throughput and the latency of each level.

It only goes through the public read path (`arpent.web.data`), so the same
file measures any revision of `duck.py`: check out the one to compare with,
run it again on the same `--dir`.

`--sales` sets the size of the world, at a constant density: more sales are a
wider region, of which a read still asks for one town. `--sorted` rewrites the
grid table ordered by `(res, cell)` in the bench's own file, to measure a read
that no longer has to scan the whole table to find its window.

What each `--query` runs, and what bounds it:

    cells     the mesh (`data.cells`): up to 4 000 rows and their outlines.
    grid      the same rows without `h3_cell_to_boundary_wkt`: what `cells`
              costs DuckDB once the outline is not a Python function.
    summary   the cockpit (`data.summary`): two aggregates, a handful of rows.
              Almost all of its time is inside DuckDB.
    listings  the ads in view (`data.listings`, unscored): the SQLite file
              read through DuckDB's scanner.
    view      one pan of the map: summary, then cells, then listings.
    markets   the local reference of a page of ads (`market.local_markets_sync`,
              40 flats): one read of the sales, the way `opendata` hands it out.
    scored    the ads in view with their score (`data.listings`): `listings`,
              plus one `markets` per type of property.
    handout   a reference read that reads one constant: what it costs to be
              handed the DVF file and to give it back, without the query.

`--reference-only` closes the map's connection before measuring: the state of
a process that never reads the map (the MCP server), where nothing else keeps
the DVF file open between two reference reads.

Without the real `h3` extension (no network) the grid functions are the Python
substitutes of tests/h3_shim.py: `cells` then calls Python once per row, under
the GIL, and stops scaling with the threads. `grid` is there to tell that
apart from DuckDB's own limit; the figure that counts for `cells` is the one
of a machine that has the extension. The header of the output says which ran.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import random
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402
import pytest  # noqa: E402 — MonkeyPatch, for the shim's patching API

from arpent import duck, market, opendata, store  # noqa: E402
from arpent.web import data  # noqa: E402
from tests import h3_shim  # noqa: E402

# A metropolitan area for `DENSITY` sales, wider in proportion for more: the
# sales and the ads are drawn inside the box, and every read asks for a
# city-sized window of it.
CENTER_LNG, CENTER_LAT = -0.60, 44.825
SPAN_LNG, SPAN_LAT = 0.70, 0.45
DENSITY = 300_000
VIEW_W, VIEW_H = 0.20, 0.12          # a town on screen, around zoom 12
VIEW_RES = 8
# West, south, east, north of the world in use; read from its sales.
BOX = (0.0, 0.0, 0.0, 0.0)


def box(sales: int) -> tuple[float, float, float, float]:
    side = max(1.0, sales / DENSITY) ** 0.5
    return (CENTER_LNG - SPAN_LNG * side / 2, CENTER_LAT - SPAN_LAT * side / 2,
            CENTER_LNG + SPAN_LNG * side / 2, CENTER_LAT + SPAN_LAT * side / 2)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def build_dvf(path: Path, sales: int, sort: bool) -> None:
    """`sales` flats and houses on the real schema, then the real grid build."""
    west, south, east, north = box(sales)
    con = duckdb.connect(str(path))
    _load("build_dvf")._init_schema(con)
    con.execute("SELECT setseed(0.42)")
    # One street number per row: the grid drops multi-lot sales, and rows
    # sharing a date, a price and an address would be read as one.
    con.execute(
        f"""INSERT INTO dvf BY NAME
            SELECT DATE '2020-01-01' + (random() * 1800)::INTEGER AS date_mutation,
                   2020 + (i % 5)::INTEGER AS year, 'Vente' AS nature_mutation,
                   surface * ppsqm AS valeur_fonciere, i::VARCHAR AS adresse_numero,
                   'RUE DU BANC' AS adresse_nom_voie, '33000' AS code_postal,
                   (33000 + i % 60)::VARCHAR AS code_commune,
                   'Commune ' || (i % 60) AS nom_commune, '33' AS code_departement,
                   CASE WHEN i % 3 = 0 THEN 'Maison' ELSE 'Appartement' END AS type_local,
                   surface AS surface_reelle_bati,
                   {west} + random() * {east - west} AS longitude,
                   {south} + random() * {north - south} AS latitude,
                   ppsqm AS price_per_sqm
            FROM (SELECT range AS i, 25 + random() * 120 AS surface,
                         1500 + random() * 5000 AS ppsqm FROM range({int(sales)}))""")
    con.close()
    if _load("build_h3").build(path) != 0:
        raise SystemExit("the grid build failed")
    if sort:
        con = duckdb.connect(str(path))
        con.execute("DROP INDEX IF EXISTS dvf_h3_res_bbox")
        con.execute("CREATE OR REPLACE TABLE dvf_h3 AS SELECT * FROM dvf_h3 ORDER BY res, cell")
        con.execute("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
        con.close()


def build_listings(path: Path, ads: int, sales: int) -> None:
    west, south, east, north = box(sales)
    rng = random.Random(7)
    now = int(time.time())
    rows = [(
        f"b{i}", "leboncoin", "for_sale", rng.choice(["apartment", "house"]),
        rng.uniform(20, 150), rng.randint(1, 6), rng.choice("ABCDEFG"),
        rng.uniform(40_000, 400_000), rng.choice(["private", "pro"]),
        f"Bien {i}", f"https://example.test/b{i}",
        rng.uniform(south, north), rng.uniform(west, east),
        "33000", "Bordeaux", "33", "33063", now - rng.randint(0, 90) * 86400, now,
        "balcon parking lumineux calme " * 10,
    ) for i in range(ads)]
    conn = sqlite3.connect(path)
    conn.executescript(store._SCHEMA)
    conn.executemany(
        """INSERT INTO listings (id, site, kind, property_type, surface, rooms, dpe, price,
               seller_kind, title, url, lat, lng, zipcode, city, department, insee_code,
               first_seen_at, last_seen_at, description)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    store._read_sales(conn)  # `upsert_listings` does it as it writes the ads
    conn.commit()
    conn.close()


def world(workdir: Path, sales: int, ads: int, sort: bool = False) -> None:
    """Build the two files once per `workdir`, then point `duck` at them."""
    global BOX
    dvf, listings = workdir / "dvf.duckdb", workdir / "listings.db"
    if not (dvf.exists() and listings.exists()):
        for stale in (dvf, listings):
            stale.unlink(missing_ok=True)
        t0 = time.perf_counter()
        build_dvf(dvf, sales, sort)
        build_listings(listings, ads, sales)
        print(f"world built in {time.perf_counter() - t0:.0f} s in {workdir}", flush=True)
    duck.DVF_DB_PATH = opendata.DVF_DB_PATH = str(dvf)
    duck.LISTINGS_DB = listings
    duck.close()
    found = duck.query("SELECT min(longitude) AS w, min(latitude) AS s, "
                       "max(longitude) AS e, max(latitude) AS n FROM dvf")[0]
    BOX = (found["w"], found["s"], found["e"], found["n"])


def _view(rng: random.Random) -> tuple[float, float, float, float]:
    west, south, east, north = BOX
    w = rng.uniform(west, east - VIEW_W)
    s = rng.uniform(south, north - VIEW_H)
    return w, s, w + VIEW_W, s + VIEW_H


def _cells(rng: random.Random) -> None:
    data.cells(_view(rng), VIEW_RES)


_GRID_COLUMNS = data._CELL_COLUMNS.replace("h3_cell_to_boundary_wkt(cell) AS wkt,", "")
assert _GRID_COLUMNS != data._CELL_COLUMNS, "the mesh no longer selects its outline this way"


def _grid(rng: random.Random) -> None:
    w, s, e, n = _view(rng)
    duck.query(
        f"""SELECT {_GRID_COLUMNS} FROM dvf_h3
            WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
            ORDER BY n DESC LIMIT {data.CELL_LIMIT}""",
        (VIEW_RES, s, n, w, e))


def _summary(rng: random.Random) -> None:
    data.summary(_view(rng), VIEW_RES)


def _listings(rng: random.Random) -> None:
    data.listings(_view(rng), "for_sale", scored=False)


def _pan(rng: random.Random) -> None:
    bbox = _view(rng)
    data.summary(bbox, VIEW_RES)
    data.cells(bbox, VIEW_RES)
    data.listings(bbox, "for_sale", scored=False)


PAGE = 40  # ads priced in one call


def _markets(rng: random.Random) -> None:
    w, s, e, n = _view(rng)
    page = [market.Candidate(key=str(i), lat=rng.uniform(s, n), lng=rng.uniform(w, e),
                             surface=rng.uniform(25, 120)) for i in range(PAGE)]
    if not market.local_markets_sync(page, property_type="apartment"):
        raise SystemExit("no local reference in this world: the read measured nothing")


def _scored(rng: random.Random) -> None:
    data.listings(_view(rng), "for_sale")


def _handout(rng: random.Random) -> None:
    with closing(opendata._open_duckdb()) as con:
        con.execute("SELECT 1").fetchall()


QUERIES: dict[str, Callable[[random.Random], None]] = {
    "cells": _cells, "grid": _grid, "summary": _summary, "listings": _listings, "view": _pan,
    "markets": _markets, "scored": _scored, "handout": _handout,
}


def run(read: Callable[[random.Random], None], threads: int, seconds: float) -> dict:
    """`threads` threads calling `read` back to back for `seconds`."""
    latencies: list[list[float]] = [[] for _ in range(threads)]
    errors: list[BaseException] = []
    start = threading.Barrier(threads + 1)
    stop = threading.Event()

    def worker(n: int) -> None:
        rng = random.Random(1000 + n)
        mine = latencies[n]
        start.wait()
        while not stop.is_set():
            t0 = time.perf_counter()
            try:
                read(rng)
            except BaseException as e:  # noqa: BLE001 — reported, never swallowed
                errors.append(e)
                return
            mine.append(time.perf_counter() - t0)

    pool = [threading.Thread(target=worker, args=(n,), daemon=True) for n in range(threads)]
    for t in pool:
        t.start()
    start.wait()
    t0 = time.perf_counter()
    time.sleep(seconds)
    stop.set()
    for t in pool:
        t.join()
    elapsed = time.perf_counter() - t0
    if errors:
        raise errors[0]
    done = sorted(ms for per_thread in latencies for ms in per_thread)
    return {
        "threads": threads,
        "calls": len(done),
        "per_s": len(done) / elapsed,
        "p50_ms": statistics.median(done) * 1000,
        "p95_ms": done[max(0, int(len(done) * 0.95) - 1)] * 1000,
        "max_ms": done[-1] * 1000,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--query", choices=sorted(QUERIES), default="view")
    parser.add_argument("--threads", default="1,4,16,32",
                        help="levels of concurrency, comma-separated")
    parser.add_argument("--seconds", type=float, default=5.0, help="per level")
    parser.add_argument("--sales", type=int, default=300_000, help="DVF rows of the world")
    parser.add_argument("--ads", type=int, default=20_000, help="listings of the world")
    parser.add_argument("--sorted", action="store_true",
                        help="rewrite the grid table ordered by (res, cell)")
    parser.add_argument("--dir", type=Path, default=None,
                        help="where the world lives; built once, then reused")
    parser.add_argument("--duckdb-threads", type=int, default=None,
                        help="SET threads on the shared instance (default: DuckDB's own)")
    parser.add_argument("--reference-only", action="store_true",
                        help="close the map's connection before measuring")
    args = parser.parse_args()

    shim = h3_shim.install(pytest.MonkeyPatch())
    name = f"arpent-bench-duck-{args.sales}-{args.ads}" + ("-sorted" if args.sorted else "")
    workdir = args.dir or Path(tempfile.gettempdir()) / name
    workdir.mkdir(parents=True, exist_ok=True)
    world(workdir, args.sales, args.ads, args.sorted)

    read = QUERIES[args.query]
    if args.duckdb_threads:
        duck.query(f"SET threads = {int(args.duckdb_threads)}")
    read(random.Random(0))  # opens the connection, loads the extensions
    settings = duck.query(
        "SELECT current_setting('threads') AS threads, version() AS version, "
        "(SELECT count(*) FROM dvf) AS sales, (SELECT count(*) FROM dvf_h3) AS cells, "
        "(SELECT count(*) FROM lbc.listings) AS ads")[0]
    print(f"query={args.query}  duckdb {settings['version']}  threads={settings['threads']}  "
          f"cpus={len(os.sched_getaffinity(0))}  h3={'python substitute' if shim else 'extension'}")
    print(f"world: {settings['sales']:,} sales, {settings['cells']:,} cells, "
          f"{settings['ads']:,} ads")
    print(f"{'threads':>7} {'calls/s':>9} {'p50 ms':>8} {'p95 ms':>8} {'max ms':>8}")
    for level in (int(n) for n in args.threads.split(",")):
        if args.reference_only:
            duck.close()
        run(read, level, min(1.0, args.seconds))  # warm the buffers at this level
        got = run(read, level, args.seconds)
        print(f"{got['threads']:>7} {got['per_s']:>9.1f} {got['p50_ms']:>8.1f} "
              f"{got['p95_ms']:>8.1f} {got['max_ms']:>8.1f}", flush=True)
    duck.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
