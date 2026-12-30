#!/usr/bin/env python3
"""Cadastral sections: DVF medians per section, and the outlines to draw them.

The map's finest choropleth is the cadastral section — « 33063000HT » is
INSEE 33063, prefix 000, section HT — each one coloured by the median €/m² of
the dwellings sold inside it. Two halves, both built here, never at request
time:

* **Medians** (`dvf_sections`, `dvf_sections_year`): DVF's parcel id holds the
  section in its first ten characters, so the sales are grouped on it. Same
  population as the H3 grid and `arpent.market` — dwellings, single-lot
  mutations, 200-30 000 €/m² — so a section median never contradicts the cell
  or the score next to it. One row per section and property type (`all`,
  `apartment`, `house`), plus one per year for the price trend.
* **Outlines** (`cadastre_sections`): Etalab's cadastre, one gzipped GeoJSON
  per department (~10 MB, 1 to 20 MB). Only the sections that hold at least
  one usable sale are kept — the others would be drawn empty — with their
  coordinates rounded to 1e-5° (about a metre) and simplified at the same
  tolerance: the full outlines of France weigh several GB, the kept ones a
  few hundred MB.

H3 stays the grid for the scoring (see build_h3.py: a section's area swings by
three orders of magnitude); sections are what a buyer recognises on a plan.

Run after build_dvf.py (which calls it), or alone:

    python docker/dvf/build_sections.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_sections.py .cache/dvf/dvf.duckdb --departments 33,75

Env vars:
    CADASTRE_DEPARTMENTS  comma-separated departments (default: every one DVF covers)
    CADASTRE_BASE         base URL of the departmental files (a mirror, say)
    CADASTRE_KEEP         "1" to keep the downloaded .json.gz (default "0")
"""
from __future__ import annotations

import argparse
import gzip
import importlib.util
import json
import os
import sys
import time
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

import duckdb

CADASTRE_BASE = os.getenv(
    "CADASTRE_BASE",
    "https://cadastre.data.gouv.fr/data/etalab-cadastre/latest/geojson/departements",
).rstrip("/")

# Kept in sync with build_h3.py and arpent.market (a test checks it): a section
# median and a cell median must describe the same sales.
PPSQM_MIN, PPSQM_MAX = 200.0, 30_000.0
MUTATION_KEY = (
    "date_mutation, valeur_fonciere, code_commune, "
    "adresse_nom_voie, adresse_numero"
)

# About a metre at French latitudes: finer than any section boundary is
# surveyed, coarse enough to halve the stored size.
PRECISION = 5
TOLERANCE = 1e-5

KINDS = {"apartment": "Appartement", "house": "Maison"}


def _sibling(name: str) -> Any:
    """A script of this directory, loaded by path: it is not a package, and
    these scripts are themselves loaded by path (build_dvf.py, arpent-init)."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None  # nosec B101 — a file of this directory
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The name of each commune, the same as the site's (arpent/commune_names.py).
_names = _sibling("build_names")
NAMES_SQL = f"CREATE OR REPLACE TEMP TABLE commune_names AS {_names.reference_names_sql()}"
_SECTION_CODE = _names.most_sales_code("codes")

CLEAN_SQL = f"""
SELECT * FROM (
    SELECT left(id_parcelle, 10) AS code, code_commune, type_local,
           year, price_per_sqm,
           count(*) OVER (PARTITION BY {MUTATION_KEY}) AS lots
    FROM dvf
    WHERE length(id_parcelle) >= 10
      AND price_per_sqm BETWEEN {PPSQM_MIN} AND {PPSQM_MAX}
      AND type_local IN ('Appartement', 'Maison')
      AND surface_reelle_bati > 0
) WHERE lots = 1
"""

# Each sale counts once in `all` and once under its own type.
_TYPED = f"""
WITH clean AS ({CLEAN_SQL})
SELECT *, 'all' AS kind FROM clean
UNION ALL
SELECT *, CASE type_local WHEN 'Appartement' THEN 'apartment' ELSE 'house' END AS kind
FROM clean
"""

# In three statements (`NAMES_SQL`, these two): in one query, the passes over
# the sales ran at once, and on the whole of France their memory spilled to disk
# until none was left.
STATS_SQL = f"""
CREATE OR REPLACE TEMP TABLE section_stats AS
WITH typed AS ({_TYPED})
SELECT code, kind,
       histogram(code_commune)            AS codes,
       count(*)                           AS n,
       quantile_cont(price_per_sqm, 0.25) AS p25_ppsqm,
       median(price_per_sqm)              AS median_ppsqm,
       quantile_cont(price_per_sqm, 0.75) AS p75_ppsqm,
       max(year)                          AS last_year
FROM typed GROUP BY code, kind
"""

# One commune for a section, whatever the type: that of most of its sales.
AGGREGATE_SQL = f"""
CREATE OR REPLACE TABLE dvf_sections AS
WITH owners AS (
    SELECT code, {_SECTION_CODE} AS code_commune FROM section_stats WHERE kind = 'all'
)
SELECT stats.code, stats.kind, owners.code_commune, names.nom_commune AS commune,
       stats.* EXCLUDE (code, kind, codes)
