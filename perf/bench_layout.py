#!/usr/bin/env python3
"""What the order of the rows of `dvf` and `dvf_h3` costs the queries that read them.

DuckDB keeps the min and max of each column for every row group (122 880
rows). A filter skips the row groups that cannot match, so a query "the cells
of this rectangle" reads a few of them when neighbours on the map are
neighbours in the file, and all of them otherwise. This script measures that
on a real `dvf.duckdb`, with the statements the site really sends:

    # 1. the statements, recorded while the site's own functions run
    .venv/bin/python perf/bench_layout.py workload --dvf base/dvf.duckdb --out work.pickle
    # 2. the same table written in several orders, one file each
    .venv/bin/python perf/bench_layout.py variants --dvf base/dvf.duckdb --table dvf_h3 --out v/
    # 3. every statement on every file: same answers? how long? how many per second?
    .venv/bin/python perf/bench_layout.py run --workload work.pickle --table dvf_h3 v/dvf_h3-*.duckdb
    # the plan of a map view on one file
    .venv/bin/python perf/bench_layout.py plan --workload work.pickle v/dvf_h3-construit.duckdb

`workload` calls the functions of `arpent` (the map, the market around a
point, the commune sheets, the MCP tools) on places drawn among the cells that
have sales, in proportion to their sales, and keeps every statement that names
`dvf` or `dvf_h3`: nothing is typed again here, so the bench follows the code.

Without the DuckDB `h3` extension (no network), `h3_*` are the Python
substitutes of `tests/h3_shim.py`, called once per row: they would dominate
the timings and production does not pay them. `run` and `plan` therefore time
a form of each statement that does not call them (`portable`): the outline of
a cell is left out, the cells of a point are computed beforehand, and the
sales of a cell are those of its bounding box. The scan, the filters, the
sort and the aggregates, which are what the order of the rows changes, are
untouched. The answers are compared on that same form.

`run` reads each file as the site does once `duck.query` gives a cursor to
each request: one connection, one cursor per client thread. `--lock` puts one
lock around every statement instead, as `duck.query` did before.
"""
from __future__ import annotations

import argparse
import math
import os
import pickle  # nosec B403 — a file this script wrote itself
import re
import statistics
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TABLES = re.compile(r"\b(?:FROM|JOIN)\s+(dvf_h3|dvf)\b", re.IGNORECASE)
# Zoom levels of the map views, in the proportions of a session: mostly a town
# and its streets, now and then the region or the country.
ZOOMS = (6, 9, 11, 13, 13, 15, 15, 17)
VIEWPORT = (1440, 900)

Statement = tuple[str, list]

# ---------------------------------------------------------------- the orders
#
# Each candidate order of a table, as the ORDER BY that writes it. `None` is
# the order the builder leaves today.

# Bits of x and y interleaved (a Z-order curve) over a 0.001 degree grid:
# places close on the map are mostly close in the file, on both axes at once.
_SPREAD = "v"
for _shift, _mask in ((16, 0x0000FFFF0000FFFF), (8, 0x00FF00FF00FF00FF),
                      (4, 0x0F0F0F0F0F0F0F0F), (2, 0x3333333333333333),
                      (1, 0x5555555555555555)):
    _SPREAD = f"(({_SPREAD} | ({_SPREAD} << {_shift})) & {_mask}::UBIGINT)"
MACROS = (
    f"CREATE OR REPLACE TEMP MACRO spread(v) AS {_SPREAD}",
    "CREATE OR REPLACE TEMP MACRO zorder(lat, lng) AS "
    "spread(floor((lng + 180) * 1000)::UBIGINT) | (spread(floor((lat + 90) * 1000)::UBIGINT) << 1)",
)

