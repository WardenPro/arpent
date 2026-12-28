#!/usr/bin/env python3
"""The sales cells of the map, DuckDB against ClickHouse, under concurrent readers.

    ARPENT_CLICKHOUSE_URL=http://user:password@127.0.0.1:8123/arpent \\
        .venv/bin/python perf/bench_cells.py --dvf /data/dvf.duckdb

`--dvf` is any `dvf.duckdb` with its `dvf_h3` grid: the real one, or the one
`perf/synthetic_dvf.py` generates. The script loads the grid into ClickHouse
first (`arpent.clickhouse.load`, a no-op when it is already there), checks that
every backend returns the same rows for every view, then times each backend at
each number of simultaneous clients.

What is timed is the read behind `arpent.web.data.cells` and nothing else
(`--what cells` adds the GeoJSON assembly, identical for all backends). A
last table gives the CPU time a request costs on each backend, which a busy
machine does not blur as it blurs the latencies:

    duckdb          `data._sales_cells`, as the site calls it
    duckdb-curseur  the same SQL on one DuckDB cursor per client, without the
                    lock of `duck.query`
    duckdb-wkt      the same again on a copy of the grid that stores the outline
                    of each cell, as the ClickHouse table does: what DuckDB
                    costs when the outline is not computed at each read
    duckdb-wkt-verrou  that copy read as `duck.query` reads today: one shared
                    connection, one query at a time
    duckdb-wkt-trie that copy again, its rows stored in the order of
                    (res, cell) instead of the order `build_h3.py` leaves them
                    in: what DuckDB does once its min/max per row group can
                    skip most of the grid, as ClickHouse's sorting key does
    clickhouse      `arpent.clickhouse.cells.sales_cells`, over HTTP

A view is a 1440 x 900 map centred on a cell that has sales, at one of the
zoom levels of the map (and so at its H3 resolution). `--mode threads` runs the
clients as threads of one process, which is how the API serves them today;
`--mode processes` gives each client its own process, its own DuckDB
connection and its own ClickHouse client: the engines without Python's GIL in
between.

Without the DuckDB `h3` extension (no network), the outlines are computed by
the Python substitutes of `tests/h3_shim.py`: `duckdb` and `duckdb-curseur`
then pay a Python call per cell that production does not, and the script says
so. `duckdb-wkt` is the figure to read in that case.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import random
import statistics
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import synthetic_dvf  # noqa: E402

from arpent import clickhouse, duck, opendata  # noqa: E402
from arpent.clickhouse import cells as clickhouse_cells, load as clickhouse_load  # noqa: E402
from arpent.clickhouse.tables import DVF_H3  # noqa: E402
from arpent.web import data  # noqa: E402

# Zoom levels of the views, in the proportions of a session: mostly a town and
# its streets, now and then the region or the country.
ZOOMS = (6, 9, 11, 13, 13, 15, 15, 17)
VIEWPORT = (1440, 900)
WARMUP = 20

Row = dict
View = tuple[tuple[float, float, float, float], int]

_SQL = f"""SELECT {{columns}} FROM dvf_h3
           WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
           ORDER BY n DESC, dvf_h3.cell LIMIT {data.CELL_LIMIT}"""
_COMPUTED = _SQL.format(columns=data._CELL_COLUMNS)
_STORED = _SQL.format(columns=data._CELL_COLUMNS.replace("h3_cell_to_boundary_wkt(cell)", "wkt"))

_local = threading.local()
_wkt_path = ""


def _sorted_path() -> str:
    return _wkt_path.replace(".duckdb", "_sorted.duckdb")
_shared: dict[str, object] = {}
_shared_lock = threading.Lock()


def views(count: int) -> list[View]:
    """`count` map views over cells that have sales, the same at every run."""
    centres = duck.query(
        "SELECT lat, lng FROM dvf_h3 WHERE res = 8 ORDER BY hash(cell), cell LIMIT ?", (count,))
    out = []
    for i, c in enumerate(centres):
        zoom = ZOOMS[i % len(ZOOMS)]
        degrees_per_pixel = 360.0 / (256 * 2 ** zoom)
        half_lng = VIEWPORT[0] * degrees_per_pixel / 2
        half_lat = VIEWPORT[1] * degrees_per_pixel * math.cos(math.radians(c["lat"])) / 2
        box = (c["lng"] - half_lng, c["lat"] - half_lat, c["lng"] + half_lng, c["lat"] + half_lat)
        out.append((box, data.res_for_zoom(zoom)))
    return out


def _cursor(path: str | None = None):
    """One DuckDB cursor per thread: on the site's connection, or on `path`."""
    key = f"cursor:{path}"
    if not hasattr(_local, key):
        if path is None:
            setattr(_local, key, duck.connect().cursor())
        else:
            import duckdb

            setattr(_local, key, duckdb.connect(path, read_only=True))
    return getattr(_local, key)


