"""How far each ad is from the nearest train station and school, offline.

The « near a station / a school » search filters and sorts on distances stored
with each ad in listings.db (`station_m`, `ecole_m`, …), not computed at query
time: the site reads the cache through DuckDB's SQLite attach, and a nearest
neighbour per ad per request is what the stored columns avoid.

The reference is the stations and schools table that `docker/dvf/build_pois.py`
writes into the DVF DuckDB file (SNCF passenger stations, the Annuaire de
l'éducation). Each distance is a straight line, in metres, from the ad's
point — which leboncoin blurs by a few hundred metres, so the figure is an
order of magnitude, not a walking time. Beyond `MAX_M` nothing is stored: a
station 40 km away is no answer to « near a station ».

Columns, all NULL until computed (and for a car, whose point is its seller's):

    station_m, station_name   nearest train station
    ecole_m                   nearest école (maternelle or élémentaire)
    maternelle_m, elementaire_m, college_m, lycee_m
    proximity_at              when they were computed (unix seconds)

Same contract as `arpent.insee`: `store.upsert_listings` fills them at every
write and never fails one for it — without a reference the columns stay NULL.
`python -m arpent.proximity` fills the ads already in the cache (see `backfill`).
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

# Farther than this, the ad is « far from any station »: stored as NULL.
MAX_M = 25_000
M_PER_DEG_LAT = 111_320.0
# About 2.2 km north-south, 1.5 km east-west at French latitudes: a few
# schools per cell in town, and a 25 km search is at most ~17 rings around.
CELL_DEG = 0.02

LEVELS = ("maternelle", "elementaire", "college", "lycee")
# What an « école » is when no level is named: the primary schools.
ECOLE_LEVELS = ("maternelle", "elementaire")
DISTANCE_COLUMNS = ("station_m", "ecole_m", *(f"{lv}_m" for lv in LEVELS))
COLUMNS = ("station_m", "station_name", "ecole_m", *(f"{lv}_m" for lv in LEVELS),
           "proximity_at")
# The SQLite types `store._migrate` adds them with.
COLUMN_TYPES = {c: ("TEXT" if c == "station_name" else "INTEGER") for c in COLUMNS}


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Equirectangular distance — exact to well under 1 % within `MAX_M`, and
    the same formula as the explorer's « around a point » circle."""
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lat2 - lat1) * M_PER_DEG_LAT, (lng2 - lng1) * M_PER_DEG_LAT * k)


@dataclass
class Grid:
    """Points bucketed in `CELL_DEG` cells, searched ring by ring outwards."""

    cell: float = CELL_DEG
    cells: dict[tuple[int, int], list[tuple[float, float, Optional[str]]]] = field(
        default_factory=dict)
    size: int = 0

    @classmethod
    def of(cls, points: Iterable[tuple[float, float, Optional[str]]],
           cell: float = CELL_DEG) -> Grid:
        grid = cls(cell=cell)
        for lat, lng, name in points:
            grid.cells.setdefault(grid._key(lat, lng), []).append((lat, lng, name))
            grid.size += 1
        return grid

    def _key(self, lat: float, lng: float) -> tuple[int, int]:
        return math.floor(lat / self.cell), math.floor(lng / self.cell)

    def nearest(self, lat: float, lng: float,
                max_m: float = MAX_M) -> Optional[tuple[float, Optional[str]]]:
        """(metres, name) of the closest point within `max_m`, or None.

        After rings 0..r are read, any point left is at least r whole cells
        away, so the search stops as soon as the best found is within that.
        """
        if not self.size:
            return None
        ci, cj = self._key(lat, lng)
        # The narrowest side of a cell around here (east-west shrinks with the
        # latitude; a quarter of a degree of margin covers the search's reach).
        k = max(math.cos(math.radians(min(abs(lat) + 0.25, 89.0))), 0.01)
        side = self.cell * M_PER_DEG_LAT * min(1.0, k)
        best: Optional[tuple[float, Optional[str]]] = None
        ring = 0
        while True:
            for di in range(-ring, ring + 1):
                edge = abs(di) == ring
                for dj in (range(-ring, ring + 1) if edge else (-ring, ring)):
                    for plat, plng, name in self.cells.get((ci + di, cj + dj), ()):
                        d = distance_m(lat, lng, plat, plng)
                        if d <= max_m and (best is None or d < best[0]):
                            best = (d, name)
            if best is not None and best[0] <= ring * side:
                return best
            if ring * side > max_m:
                return best
            ring += 1


