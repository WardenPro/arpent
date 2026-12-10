#!/usr/bin/env python3
"""Stations and schools: the reference the « near a station / a school » search reads.

Two national open datasets, both refreshed daily upstream, both small enough
to be downloaded whole at each build:

* **Schools** — « Annuaire de l'éducation » (Ministère de l'Éducation
  nationale, Licence Ouverte v2.0), ~63 000 open schools, collèges and lycées
  (~3 MB of CSV with the columns selected below). An « Ecole » carries two
  flags, `ecole_maternelle` and `ecole_elementaire`: a primary school with
  both gives two rows, one per level. Only `etat = OUVERT` is kept, and the
  few hundred without coordinates are dropped.
* **Stations** — SNCF « Gares de voyageurs » (ODbL), ~2 800 passenger
  stations (~700 KB of GeoJSON). The API answers 429 when called too often:
  the download is retried with a pause, and `POIS_STATIONS_URL` points at a
  mirror (data.gouv.fr has one) if need be.

No national source lists metro and tram stops simply: « near a station » means
a train station, and the site says so.

The tables live in the DVF DuckDB file, next to what else is built from open
data:

    ref_schools(uai, name, level, public, code_commune, commune, lat, lng)
    ref_stations(id, name, segment, code_commune, lat, lng)
    ref_pois_meta(source, url, rows, built_at)

A source that comes back empty or unreadable leaves its previous table in
place: a half-built reference would silently push every ad « far from
everything ». The distances of each ad are then computed by
`python -m arpent.proximity` (and at every write of the listings cache).

Run after build_dvf.py (which calls it unless DVF_SKIP_POIS=1), or alone:

    python docker/dvf/build_pois.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_pois.py .cache/dvf/dvf.duckdb --schools-file annuaire.csv

DuckDB refuses to write a file other processes have open: stop the site and
the MCP server first.

Env vars:
    POIS_SCHOOLS_URL   CSV export of the Annuaire de l'éducation (a mirror, say)
    POIS_STATIONS_URL  GeoJSON export of the SNCF stations (a mirror, say)

Standalone on purpose (no `arpent` import): the DVF builder image holds this
directory and nothing else.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

import duckdb

_SCHOOL_COLUMNS = (
    "identifiant_de_l_etablissement,nom_etablissement,type_etablissement,"
    "statut_public_prive,code_commune,nom_commune,ecole_maternelle,"
    "ecole_elementaire,code_nature,etat,latitude,longitude"
)
SCHOOLS_URL = os.getenv(
    "POIS_SCHOOLS_URL",
    "https://data.education.gouv.fr/api/explore/v2.1/catalog/datasets/"
    "fr-en-annuaire-education/exports/csv?delimiter=%3B"
    f"&select={_SCHOOL_COLUMNS}"
    "&where=type_etablissement%20in%20(%22Ecole%22,%22Coll%C3%A8ge%22,%22Lyc%C3%A9e%22)",
)
STATIONS_URL = os.getenv(
    "POIS_STATIONS_URL",
    "https://ressources.data.sncf.com/api/explore/v2.1/catalog/datasets/"
    "gares-de-voyageurs/exports/geojson",
)

LEVELS = ("maternelle", "elementaire", "college", "lycee")

SCHOOLS_DDL = """
CREATE OR REPLACE TABLE ref_schools (
    uai VARCHAR, name VARCHAR, level VARCHAR, public BOOLEAN,
    code_commune VARCHAR, commune VARCHAR, lat DOUBLE, lng DOUBLE
)
"""
STATIONS_DDL = """
CREATE OR REPLACE TABLE ref_stations (
    id VARCHAR, name VARCHAR, segment VARCHAR, code_commune VARCHAR,
    lat DOUBLE, lng DOUBLE
)
"""
META_DDL = """
CREATE TABLE IF NOT EXISTS ref_pois_meta (
    source VARCHAR, url VARCHAR, rows INTEGER, built_at TIMESTAMP
)
"""

# Mainland France and the overseas departments, generously: a point outside is
# a swapped or zeroed coordinate, not a school.
LAT_RANGE = (-22.0, 52.0)
LNG_RANGE = (-62.0, 56.0)

RETRIES = 4


# ------------------------------------------------------------------ helpers

def _key(name: Any) -> str:
    """« Segment(s) DRG » → « segmentsdrg »: the same column whatever its casing,
    accents and punctuation — the export's labels and field names differ."""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return "".join(c for c in s if c.isalnum())