def _fetch(cursor, sql: str, view: View) -> list[Row]:
    (w, s, e, n), res = view
    cur = cursor.execute(sql, [res, s, n, w, e])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def _locked(view: View) -> list[Row]:
    """`duck.query` on the copy with stored outlines: its lock, its one connection."""
    with _shared_lock:
        if "con" not in _shared:
            import duckdb

            _shared["con"] = duckdb.connect(_wkt_path, read_only=True)
        return _fetch(_shared["con"], _STORED, view)


BACKENDS: dict[str, Callable[[View], list[Row]]] = {
    "duckdb": lambda view: data._sales_cells(*view),
    "duckdb-curseur": lambda view: _fetch(_cursor(), _COMPUTED, view),
    "duckdb-wkt": lambda view: _fetch(_cursor(_wkt_path), _STORED, view),
    "duckdb-wkt-verrou": _locked,
    "duckdb-wkt-trie": lambda view: _fetch(_cursor(_sorted_path()), _STORED, view),
    "clickhouse": lambda view: clickhouse_cells.sales_cells(
        clickhouse.connect(), view[0], view[1], data.CELL_LIMIT),
}


def build_wkt_copy(source: str, target: Path) -> None:
    """The grid with its outlines stored, exactly the ClickHouse table's columns."""
    import duckdb

    for stale in (target, target.with_name(target.name + ".wal")):
        stale.unlink(missing_ok=True)
    con = duckdb.connect(str(target))
    src = duck.connect()
    parquet = target.with_suffix(".parquet")
    clickhouse_load.export(src, DVF_H3, parquet)
    con.execute(f"CREATE TABLE dvf_h3 AS SELECT * FROM read_parquet('{parquet}')")
    con.execute("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
    con.close()
    # The same rows and the same index, stored in the order of (res, cell).
    in_order = Path(_sorted_path())
    for stale in (in_order, in_order.with_name(in_order.name + ".wal")):
        stale.unlink(missing_ok=True)
    con = duckdb.connect(str(in_order))
    con.execute(f"CREATE TABLE dvf_h3 AS SELECT * FROM read_parquet('{parquet}') ORDER BY res, cell")
    con.execute("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
    con.close()
    parquet.unlink()


def _client(name: str, what: str, todo: list[View], seconds: float, seed: int,
            start: threading.Event | None = None) -> list[float]:
    """One client: its views in its own order, timed after a warm-up."""
    read = BACKENDS[name]
    order = todo[:]
    random.Random(seed).shuffle(order)

    def once(view: View) -> None:
        rows = read(view)
        if what == "cells":
            data._collection(rows, view[1], "median_ppsqm", "median_ppsqm", source="dvf")

    for view in order[:WARMUP]:
        once(view)
    if start is not None:
        start.wait()
    took = []
    deadline = time.perf_counter() + seconds
    i = 0
    while True:
        began = time.perf_counter()
        if began >= deadline:
            return took
        once(order[i % len(order)])
        took.append(time.perf_counter() - began)
        i += 1


def setup(dvf: str, wkt: str) -> str:
    """Point this process at the files of the bench; how h3 is provided."""
    global _wkt_path
    h3 = synthetic_dvf.h3_ready()
    duck.DVF_DB_PATH = opendata.DVF_DB_PATH = dvf
    _wkt_path = wkt
    if not Path(duck.LISTINGS_DB).exists():
        # `duck.connect` attaches the listings file: an empty one will do here.
        import sqlite3

        empty = Path(dvf).resolve().parent / "bench_cells_listings.db"
        sqlite3.connect(empty).close()
        duck.LISTINGS_DB = empty
    return h3


def _process_client(args: tuple) -> list[float]:
    return _client(*args)


def run(name: str, what: str, todo: list[View], clients: int, seconds: float,
        mode: str) -> dict:
    if mode == "processes":
        # Fresh interpreters (spawn): no DuckDB instance or socket is inherited.
        with multiprocessing.get_context("spawn").Pool(
                clients, initializer=setup, initargs=(duck.DVF_DB_PATH, _wkt_path)) as pool:
            results = pool.map(_process_client,
                               [(name, what, todo, seconds, seed) for seed in range(clients)])
        # Each child times `seconds` after its own warm-up.
        elapsed = seconds
    else:
        results = [[] for _ in range(clients)]
        start = threading.Event()

        def work(slot: int) -> None:
            results[slot] = _client(name, what, todo, seconds, slot, start)

        threads = [threading.Thread(target=work, args=(slot,)) for slot in range(clients)]
        for t in threads:
            t.start()
        time.sleep(0.5)  # the warm-ups
        began = time.perf_counter()
        start.set()
        for t in threads:
            t.join()
        elapsed = time.perf_counter() - began
    took = sorted(t for result in results for t in result)
    cuts = statistics.quantiles(took, n=100, method="inclusive") if len(took) > 1 else took * 99
    return {
        "backend": name, "clients": clients, "requests": len(took),
        "per_second": round(len(took) / elapsed, 1),
        "p50_ms": round(cuts[49] * 1000, 2), "p95_ms": round(cuts[94] * 1000, 2),
        "p99_ms": round(cuts[98] * 1000, 2),
    }


SERVER_CPU = "SELECT value FROM system.events WHERE event = 'OSCPUVirtualTimeMicroseconds'"


def cpu_cost(name: str, todo: list[View], rounds: int = 3) -> dict:
    """CPU seconds a request costs, whatever else the machine is doing: this
    process's (DuckDB runs in it, threads included) and, for ClickHouse, the
    server's query threads. One client, every view `rounds` times."""
    read = BACKENDS[name]
    for view in todo[:WARMUP]:
        read(view)

    def server() -> float:
        if name != "clickhouse":
            return 0.0
        rows = clickhouse.connect().query(SERVER_CPU)
        return rows[0]["value"] / 1e6 if rows else 0.0

    server_before, here_before = server(), time.process_time()
    for _ in range(rounds):
        for view in todo:
            read(view)
    here, there = time.process_time() - here_before, server() - server_before
    requests = rounds * len(todo)
    return {"backend": name, "client_ms": round(here / requests * 1000, 2),
            "server_ms": round(there / requests * 1000, 2),
            "total_ms": round((here + there) / requests * 1000, 2)}


def same_rows(todo: list[View], names: list[str]) -> None:
    """Every backend, every view: the same rows, values, types and order."""
    for view in todo:
        expected = BACKENDS[names[0]](view)
        for name in names[1:]:
            got = BACKENDS[name](view)
            if got != expected or [list(map(type, r.values())) for r in got] != [
                    list(map(type, r.values())) for r in expected]:
                raise SystemExit(f"{name} et {names[0]} ne rendent pas les mêmes lignes pour {view}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dvf", required=True, help="dvf.duckdb avec sa grille dvf_h3")
    parser.add_argument("--clients", default="1,4,16,32")
    parser.add_argument("--seconds", type=float, default=8.0, help="durée mesurée par palier")
    parser.add_argument("--views", type=int, default=400)
    parser.add_argument("--mode", choices=("threads", "processes"), default="threads")
    parser.add_argument("--what", choices=("rows", "cells"), default="rows")
    parser.add_argument("--backends", default="",
                        help="ceux-là seulement, séparés par des virgules")
    parser.add_argument("--json", type=Path, help="écrire aussi les résultats dans ce fichier")
    args = parser.parse_args()

    workdir = Path(args.dvf).resolve().parent
    wkt = workdir / "bench_cells_wkt.duckdb"
    h3 = setup(args.dvf, str(wkt))
    names = ["duckdb", "duckdb-curseur", "duckdb-wkt", "duckdb-wkt-verrou", "duckdb-wkt-trie"]
    if clickhouse.enabled():
        names.append("clickhouse")
        state = clickhouse_load.load(clickhouse.connect(), duck.connect(), DVF_H3, workdir=workdir)
        version = clickhouse.connect().query("SELECT version() AS v")[0]["v"]
        print(f"ClickHouse {version} : dvf_h3 {state}")
    else:
        print(f"{clickhouse.URL_ENV} absent : DuckDB seul")
    build_wkt_copy(args.dvf, wkt)
    if args.backends:
        names = [n for n in names if n in args.backends.split(",")]

    import duckdb

    todo = views(args.views)
    sizes = [len(BACKENDS["duckdb-wkt"](view)) for view in todo]
    rows = duck.query("SELECT count(*) AS n FROM dvf_h3")[0]["n"]
    print(f"DuckDB {duckdb.__version__}, h3 : {h3}")
    print(f"{os.cpu_count()} CPU, {rows:,} cellules, {len(todo)} vues, "
          f"{statistics.mean(sizes):.0f} cellules par vue en moyenne (max {max(sizes)}), "
          f"mode {args.mode}, mesure : {args.what}, {args.seconds:g} s par palier")
    same_rows(todo, names)
    print(f"mêmes lignes, mêmes valeurs, même ordre sur les {len(todo)} vues : {', '.join(names)}")

    results = []
    print("\n| backend | clients | requêtes/s | p50 ms | p95 ms | p99 ms |")
    print("|---|---:|---:|---:|---:|---:|")
    for clients in [int(c) for c in args.clients.split(",")]:
        for name in names:
            r = run(name, args.what, todo, clients, args.seconds, args.mode)
            results.append(r)
            print(f"| {name} | {clients} | {r['per_second']:.0f} | {r['p50_ms']:.1f} | "
                  f"{r['p95_ms']:.1f} | {r['p99_ms']:.1f} |", flush=True)
    # No other reader of the ClickHouse server meanwhile: its counter is global.
    costs = [cpu_cost(name, todo) for name in names]
    print("\n| backend | CPU par requête, ce processus (ms) | serveur ClickHouse (ms) | total (ms) |")
    print("|---|---:|---:|---:|")
    for c in costs:
        print(f"| {c['backend']} | {c['client_ms']:.2f} | {c['server_ms']:.2f} | {c['total_ms']:.2f} |")
    if args.json:
        args.json.write_text(json.dumps({"mode": args.mode, "what": args.what, "h3": h3, "cells": rows,
                                         "results": results, "cpu": costs}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