ORDERS: dict[str, dict[str, str | None]] = {
    "dvf_h3": {
        "construit": None,
        "res_cell": "res, cell",
        "res_lat_lng": "res, lat, lng",
        "res_zorder": "res, zorder(lat, lng)",
    },
    "dvf": {
        "construit": None,
        # A commune's sales together, its parcels in the order of their id
        # (the cadastral section is its first ten characters).
        "commune_parcelle": "code_commune, id_parcelle, date_mutation",
        "tuile_01": "floor(latitude * 10), floor(longitude * 10), date_mutation",
        "zorder": "zorder(latitude, longitude), date_mutation",
        # Communes along the curve, each one whole and by parcel inside.
        "zorder_commune": "zorder(avg(latitude) OVER (PARTITION BY code_commune), "
                          "avg(longitude) OVER (PARTITION BY code_commune)), "
                          "code_commune, id_parcelle, date_mutation",
        # What sorting each year as it is ingested would give, with no rewrite.
        "annee_zorder": "year, zorder(latitude, longitude), date_mutation",
        # Departments in the order of their codes, so the INSEE codes of a row
        # group stay within one or two of them; the curve inside each.
        "dep_zorder": "code_departement, zorder(latitude, longitude), date_mutation",
        # No geometry at all: the postcodes of a department follow its post
        # offices, so communes that share one, or have close ones, are neighbours.
        "dep_cp_commune": "code_departement, code_postal, code_commune, id_parcelle, date_mutation",
        "dep_zorder_commune": "code_departement, "
                              "zorder(avg(latitude) OVER (PARTITION BY code_commune), "
                              "avg(longitude) OVER (PARTITION BY code_commune)), "
                              "code_commune, id_parcelle, date_mutation",
    },
}
INDEXES = {
    "dvf_h3": ("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)",),
    "dvf": tuple(f"CREATE INDEX idx_dvf_{c} ON dvf({c})"
                 for c in ("code_postal", "code_commune", "year", "type_local")),
}


# ------------------------------------------------------------------ DuckDB

def h3_ready() -> str:
    """Make `h3_*` and the sqlite scanner loadable: the extensions, else the
    substitutes of the test suite. Says which."""
    import duckdb

    from tests import h3_shim

    if h3_shim.extensions_available():
        return "extension DuckDB h3"
    if not getattr(duckdb.connect, "_arpent_shim", False):
        real = duckdb.connect

        def connect(*args: Any, **kwargs: Any) -> Any:
            return h3_shim._Connection(real(*args, **kwargs))

        connect._arpent_shim = True  # type: ignore[attr-defined]
        duckdb.connect = connect
    return "substituts Python de tests/h3_shim.py (pas d'extension h3 : pas de réseau)"


def _empty_listings(folder: Path) -> Path:
    """A listings cache at the current schema, with no ad: the functions that
    join the ads to the sales still run. Named in the environment before
    `arpent` is imported, which reads its paths once."""
    path = folder / "bench_layout_listings.db"
    os.environ["ARPENT_CACHE_DB"] = str(path)
    from arpent import store

    with store._connect(path):
        pass
    return path


def open_db(path: Path, listings: Path) -> Any:
    """A file of the bench, read-only, with the listings attached as the site has them."""
    import duckdb

    con = duckdb.connect(str(path), read_only=True)
    con.execute("LOAD sqlite")
    con.execute(f"ATTACH '{listings}' AS lbc (TYPE sqlite, READ_ONLY)")
    return con


# ---------------------------------------------------------------- workload

class _Recorder:
    """A DuckDB connection that notes the statements run on it."""

    def __init__(self, con: Any, sink: Callable[[str, Any], None]):
        self._con, self._sink = con, sink

    def execute(self, sql: str, params: Any = None, *args: Any, **kwargs: Any) -> Any:
        self._sink(sql, params)
        if params is None:
            return self._con.execute(sql, *args, **kwargs)
        return self._con.execute(sql, params, *args, **kwargs)

    def cursor(self) -> _Recorder:
        return _Recorder(self._con.cursor(), self._sink)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)