def _pick(props: dict[str, Any], *names: str) -> Any:
    """The first non-empty value among these (already `_key`-ed) names."""
    for n in names:
        v = props.get(n)
        if v not in (None, ""):
            return v
    return None


def _coord(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    try:
        v = float(str(raw).strip().replace(",", "."))
    except ValueError:
        return None
    return v if v == v else None  # NaN


def _valid(lat: Optional[float], lng: Optional[float]) -> bool:
    return (lat is not None and lng is not None
            and LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]
            and not (lat == 0 and lng == 0))


def _flag(raw: Any) -> bool:
    return str(raw or "").strip().lower() in ("1", "true", "oui", "o", "vrai")


def _text(raw: Any) -> Optional[str]:
    s = str(raw).strip() if raw is not None else ""
    return s or None


def _commune(raw: Any) -> Optional[str]:
    """INSEE codes lose their leading zero in some exports (« 1004 » for Ambérieu)."""
    s = _text(raw)
    if s is None:
        return None
    return s.zfill(5) if s.isdigit() and len(s) < 5 else s.upper()


# ------------------------------------------------------------------ schools

def school_rows(lines: Iterable[str]) -> Iterator[tuple]:
    """`ref_schools` rows from the CSV export (`;`-separated, header first).

    One row per level: an école with both flags is a maternelle and an
    élémentaire. An école with neither flag (a few special-needs schools) has
    no level a family would ask for, and is skipped.
    """
    reader = csv.DictReader(lines, delimiter=";")
    for raw in reader:
        row = {_key(k): v for k, v in raw.items() if k is not None}
        state = _text(row.get("etat"))
        if state is not None and state.upper() != "OUVERT":
            continue
        lat, lng = _coord(row.get("latitude")), _coord(row.get("longitude"))
        if not _valid(lat, lng):
            continue
        kind = _key(row.get("typeetablissement") or "")
        if kind == "ecole":
            levels = [lv for lv, col in (("maternelle", "ecolematernelle"),
                                         ("elementaire", "ecoleelementaire"))
                      if _flag(row.get(col))]
        elif kind == "college":
            levels = ["college"]
        elif kind == "lycee":
            levels = ["lycee"]
        else:
            levels = []
        status = _key(row.get("statutpublicprive") or "")
        public = True if status == "public" else False if status == "prive" else None
        for level in levels:
            yield (_text(row.get("identifiantdeletablissement")),
                   _text(row.get("nometablissement")), level, public,
                   _commune(row.get("codecommune")), _text(row.get("nomcommune")),
                   lat, lng)


# ----------------------------------------------------------------- stations

def station_rows(collection: dict[str, Any]) -> Iterator[tuple]:
    """`ref_stations` rows from the GeoJSON export.

    The coordinates are read from the geometry (a Point, `[lng, lat]`), the
    properties by their name folded (`Nom_Gare`, `nom_gare` and `Nom gare` are
    one column). A station without a usable point is skipped.
    """
    for i, feature in enumerate(collection.get("features") or []):
        if not isinstance(feature, dict):
            continue
        props = {_key(k): v for k, v in (feature.get("properties") or {}).items()}
        geometry = feature.get("geometry") or {}
        lat = lng = None
        if geometry.get("type") == "Point":
            coords = geometry.get("coordinates") or []
            if len(coords) >= 2:
                lng, lat = _coord(coords[0]), _coord(coords[1])
        if not _valid(lat, lng):
            pos = props.get("positiongeographique")
            if isinstance(pos, dict):
                lat, lng = _coord(pos.get("lat")), _coord(pos.get("lon"))
        if not _valid(lat, lng):
            continue
        name = _text(_pick(props, "nomgare", "nom", "libelle", "libellegare"))
        if name is None:
            continue
        ident = _text(_pick(props, "codeuic", "uic", "codegare", "id")) or _text(feature.get("id"))
        segment = _text(_pick(props, "segmentsdrg", "segmentdrg", "segment"))
        yield (ident or f"gare-{i}", name, segment.upper() if segment else None,
               _commune(_pick(props, "codecommune", "codeinsee", "codeinseecommune")),
               lat, lng)


# ---------------------------------------------------------------- download