@dataclass
class Reference:
    """The stations and each school level, ready to be searched."""

    stations: Grid
    schools: dict[str, Grid]

    @property
    def empty(self) -> bool:
        return not self.stations.size and not any(g.size for g in self.schools.values())

    def distances(self, lat: float, lng: float) -> dict[str, Any]:
        """Every column but `proximity_at`, NULL where nothing is within `MAX_M`."""
        out: dict[str, Any] = {}
        station = self.stations.nearest(lat, lng)
        out["station_m"] = round(station[0]) if station else None
        out["station_name"] = station[1] if station else None
        for level in LEVELS:
            found = self.schools.get(level, Grid()).nearest(lat, lng)
            out[f"{level}_m"] = round(found[0]) if found else None
        primary = [out[f"{lv}_m"] for lv in ECOLE_LEVELS if out[f"{lv}_m"] is not None]
        out["ecole_m"] = min(primary) if primary else None
        return out


def load(dvf_path: str) -> Optional[Reference]:
    """The reference in this DVF file, or None when build_pois.py never ran on it."""
    from . import duck

    # On the process's one connection to the file, like `insee.build_index`.
    con = duck.reader(dvf_path)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_name IN ('ref_stations', 'ref_schools')").fetchall()}
        stations: list[tuple[float, float, Optional[str]]] = []
        schools: dict[str, list[tuple[float, float, Optional[str]]]] = {lv: [] for lv in LEVELS}
        if "ref_stations" in tables:
            stations = [(float(lat), float(lng), name) for lat, lng, name in con.execute(
                "SELECT lat, lng, name FROM ref_stations "
                "WHERE lat IS NOT NULL AND lng IS NOT NULL").fetchall()]
        if "ref_schools" in tables:
            for level, lat, lng, name in con.execute(
                    "SELECT level, lat, lng, name FROM ref_schools "
                    "WHERE lat IS NOT NULL AND lng IS NOT NULL").fetchall():
                if level in schools:
                    schools[level].append((float(lat), float(lng), name))
    finally:
        con.close()
    ref = Reference(Grid.of(stations), {lv: Grid.of(pts) for lv, pts in schools.items()})
    if ref.empty:
        return None
    log.info("proximity: %d stations, %s from %s", ref.stations.size,
             ", ".join(f"{lv} {g.size}" for lv, g in ref.schools.items()), dvf_path)
    return ref


_lock = threading.Lock()
_cached: tuple[Any, Optional[Reference]] = (None, None)


def _dvf_path() -> str:
    from . import opendata

    return opendata.DVF_DB_PATH


def reference() -> Optional[Reference]:
    """The reference of the DVF file in use, reloaded when the file changes.

    None when there is no DVF file, no reference in it, or it cannot be read.
    """
    global _cached
    path = _dvf_path()
    try:
        key: Any = (path, os.stat(path).st_mtime_ns)
    except OSError:
        key = (path, None)
    with _lock:
        if _cached[0] == key:
            return _cached[1]
        built: Optional[Reference] = None
        if key[1] is not None:
            try:
                built = load(path)
            except Exception as e:  # noqa: BLE001 — no reference is a normal state
                log.warning("proximity: reference unreadable at %s (%s: %s)",
                            path, type(e).__name__, e)
        _cached = (key, built)
        return built


def fill(rows: list[dict[str, Any]], *, now: Optional[int] = None,
         ref: Optional[Reference] = None) -> int:
    """Set the distance columns on each real-estate row that has a point.

    Returns how many rows were computed; 0 without a reference, the rows then
    carry no such key and keep whatever they had.
    """
    todo = [r for r in rows if r.get("kind") != "car"
            and r.get("lat") is not None and r.get("lng") is not None]
    if not todo:
        return 0
    ref = ref or reference()
    if ref is None:
        return 0
    stamp = int(now if now is not None else time.time())
    for r in todo:
        r.update(ref.distances(float(r["lat"]), float(r["lng"])))
        r["proximity_at"] = stamp
    return len(todo)