class Workload:
    """The statements of each class of request, in the order they were recorded."""

    def __init__(self) -> None:
        self.classes: dict[str, list[Statement]] = {}
        self.failed: dict[str, str] = {}
        self._label: str | None = None

    def note(self, sql: str, params: Any) -> None:
        if self._label is None or not TABLES.search(sql):
            return
        names = sorted({t.lower() for t in TABLES.findall(sql)})
        label = f"{'+'.join(names)} | {self._label}"
        self.classes.setdefault(label, []).append((sql, list(params or [])))

    @contextmanager
    def of(self, label: str) -> Iterator[None]:
        """Record what the block runs under `label`; a block that raises is
        named in the report rather than stopping the recording."""
        self._label = label
        try:
            yield
        except Exception as e:  # noqa: BLE001 — reported by `record`
            self.failed[label] = f"{type(e).__name__}: {e}"
        finally:
            self._label = None


def _view(lat: float, lng: float, zoom: int) -> tuple[float, float, float, float]:
    """(west, south, east, north) of a 1440 x 900 map centred there."""
    degrees_per_pixel = 360.0 / (256 * 2 ** zoom)
    half_lng = VIEWPORT[0] * degrees_per_pixel / 2
    half_lat = VIEWPORT[1] * degrees_per_pixel * math.cos(math.radians(lat)) / 2
    return lng - half_lng, lat - half_lat, lng + half_lng, lat + half_lat


# Places with sales, each drawn with a probability proportional to its sales
# (Efraimidis-Spirakis, on a hash so the draw is the same at every run): a
# city is looked at more often than a hamlet.
_PLACES = """
SELECT h.lat, h.lng, h.code_commune, h.commune, h.cell::VARCHAR AS cell
FROM dvf_h3 h WHERE h.res = ?
ORDER BY ln((hash(h.cell) % 1000000 + 1) / 1000001.0) / h.n DESC, h.cell
LIMIT ?
"""