def fetch(url: str, *, retries: int = RETRIES, pause_s: float = 5.0,
          opener: Callable[..., Any] = urllib.request.urlopen) -> Optional[bytes]:
    """The body at `url`, or None after `retries` failures. A 429 (the SNCF API
    rations its callers) or a 5xx waits and tries again; `Retry-After` is
    honoured when the server sends one."""
    req = urllib.request.Request(url, headers={"User-Agent": "arpent-dvf-builder"})
    for attempt in range(1, retries + 1):
        try:
            # Constant base URLs, or a mirror the operator configured.
            with opener(req, timeout=180) as r:  # nosec B310
                return bytes(r.read())
        except urllib.error.HTTPError as e:
            retryable = e.code == 429 or e.code >= 500
            print(f"[pois] {url[:80]}…: HTTP {e.code} (try {attempt}/{retries})", flush=True)
            if not retryable or attempt == retries:
                return None
            wait = pause_s * attempt
            after = e.headers.get("Retry-After") if e.headers else None
            if after and after.isdigit():
                wait = min(float(after), 120.0)
            time.sleep(wait)
        except Exception as e:  # noqa: BLE001 — network: report and give up
            print(f"[pois] {url[:80]}…: {type(e).__name__}: {e} (try {attempt}/{retries})",
                  flush=True)
            if attempt == retries:
                return None
            time.sleep(pause_s * attempt)
    return None


# ------------------------------------------------------------------- write

def _record(con: Any, source: str, url: str, rows: int) -> None:
    con.execute(META_DDL)
    con.execute("DELETE FROM ref_pois_meta WHERE source = ?", [source])
    con.execute("INSERT INTO ref_pois_meta VALUES (?, ?, ?, current_timestamp)",
                [source, url, rows])


def write_schools(con: Any, rows: list[tuple], url: str = "") -> int:
    """Replace `ref_schools` with `rows`, in one transaction. Empty: untouched."""
    if not rows:
        return 0
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(SCHOOLS_DDL)
        con.executemany("INSERT INTO ref_schools VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        _record(con, "schools", url, len(rows))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(rows)


def write_stations(con: Any, rows: list[tuple], url: str = "") -> int:
    """Replace `ref_stations` with `rows`, in one transaction. Empty: untouched."""
    if not rows:
        return 0
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(STATIONS_DDL)
        con.executemany("INSERT INTO ref_stations VALUES (?, ?, ?, ?, ?, ?)", rows)
        _record(con, "stations", url, len(rows))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(rows)


def _schools_from(body: bytes) -> list[tuple]:
    # utf-8-sig: the export may start with a byte-order mark, which would
    # otherwise glue itself to the first column's name.
    text = body.decode("utf-8-sig", errors="replace")
    return list(school_rows(io.StringIO(text)))


def _stations_from(body: bytes) -> list[tuple]:
    try:
        collection = json.loads(body.decode("utf-8-sig", errors="replace"))
    except ValueError as e:
        print(f"[pois] stations: not JSON ({e})", flush=True)
        return []
    return list(station_rows(collection)) if isinstance(collection, dict) else []


def build(db_path: Path, *,
          schools_file: Optional[Path] = None, stations_file: Optional[Path] = None,
          download: Callable[[str], Optional[bytes]] = fetch) -> int:
    """Both references; 0 when both were written, 1 when one kept its old table."""
    con = duckdb.connect(str(db_path))
    failed: list[str] = []
    try:
        for source, url, path, parse, write in (
            ("schools", SCHOOLS_URL, schools_file, _schools_from, write_schools),
            ("stations", STATIONS_URL, stations_file, _stations_from, write_stations),
        ):
            t0 = time.time()
            origin = str(path) if path else url
            body = path.read_bytes() if path else download(url)
            rows = parse(body) if body else []
            n = write(con, rows, origin)
            if n == 0:
                failed.append(source)
                print(f"[pois] {source}: nothing usable from {origin[:80]} — previous "
                      f"table kept", flush=True)
                continue
            print(f"[pois] {source}: {n:,} rows ({time.time() - t0:.1f}s)", flush=True)
        if not failed:
            levels = dict(con.execute(
                "SELECT level, count(*) FROM ref_schools GROUP BY level").fetchall())
            print("[pois] schools by level: " + ", ".join(
                f"{lv} {levels.get(lv, 0):,}" for lv in LEVELS), flush=True)
        return 1 if failed else 0
    finally:
        con.close()


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--schools-file", type=Path, default=None,
                    help="CSV de l'annuaire déjà téléchargé (au lieu de POIS_SCHOOLS_URL)")
    ap.add_argument("--stations-file", type=Path, default=None,
                    help="GeoJSON des gares déjà téléchargé (au lieu de POIS_STATIONS_URL)")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db, schools_file=args.schools_file, stations_file=args.stations_file)


if __name__ == "__main__":
    raise SystemExit(main())