# ------------------------------------------------------------------ backfill

def backfill(path: Optional[Path] = None, *, limit: int = 50_000, refresh: bool = False,
             batch: int = 1_000, ref: Optional[Reference] = None) -> dict[str, int]:
    """Compute the distances of cached ads that have none, newest first.

    Idempotent: an ad is stamped (`proximity_at`) once computed, even when
    nothing lies within `MAX_M`, so a second run reads nothing new. With
    `refresh`, ads already computed are done again, the longest-computed first
    — after a rebuild of the reference, repeated runs go round the whole cache.
    Bounded by `limit` ads per run.

    Report: `seen` ads read, `filled` with at least one distance, `unresolved`
    with none within reach (stamped all the same).
    """
    from . import store

    db = Path(path or store._DEFAULT_PATH)
    report = {"seen": 0, "filled": 0, "unresolved": 0}
    ref = ref or reference()
    if ref is None:
        log.warning("proximity backfill: no stations or schools in %s "
                    "(docker/dvf/build_pois.py), nothing done", _dvf_path())
        return report
    started = time.monotonic()
    where = ("lat IS NOT NULL AND lng IS NOT NULL AND (kind IS NULL OR kind != 'car')"
             + ("" if refresh else " AND proximity_at IS NULL"))
    order = ("proximity_at IS NOT NULL, proximity_at, last_seen_at DESC" if refresh
             else "last_seen_at DESC")
    with store._connect(db) as conn:
        # B608: `where` and `order` are the two fixed variants above.
        rows = conn.execute(
            f"SELECT id, lat, lng FROM listings WHERE {where} ORDER BY {order} LIMIT ?",  # nosec B608
            (int(limit),),
        ).fetchall()
    stamp = int(time.time())
    pending: list[tuple[Any, ...]] = []
    for r in rows:
        report["seen"] += 1
        # equivalent mutant (2): sqlite3.Row finds a column whatever its case
        found = ref.distances(float(r["lat"]), float(r["lng"]))
        if all(found[c] is None for c in DISTANCE_COLUMNS):
            report["unresolved"] += 1
        else:
            report["filled"] += 1
        # equivalent mutant: sqlite3.Row finds a column whatever its case
        pending.append((*(found[c] for c in COLUMNS[:-1]), stamp, r["id"]))
        if len(pending) >= batch:
            _write(db, pending)
            pending = []
    _write(db, pending)
    log.info("proximity backfill: %(seen)d read, %(filled)d filled, "
             "%(unresolved)d with nothing within reach", report)
    log.info("proximity backfill: %.1f s", time.monotonic() - started)
    return report


# B608: the column names are this module's constants, the values bindings.
_UPDATE = ("UPDATE listings SET " + ", ".join(f"{c} = ?" for c in COLUMNS)  # nosec B608
           + " WHERE id = ?")


def _write(db: Path, pending: list[tuple[Any, ...]]) -> None:
    from . import store

    if pending:
        with store._connect(db, write=True) as conn:
            conn.executemany(_UPDATE, pending)


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m arpent.proximity",
        description="Rattrapage : calcule la distance à la gare et aux écoles les plus "
                    "proches des annonces en cache, depuis le référentiel de la base DVF "
                    "(docker/dvf/build_pois.py). Idempotent, sans réseau.")
    p.add_argument("--limit", type=int, default=50_000,
                   help="annonces lues au plus par passage (les plus récentes d'abord)")
    p.add_argument("--refresh", action="store_true",
                   help="recalcule aussi les annonces déjà calculées (après une "
                        "reconstruction du référentiel), les plus anciennes d'abord")
    p.add_argument("--db", type=Path, default=None, help="listings.db (défaut : le cache)")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    print(json.dumps(backfill(a.db, limit=a.limit, refresh=a.refresh)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