def record(dvf: Path, places: int) -> Workload:
    """Run the readers of both tables on `places` places and keep their statements."""
    import duckdb

    work = Workload()
    plain = duckdb.connect
    duckdb.connect = lambda *a, **kw: _Recorder(plain(*a, **kw), work.note)
    os.environ["DVF_DB_PATH"] = str(dvf)
    _empty_listings(dvf.parent)

    import asyncio

    from arpent import coverage, duck, insee, market, opendata, yields
    from arpent.tools import (
        map_building,
        map_communes,
        map_reference,
        map_zones,
        price_history,
        query_parse,
    )
    from arpent.web import data

    con = duck.connect()
    spots = [dict(zip(("lat", "lng", "code", "commune", "cell"), r, strict=True))
             for r in con.execute(_PLACES, [8, places]).fetchall()]
    fine = {res: [r[4] for r in con.execute(_PLACES, [res, places]).fetchall()]
            for res in (7, 8, 9, 10)}
    parcels = dict(con.execute(
        "SELECT code_commune, min(id_parcelle) FROM dvf WHERE code_commune IN (SELECT unnest(?)) "
        "AND type_local IS NOT NULL GROUP BY 1", [[s["code"] for s in spots]]).fetchall())
    postcodes = dict(con.execute(
        "SELECT code_commune, min(code_postal) FROM dvf WHERE code_commune IN (SELECT unnest(?)) "
        "GROUP BY 1", [[s["code"] for s in spots]]).fetchall())
    kinds = ("apartment", "house", "land", None)

    for i, s in enumerate(spots):
        lat, lng, code, name = s["lat"], s["lng"], s["code"], s["commune"]
        zoom = ZOOMS[i % len(ZOOMS)]
        box, res = _view(lat, lng, zoom), data.res_for_zoom(zoom)
        kind = kinds[i % len(kinds)]
        with work.of("carte : cellules d'une vue (data.cells)"):
            data.cells(box, res)
        with work.of("carte : résumé d'une vue (data._dvf_summary)"):
            data._dvf_summary(box, res)
        with work.of("carte : communes d'une vue (map_communes._sale_communes)"):
            map_communes._sale_communes(_view(lat, lng, 11), "for_sale")
        with work.of("carte : référence des loyers d'une vue (map_reference.areas)"):
            map_reference.areas(map_communes._box(_view(lat, lng, 11)), [])
        with work.of("carte : rendements d'une vue (data.yield_cells)"):
            data.yield_cells(box, res)
        with work.of("recherche d'une commune (data.communes)"):
            data.communes(name[:4])
        with work.of("recherche : centrer sur une commune (map_communes.place)"):
            map_communes.place(name)
        with work.of("recherche : villes d'une phrase (query_parse._communes)"):
            query_parse._communes([duck.commune_key(name)])
        with work.of("prix à toutes les échelles d'un point (data.cell_stack)"):
            data.cell_stack(lat, lng)
        with work.of("fiche d'une cellule (data.cell)"):
            cell_res = (7, 8, 9, 10)[i % 4]
            data.cell(cell_res, fine[cell_res][i])
        with work.of("commune : cellules et nom (yields._commune_cells, coverage)"):
            yields._commune_cells(code, 8)
            coverage.by_code(code)
            coverage._sales(frozenset({code}))
        with work.of("prix autour d'un point (market.zone_prices)"):
            market.zone_prices(lat, lng, property_type=kind, radius_m=(500, 1000, 2000, 3000)[i % 4],
                               surface=(None, 70.0)[i % 2])
        with work.of("prix par année autour d'un point (market.yearly_prices)"):
            market.yearly_prices(lat, lng, property_type=kind)
        with work.of("ventes proches d'une annonce (data.nearby_sales)"):
            data.nearby_sales(lat, lng, surface=70.0, property_type=kind or "apartment")
        with work.of("décote d'un lot d'annonces (market.local_markets_sync)"):
            # A page of results: thirty ads scattered over a few kilometres.
            ads = [market.Candidate(key=str(j), lat=lat + 0.02 * math.sin(j), lng=lng + 0.03 * math.cos(j),
                                    surface=40.0 + 5 * j) for j in range(30)]
            market.local_markets_sync(ads, property_type=kind or "apartment")
        with work.of("commune : prix et évolution (map_zones.commune_prices, _commune)"):
            map_zones.commune_prices(code)
            map_zones._commune(code, "all")
        with work.of("commune : rendement (yields._commune_sales, _commune_name)"):
            yields._commune_sales(code, None, "apartment")
            yields._commune_name(code)
        with work.of("commune par son nom (yields._commune_sales)"):
            yields._commune_sales(None, name, None)
        with work.of("commune : historique des prix (price_history)"):
            price_history.price_history(name)
        with work.of("immeuble : ventes d'une parcelle (map_building.dvf_block)"):
            map_building.dvf_block(parcels.get(code), code)
        with work.of("outil dvf : par code INSEE (opendata._dvf_query)"):
            opendata._dvf_query(None, code, None, None, None, None, 200)
        with work.of("outil dvf : par code postal, type et années (opendata._dvf_query)"):
            opendata._dvf_query(postcodes.get(code), None, None, "Appartement", 2023, None, 200)
        with work.of("outil dvf : par nom de commune (opendata._dvf_query)"):
            opendata._dvf_query(None, None, name, None, None, None, 200)
    with work.of("carte de France : prix par département (map_communes._DEPARTMENT_PRICES_SQL)"):
        duck.query(map_communes._DEPARTMENT_PRICES_SQL)
    with work.of("outil dvf_db_info : lignes par année"):
        asyncio.run(opendata.dvf_db_info())
    with work.of("codes INSEE des annonces : une passe sur les ventes (insee.build_index)"):
        insee.build_index(str(dvf))
    with work.of("arpent-init : date des données (bootstrap._SALES_EDITION)"):
        from arpent import bootstrap

        duck.connect().execute(bootstrap._SALES_EDITION).fetchall()
    duck.close()
    duckdb.connect = plain
    return work


def portable(sql: str, params: list) -> Statement:
    """The same statement without the `h3_*` calls a machine without the
    extension would run in Python (see the module docstring)."""
    params = list(params)
    if "h3_latlng_to_cell(?, ?, r.res)" in sql:
        import h3

        lat, lng = params[:2]
        cells = [h3.str_to_int(h3.latlng_to_cell(lat, lng, res)) for res in (5, 6, 7, 8, 9, 10)]
        sql = re.sub(r"SELECT h3_latlng_to_cell\(\?, \?, r\.res\)\s+FROM \(VALUES[^)]*(\([^)]*\),?)*\) AS r\(res\)",
                     f"SELECT unnest([{', '.join(map(str, cells))}]::UBIGINT[])", sql)
        params = params[2:]
    sql = re.sub(r"h3_cell_to_boundary_wkt\([^)]*\)", "NULL::VARCHAR", sql)
    sql = sql.replace("h3_latlng_to_cell(latitude, longitude, ?) = ?::UBIGINT",
                      "? IS NOT NULL AND ?::UBIGINT IS NOT NULL")
    return sql, params