FROM section_stats AS stats JOIN owners ON owners.code = stats.code
LEFT JOIN commune_names AS names ON names.code_commune = owners.code_commune
"""

YEARS_SQL = f"""
CREATE OR REPLACE TABLE dvf_sections_year AS
WITH typed AS ({_TYPED})
SELECT code, kind, year, count(*) AS n, median(price_per_sqm) AS median_ppsqm
FROM typed GROUP BY code, kind, year
"""

SECTIONS_DDL = """
CREATE TABLE IF NOT EXISTS cadastre_sections (
    code             VARCHAR,
    code_departement VARCHAR,
    code_commune     VARCHAR,
    prefixe          VARCHAR,
    section          VARCHAR,
    w DOUBLE, s DOUBLE, e DOUBLE, n DOUBLE,
    lat DOUBLE, lng DOUBLE,
    geometry         VARCHAR
)
"""


def department_of(code_commune: str) -> str:
    """« 33063 » → « 33 », « 2A004 » → « 2A », « 97411 » → « 974 »."""
    return code_commune[:3] if code_commune.startswith("97") else code_commune[:2]


def departments_from_env() -> Optional[list[str]]:
    raw = os.getenv("CADASTRE_DEPARTMENTS", "").strip()
    return [d.strip().upper() for d in raw.split(",") if d.strip()] or None


def dvf_departments(con: Any) -> list[str]:
    """Every department DVF has a sale in, which is where sections are needed."""
    rows = con.execute(
        "SELECT DISTINCT code_commune FROM dvf WHERE code_commune IS NOT NULL"
    ).fetchall()
    return sorted({department_of(str(r[0])) for r in rows if r[0]})


def has_parcel_ids(con: Any) -> bool:
    cols = {r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'dvf'"
    ).fetchall()}
    return "id_parcelle" in cols


def aggregate(con: Any) -> int:
    """(Re)build the section medians; returns how many sections have sales."""
    con.execute(NAMES_SQL)
    con.execute(STATS_SQL)
    con.execute(AGGREGATE_SQL)
    con.execute("DROP TABLE section_stats")
    con.execute(YEARS_SQL)
    return int(con.execute(
        "SELECT count(*) FROM dvf_sections WHERE kind = 'all'").fetchone()[0])


def download(dep: str, dest: Path) -> bool:
    url = f"{CADASTRE_BASE}/{dep}/cadastre-{dep}-sections.json.gz"
    print(f"[sections] download {url}", flush=True)
    try:
        # The URL is a constant base and a department code from our own DVF table.
        with urllib.request.urlopen(url, timeout=120) as r:  # nosec B310
            if r.status != 200:
                print(f"[sections] {dep}: HTTP {r.status}, skip", flush=True)
                return False
            dest.write_bytes(r.read())
        print(f"[sections] {dep}: saved {dest.stat().st_size / 1e6:.1f} MB", flush=True)
        return True
    except Exception as e:
        print(f"[sections] {dep}: download failed: {e}", flush=True)
        return False


def iter_features(path: Path) -> Iterator[dict]:
    """The features of an Etalab file without loading it whole.

    Etalab writes one feature per line between the collection's opening and
    closing lines, so a department streams in constant memory. A collection
    written on a single line (a hand-made fixture) is read in one go.
    """
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip().rstrip(",")
            if line.startswith('{"type":"Feature",') or line.startswith('{"type": "Feature",'):
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
            elif line.startswith("{") and line.endswith("}"):
                try:
                    whole = json.loads(line)
                except ValueError:
                    continue
                yield from whole.get("features") or []


def _perpendicular(p: list[float], a: list[float], b: list[float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == 0 and dy == 0:
        return float(((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5)
    return float(abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0])
                 / (dx * dx + dy * dy) ** 0.5)


def simplify_ring(ring: list[list[float]], tolerance: float = TOLERANCE) -> list[list[float]]:
    """Douglas–Peucker on a closed ring, after rounding to PRECISION.

    Iterative (a coastline section has thousands of vertices: no recursion
    limit), and a ring never drops below the four points GeoJSON requires —
    a sliver that would collapse keeps its rounded vertices instead.
    """
    pts: list[list[float]] = []
    for x, y, *_ in ring:
        p = [round(float(x), PRECISION), round(float(y), PRECISION)]
        if not pts or p != pts[-1]:
            pts.append(p)
    if len(pts) < 4:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        lo, hi = stack.pop()
        best, idx = 0.0, -1
        for i in range(lo + 1, hi):
            d = _perpendicular(pts[i], pts[lo], pts[hi])
            if d > best:
                best, idx = d, i
        if idx >= 0 and best > tolerance:
            keep[idx] = True
            stack.extend(((lo, idx), (idx, hi)))
    out = [p for p, k in zip(pts, keep, strict=True) if k]
    # A closed ring starts and ends on the same point (the chord is a point,
    # measured as such); a sliver that collapses keeps its rounded ring.
    return out if len(out) >= 4 else pts


def simplify(geometry: dict) -> Optional[dict]:
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if kind == "Polygon":
        polys = [coords]
    elif kind == "MultiPolygon":
        polys = coords
    else:
        return None
    out = []
    for poly in polys:
        rings = [simplify_ring(r) for r in poly if r]
        rings = [r for r in rings if len(r) >= 4]
        if rings:
            out.append(rings)
    if not out:
        return None
    if len(out) == 1:
        return {"type": "Polygon", "coordinates": out[0]}
    return {"type": "MultiPolygon", "coordinates": out}


def section_row(feature: dict) -> Optional[tuple]:
    """One `cadastre_sections` row, or None for a feature that is not a section."""
    props = feature.get("properties") or {}
    code = str(props.get("id") or feature.get("id") or "")
    if len(code) != 10:
        return None
    geometry = simplify(feature.get("geometry") or {})
    if geometry is None:
        return None
    rings = (geometry["coordinates"] if geometry["type"] == "Polygon"
             else [r for poly in geometry["coordinates"] for r in poly])
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    code_commune = str(props.get("commune") or code[:5])
    return (
        code, department_of(code_commune), code_commune,
        str(props.get("prefixe") or code[5:8]), code[8:].lstrip("0") or code[8:],
        min(xs), min(ys), max(xs), max(ys),
        (min(ys) + max(ys)) / 2, (min(xs) + max(xs)) / 2,
        json.dumps(geometry, separators=(",", ":")),
    )


def write_sections(con: Any, features: Iterable[dict], keep: Optional[set[str]],
                   department: Optional[str] = None) -> int:
    """Replace a department's outlines (all of them when `department` is None)."""
    con.execute(SECTIONS_DDL)
    if department is None:
        con.execute("DELETE FROM cadastre_sections")
    else:
        con.execute("DELETE FROM cadastre_sections WHERE code_departement = ?", [department])
    batch: list[tuple] = []
    total = 0
    for feature in features:
        code = str((feature.get("properties") or {}).get("id") or feature.get("id") or "")
        if keep is not None and code not in keep:
            continue
        row = section_row(feature)
        if row is None:
            continue
        batch.append(row)
        if len(batch) >= 5000:
            con.executemany(f"INSERT INTO cadastre_sections VALUES ({','.join('?' * 12)})", batch)
            total += len(batch)
            batch = []
    if batch:
        con.executemany(f"INSERT INTO cadastre_sections VALUES ({','.join('?' * 12)})", batch)
        total += len(batch)
    return total