def _on_table(work: dict[str, list[Statement]], table: str) -> dict[str, list[Statement]]:
    """The classes that read `table` and not the other one, in their portable form."""
    out = {}
    for label, statements in work.items():
        if label.split(" | ")[0] != table:
            continue
        out[label.split(" | ")[1]] = [portable(*s) for s in statements]
    return out


# ---------------------------------------------------------------- variants

def variants(dvf: Path, table: str, out: Path, only: list[str]) -> None:
    """Write `table` in each candidate order, one file each; time and size."""
    import duckdb

    out.mkdir(parents=True, exist_ok=True)
    print(f"| ordre de {table} | tri (s) | index (s) | table (Mo) | index (Mo) |")
    print("|---|---:|---:|---:|---:|")
    for name, order in ORDERS[table].items():
        if only and name not in only:
            continue
        path = out / f"{table}-{name}.duckdb"
        for stale in (path, path.with_name(path.name + ".wal")):
            stale.unlink(missing_ok=True)
        con = duckdb.connect(str(path))
        con.execute(f"ATTACH '{dvf}' AS src (READ_ONLY)")
        for macro in MACROS:
            con.execute(macro)
        began = time.perf_counter()
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM src.{table}"
                    + (f" ORDER BY {order}" if order else ""))
        con.execute("CHECKPOINT")
        sorted_in = time.perf_counter() - began
        bare = path.stat().st_size
        began = time.perf_counter()
        for ddl in INDEXES[table]:
            con.execute(ddl)
        con.execute("CHECKPOINT")
        indexed_in = time.perf_counter() - began
        con.close()
        print(f"| {name} | {sorted_in:.1f} | {indexed_in:.1f} | {bare / 1e6:.0f} | "
              f"{(path.stat().st_size - bare) / 1e6:.0f} |", flush=True)


# --------------------------------------------------------------------- run

def _rows(cursor: Any, statement: Statement) -> list[tuple]:
    return cursor.execute(*statement).fetchall()


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _key(row: tuple) -> tuple:
    return tuple((v is None, "" if v is None else repr(v)) for v in row)


def compare(expected: list[tuple], got: list[tuple]) -> str:
    """How two answers to the same statement differ, from least to most."""
    if got == expected:
        return "identiques"
    if _close(expected, got):
        return "flottants au dernier chiffre"
    ours, theirs = sorted(expected, key=_key), sorted(got, key=_key)
    if ours == theirs:
        return "mêmes lignes, autre ordre"
    # Rows that differ by a last digit do not sort alike: pair them on the
    # columns that are not floats.
    def loose(row: tuple) -> tuple:
        return _key(tuple(v for v in row if not isinstance(v, float)))

    if _close(sorted(expected, key=loose), sorted(got, key=loose)):
        return "autre ordre, flottants au dernier chiffre"
    return "autres lignes"


def same_answers(cons: dict[str, Any], classes: dict[str, list[Statement]]) -> None:
    """Every statement on every file against the first one. The first file is
    also read a second time: what differs there differs from one run to the
    next already, whatever the order of the rows."""
    names = list(cons)
    print(f"\nRéponses comparées à celles de « {names[0]} » (requêtes par verdict) :\n")
    print(f"| requête | {names[0]}, relu | " + " | ".join(names[1:]) + " |")
    print("|---|" + "---|" * len(names))
    for label, statements in classes.items():
        expected = [_rows(cons[names[0]], s) for s in statements]
        cells = []
        for name in names:
            verdicts: dict[str, int] = {}
            for statement, rows in zip(statements, expected, strict=True):
                verdict = compare(rows, _rows(cons[name], statement))
                verdicts[verdict] = verdicts.get(verdict, 0) + 1
            cells.append(", ".join(f"{n} {v}" for v, n in sorted(verdicts.items())))
        print(f"| {label} | " + " | ".join(cells) + " |", flush=True)


def cost(con: Any, statements: list[Statement], rounds: int) -> tuple[float, float]:
    """(median latency, CPU per request) in ms, one client. The CPU is this
    process's, DuckDB's threads included: a busy machine does not blur it as
    it blurs the latency."""
    cursor = con.cursor()
    for statement in statements[:5]:
        _rows(cursor, statement)
    took = []
    cpu = time.process_time()
    for _ in range(rounds):
        for statement in statements:
            began = time.perf_counter()
            _rows(cursor, statement)
            took.append(time.perf_counter() - began)
    cpu = time.process_time() - cpu
    return statistics.median(took) * 1000, cpu / len(took) * 1000


def throughput(con: Any, statements: list[Statement], clients: int, seconds: float,
               lock: threading.Lock | None) -> tuple[float, float, float]:
    """(requests/s, p50 ms, p95 ms) with `clients` threads, a cursor each."""
    took: list[list[float]] = [[] for _ in range(clients)]
    start = threading.Event()
    shared = con.cursor()

    def work(slot: int) -> None:
        cursor = shared if lock else con.cursor()
        start.wait()
        deadline, i = time.perf_counter() + seconds, slot * 7
        while (began := time.perf_counter()) < deadline:
            if lock:
                with lock:
                    _rows(cursor, statements[i % len(statements)])
            else:
                _rows(cursor, statements[i % len(statements)])
            took[slot].append(time.perf_counter() - began)
            i += 1

    threads = [threading.Thread(target=work, args=(slot,)) for slot in range(clients)]
    for t in threads:
        t.start()
    began = time.perf_counter()
    start.set()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - began
    flat = sorted(t for one in took for t in one)
    cuts = statistics.quantiles(flat, n=100, method="inclusive") if len(flat) > 1 else flat * 99
    return len(flat) / elapsed, cuts[49] * 1000, cuts[94] * 1000


def _load() -> str:
    one, five, fifteen = os.getloadavg()
    return f"charge {one:.1f} / {five:.1f} / {fifteen:.1f} sur {os.cpu_count()} CPU"


def run(args: argparse.Namespace) -> None:
    import duckdb

    h3 = h3_ready()
    with open(args.workload, "rb") as f:
        classes = _on_table(pickle.load(f), args.table)  # nosec B301
    whole = dict(classes)
    if args.only:
        classes = {k: v for k, v in classes.items() if any(o in k for o in args.only)}
    if args.sample:
        classes = {k: v[:args.sample] for k, v in classes.items()}
    listings = _empty_listings(Path(args.workload).resolve().parent)
    cons = {Path(p).stem.removeprefix(f"{args.table}-"): open_db(Path(p), listings) for p in args.files}
    names = list(cons)
    print(f"DuckDB {duckdb.__version__}, h3 : {h3}")
    print(f"{sum(map(len, classes.values()))} requêtes en {len(classes)} classes, {_load()}")
    if not args.skip_check:
        same_answers(cons, classes)

    if not args.skip_cost:
        print(f"\nUn client, {args.rounds} passes : latence médiane (ms) / CPU par requête (ms). "
              f"{_load()}\n")
        print("| requête | n | " + " | ".join(names) + " |")
        print("|---|---:|" + "---:|" * len(names))
        for label, statements in classes.items():
            cells = [cost(cons[name], statements, args.rounds) for name in names]
            print(f"| {label} | {len(statements)} | "
                  + " | ".join(f"{ms:.1f} / {cpu:.1f}" for ms, cpu in cells) + " |", flush=True)

    lock = threading.Lock() if args.lock else None
    for label in args.throughput:
        chosen = [k for k in whole if label in k]
        if not chosen:
            raise SystemExit(f"aucune classe ne contient « {label} »")
        statements = whole[chosen[0]]
        print(f"\n{chosen[0]} : requêtes/s (p50 ms, p95 ms), {args.seconds:g} s par palier, "
              f"{'un verrou pour tous' if lock else 'un curseur par client'}, "
              f"{args.repeat} mesures alternées\n")
        print("| clients | mesure | " + " | ".join(names) + " | charge |")
        print("|---:|---:|" + "---:|" * len(names) + "---|")
        for clients in [int(c) for c in args.clients.split(",")]:
            # The files take turns within a level, so a burst from another
            # process on this machine falls on all of them, not on one.
            for attempt in range(args.repeat):
                cells = [throughput(cons[name], statements, clients, args.seconds, lock)
                         for name in names]
                print(f"| {clients} | {attempt + 1} | "
                      + " | ".join(f"{rps:.0f} ({p50:.1f}, {p95:.1f})" for rps, p50, p95 in cells)
                      + f" | {_load()} |", flush=True)