def build(db_path: Path, departments: Optional[list[str]] = None,
          fetch: Callable[[str, Path], bool] = download,
          workdir: Optional[Path] = None) -> int:
    """Medians, then outlines department by department. 0 when everything came."""
    con = duckdb.connect(str(db_path))
    try:
        if not has_parcel_ids(con):
            print("[sections] dvf has no id_parcelle column — re-run build_dvf.py "
                  "(it adds the column and refills it year by year)", flush=True)
            return 1
        t0 = time.time()
        found = aggregate(con)
        print(f"[sections] {found:,} sections with sales ({time.time() - t0:.1f}s)", flush=True)
        if found == 0:
            print("[sections] no sale carries a parcel id yet — nothing to draw", flush=True)
            return 1
        keep = {r[0] for r in con.execute(
            "SELECT code FROM dvf_sections WHERE kind = 'all'").fetchall()}
        deps = departments or dvf_departments(con)
        tmp = workdir or Path(os.getenv("CADASTRE_TMP", "/tmp/cadastre"))
        tmp.mkdir(parents=True, exist_ok=True)
        keep_files = os.getenv("CADASTRE_KEEP", "0") == "1"
        failed: list[str] = []
        drawn = 0
        for dep in deps:
            path = tmp / f"cadastre-{dep}-sections.json.gz"
            if not path.exists() and not fetch(dep, path):
                failed.append(dep)
                continue
            n = write_sections(con, iter_features(path), keep, dep)
            drawn += n
            print(f"[sections] {dep}: {n:,} outlines", flush=True)
            if not keep_files:
                try:
                    path.unlink()
                except OSError:
                    pass
        con.execute("ANALYZE")
        print(f"[sections] DONE — {drawn:,} outlines over {len(deps) - len(failed)} "
              f"department(s)", flush=True)
        if failed:
            print(f"[sections] WARNING — no outline for: {failed}", flush=True)
        return 1 if failed else 0
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--departments", default="", help="33,75 (default: all of DVF's)")
    args = ap.parse_args()
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    deps = [d.strip().upper() for d in args.departments.split(",") if d.strip()]
    return build(args.db, departments=deps or departments_from_env())


if __name__ == "__main__":
    raise SystemExit(main())