def plan(args: argparse.Namespace) -> None:
    """EXPLAIN ANALYZE of one statement of a class on each file."""
    h3_ready()
    with open(args.workload, "rb") as f:
        work = pickle.load(f)  # nosec B301
    listings = _empty_listings(Path(args.workload).resolve().parent)
    for table in ("dvf_h3", "dvf"):
        chosen = [(k, v) for k, v in _on_table(work, table).items() if args.query in k]
        if chosen:
            break
    else:
        raise SystemExit(f"aucune classe ne contient « {args.query} »")
    label, statements = chosen[0]
    sql, params = statements[args.nth]
    print(f"{label}, requête n° {args.nth} : {params}\n{sql}")
    for path in args.files:
        con = open_db(Path(path), listings)
        print(f"\n=== {path}")
        for row in con.execute("EXPLAIN ANALYZE " + sql, params).fetchall():
            print(row[1])
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("workload", help="record the statements of the site's readers")
    w.add_argument("--dvf", type=Path, required=True)
    w.add_argument("--out", type=Path, required=True)
    w.add_argument("--places", type=int, default=200)
    v = sub.add_parser("variants", help="write a table in each candidate order")
    v.add_argument("--dvf", type=Path, required=True)
    v.add_argument("--table", choices=tuple(ORDERS), required=True)
    v.add_argument("--out", type=Path, required=True)
    v.add_argument("--only", nargs="*", default=[])
    r = sub.add_parser("run", help="replay the statements on each file")
    r.add_argument("--workload", type=Path, required=True)
    r.add_argument("--table", choices=tuple(ORDERS), required=True)
    r.add_argument("--only", nargs="*", default=[], help="classes whose name contains one of these")
    r.add_argument("--sample", type=int, default=0,
                   help="the first N statements of each class (all of them for the throughput)")
    r.add_argument("--rounds", type=int, default=3)
    r.add_argument("--throughput", nargs="*", default=[], help="classes timed under concurrent clients")
    r.add_argument("--clients", default="1,4,16,32")
    r.add_argument("--seconds", type=float, default=8.0)
    r.add_argument("--repeat", type=int, default=3)
    r.add_argument("--lock", action="store_true", help="one statement at a time, as duck.query did")
    r.add_argument("--skip-check", action="store_true")
    r.add_argument("--skip-cost", action="store_true")
    r.add_argument("files", nargs="+")
    p = sub.add_parser("plan", help="EXPLAIN ANALYZE of one statement on each file")
    p.add_argument("--workload", type=Path, required=True)
    p.add_argument("--query", default="data.cells")
    p.add_argument("--nth", type=int, default=0)
    p.add_argument("files", nargs="+")
    args = parser.parse_args()

    if args.command == "workload":
        print(f"h3 : {h3_ready()}")
        work = record(args.dvf.resolve(), args.places)
        with open(args.out, "wb") as f:
            pickle.dump(work.classes, f)
        for label, statements in work.classes.items():
            print(f"{len(statements):>6}  {label}")
        for label, why in work.failed.items():
            print(f"ÉCHEC  {label} : {why}", file=sys.stderr)
        return 1 if work.failed else 0
    if args.command == "variants":
        variants(args.dvf.resolve(), args.table, args.out, args.only)
    elif args.command == "run":
        run(args)
    else:
        plan(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
