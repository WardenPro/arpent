"""Build a DuckDB database of DVF (Demandes Valeurs Foncières) from
Etalab's official geo-dvf yearly files.

Lists the yearly `full-<year>.csv.gz` files of the data.gouv.fr dataset
« Demandes de valeurs foncières géolocalisées », downloads the requested
years and ingests them into a single `dvf` table indexed for fast lookups by
postal code, INSEE code, type_local, and year.

Re-running with the same year refreshes that year: Etalab republishes the
files twice a year, and the most recent year is first published for its
first half only (`full-2026-s1.csv.gz`), then replaced by the whole year.

Env vars:
    DVF_YEARS      comma-separated years, or "auto" (default) to ingest
                   every year Etalab currently publishes
    DVF_DB_PATH    output DB path (default: /data/dvf.duckdb)
    DVF_KEEP_CSV   "1" to keep downloaded .csv.gz (default: "0")
    DVF_TMP_DIR    where the .csv.gz are downloaded (default: /tmp/dvf; a
                   few GB, so on disk when /tmp is a small tmpfs)
    DVF_SKIP_H3    "1" to leave the map's grid as it is (build_h3.py)
    DVF_SKIP_SECTIONS "1" to keep the previous cadastral sections
    DVF_SKIP_POIS  "1" to keep the previous stations and schools (build_pois.py)
    DVF_SKIP_PLACES "1" to keep the previous shops, health and stops (build_places.py)
    DVF_SKIP_RENTS "1" to keep the previous rents per commune (build_rents.py)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import duckdb

# The dataset's resource list, not a file tree: the former tree
# (files.data.gouv.fr/geo-dvf/latest/csv/<year>/full.csv.gz) is an archive
# frozen at the spring 2026 release, which stops at 2025 and is due to be
# deleted. Each release now lands as a new resource URL, so the URLs are read
# from the API rather than built.
DATASET_API = (
    "https://www.data.gouv.fr/api/1/datasets/"
    "demandes-de-valeurs-foncieres-geolocalisees/"
)
# `full-2025.csv.gz`, `full-2026-s1.csv.gz`, `full-2021-s2.csv.gz`. The
# single-file export (`dvf.csv.gz`, every year in one) does not match.
_YEAR_FILE = re.compile(r"/full-(\d{4})(-s[12])?\.csv\.gz$")
# DVF is a rolling window: Etalab keeps ~5 years online and drops the
# oldest one each spring. Hardcoding years silently under-builds the DB the
# moment the window moves, so list what is published instead — that is how
# the shipped DB ended up holding a single year.
DEFAULT_YEARS = "auto"


def published_files(resources: list[dict]) -> dict[int, str]:
    """Year → download URL of its yearly file, from the dataset's resources.

    A whole-year file wins over a half-year one for the same year, should a
    release carry both.
    """
    found: dict[int, tuple[bool, str]] = {}
    for resource in resources:
        url = resource.get("url") or ""
        match = _YEAR_FILE.search(url)
        if not match:
            continue
        year, partial = int(match.group(1)), match.group(2) is not None
        if year not in found or (found[year][0] and not partial):
            found[year] = (partial, url)
    return {year: url for year, (_, url) in sorted(found.items())}


def fetch_published_files() -> dict[int, str]:
    """The yearly files data.gouv.fr publishes today; empty when unreachable."""
    try:
        with urllib.request.urlopen(DATASET_API, timeout=30) as r:
            payload = json.load(r)
    except Exception as e:
        print(f"[dvf] data.gouv.fr listing failed: {e}", flush=True)
        return {}
    return published_files(payload.get("resources") or [])


def discover_years() -> list[int]:
    """Years currently published upstream, oldest first."""
    return list(fetch_published_files())


def _download(year: int, url: str, dest: Path) -> bool:
    print(f"[dvf] download {url}", flush=True)
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            if r.status != 200:
                print(f"[dvf] {year}: HTTP {r.status}, skip", flush=True)
                return False
            dest.write_bytes(r.read())
        print(f"[dvf] {year}: saved {dest.stat().st_size/1e6:.1f} MB", flush=True)
        return True
    except Exception as e:
        print(f"[dvf] {year}: download failed: {e}", flush=True)
        return False


def _ingest(con: duckdb.DuckDBPyConnection, year: int, csv_gz: Path) -> int:
    # Drop existing rows for this year (idempotent refresh)
    con.execute("DELETE FROM dvf WHERE year = ?", [year])
    # geo-dvf full.csv has a stable header; let DuckDB infer types.
    # BY NAME: a DB built before a column was added keeps its column order,
    # and the new one is appended by `_init_schema` at the end of the table.
    con.execute(
        f"""
        INSERT INTO dvf BY NAME
        SELECT
            CAST(date_mutation AS DATE)             AS date_mutation,
            CAST(strftime(CAST(date_mutation AS DATE), '%Y') AS INTEGER) AS year,
            nature_mutation,
            CAST(valeur_fonciere AS DOUBLE)         AS valeur_fonciere,
            adresse_numero,
            adresse_suffixe,
            adresse_nom_voie,
            adresse_code_voie,
            code_postal,
            code_commune,
            nom_commune,
            code_departement,
            type_local,
            CAST(surface_reelle_bati AS DOUBLE)     AS surface_reelle_bati,
            CAST(nombre_pieces_principales AS INTEGER) AS nombre_pieces_principales,
            CAST(surface_terrain AS DOUBLE)         AS surface_terrain,
            CAST(longitude AS DOUBLE)               AS longitude,
            CAST(latitude  AS DOUBLE)               AS latitude,
            CAST(id_parcelle AS VARCHAR)            AS id_parcelle,
            CASE
                WHEN surface_reelle_bati IS NULL OR surface_reelle_bati < 5 THEN NULL
                ELSE CAST(valeur_fonciere AS DOUBLE) / CAST(surface_reelle_bati AS DOUBLE)
            END                                     AS price_per_sqm
        FROM read_csv_auto('{csv_gz}', compression='gzip',
                           header=True, sample_size=-1,
                           types={{'code_postal': 'VARCHAR',
                                   'code_commune': 'VARCHAR',
                                   'code_departement': 'VARCHAR',
                                   'id_parcelle': 'VARCHAR'}})
        """
    )
    return con.execute("SELECT count(*) FROM dvf WHERE year = ?", [year]).fetchone()[0]


def _init_schema(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS dvf (
            date_mutation               DATE,
            year                        INTEGER,
            nature_mutation             VARCHAR,
            valeur_fonciere             DOUBLE,
            adresse_numero              VARCHAR,
            adresse_suffixe             VARCHAR,
            adresse_nom_voie            VARCHAR,
            adresse_code_voie           VARCHAR,
            code_postal                 VARCHAR,
            code_commune                VARCHAR,
            nom_commune                 VARCHAR,
            code_departement            VARCHAR,
            type_local                  VARCHAR,
            surface_reelle_bati         DOUBLE,
            nombre_pieces_principales   INTEGER,
            surface_terrain             DOUBLE,
            longitude                   DOUBLE,
            latitude                    DOUBLE,
            price_per_sqm               DOUBLE,
            id_parcelle                 VARCHAR
        );
        """
    )
    # The parcel id (« 33063000HT0123 ») carries the cadastral section in its
    # first ten characters: the section choropleth and the building sheet read
    # it. A DB built before it existed gains the column here; its rows stay
    # NULL until their year is ingested again.
    con.execute("ALTER TABLE dvf ADD COLUMN IF NOT EXISTS id_parcelle VARCHAR")
    for col in ("code_postal", "code_commune", "year", "type_local"):
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_dvf_{col} ON dvf({col});")


def main() -> int:
    raw_years = os.getenv("DVF_YEARS", DEFAULT_YEARS).strip()
    files = fetch_published_files()
    if not files:
        print("[dvf] no year available upstream — aborting", flush=True)
        return 1
    print(f"[dvf] published years: {list(files)}", flush=True)
    if raw_years.lower() == "auto":
        years = list(files)
    else:
        years = [int(y) for y in raw_years.split(",") if y.strip()]
    db_path = Path(os.getenv("DVF_DB_PATH", "/data/dvf.duckdb"))
    keep_csv = os.getenv("DVF_KEEP_CSV", "0") == "1"

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(os.getenv("DVF_TMP_DIR", "/tmp/dvf"))
    tmpdir.mkdir(parents=True, exist_ok=True)

    print(f"[dvf] target DB: {db_path}", flush=True)
    print(f"[dvf] years: {years}", flush=True)

    con = duckdb.connect(str(db_path))
    _init_schema(con)

    total = 0
    for y in years:
        csv_gz = tmpdir / f"dvf-{y}.csv.gz"
        if not csv_gz.exists():
            if y not in files:
                print(f"[dvf] {y}: not published on data.gouv.fr, skip", flush=True)
                continue
            if not _download(y, files[y], csv_gz):
                continue
        t0 = time.time()
        n = _ingest(con, y, csv_gz)
        dt = time.time() - t0
        total += n
        print(f"[dvf] {y}: ingested {n:,} rows in {dt:.1f}s", flush=True)
        if not keep_csv:
            try:
                csv_gz.unlink()
            except OSError:
                pass

    con.execute("ANALYZE")
    size = db_path.stat().st_size / 1e6
    print(f"[dvf] ingested this run: {total:,} rows", flush=True)

    # Report what the DB actually holds, not just what this run added — a
    # failed download used to be a one-line warning scrolled off the top,
    # leaving a DB that looked fine and silently covered one year.
    covered = con.execute(
        "SELECT year, count(*) FROM dvf GROUP BY year ORDER BY year"
    ).fetchall()
    for y, n in covered:
        print(f"[dvf]   {y}: {n:,} rows", flush=True)
    missing = sorted(set(years) - {y for y, _ in covered})
    if missing:
        print(f"[dvf] WARNING — requested but absent: {missing}", flush=True)
    db_total = con.execute("SELECT count(*) FROM dvf").fetchone()[0]
    con.close()

    # The map reads `dvf_h3`, not `dvf`. Rebuilding the sales without the grid
    # would leave the two out of sync with nothing saying so, so it is part of
    # the build rather than a step to remember.
    if os.getenv("DVF_SKIP_H3", "0") != "1":
        _build_h3(db_path)
    # Same reasoning for the cadastral sections: their medians come from the
    # sales just ingested. Downloads the Etalab section outlines (~10 MB per
    # department); DVF_SKIP_SECTIONS=1 leaves the previous ones in place.
    if os.getenv("DVF_SKIP_SECTIONS", "0") != "1":
        _build_sections(db_path)
    # Stations and schools for the « near a station / a school » search: two
    # small national files (~4 MB), refreshed daily upstream. DVF_SKIP_POIS=1
    # leaves the previous reference in place.
    if os.getenv("DVF_SKIP_POIS", "0") != "1":
        _build_pois(db_path)
    # Shops, health and public-transport stops for the « Environs » of an ad:
    # the BPE (~170 MB) and one Overpass query per region (~10 min).
    # DVF_SKIP_PLACES=1 leaves the previous ones in place.
    if os.getenv("DVF_SKIP_PLACES", "0") != "1":
        _build_places(db_path)
    # Rents per commune (« Carte des loyers »), for a cash-flow where no ad
    # was cached: four national files (~10 MB), one edition a year.
    # DVF_SKIP_RENTS=1 leaves the previous reference in place.
    if os.getenv("DVF_SKIP_RENTS", "0") != "1":
        _build_rents(db_path)

    print(
        f"[dvf] DONE — DB total: {db_total:,} rows over {len(covered)} year(s), "
        f"{size:.1f} MB",
        flush=True,
    )
    return 1 if missing else 0


def _build_h3(db_path: Path) -> None:
    """Aggregate the sales onto the H3 grid (build_h3.py, same directory).

    Imported by path rather than as a module: this directory is a Docker build
    context, not an installed package. A failure here is reported but does not
    fail the DVF build — the sales table is the valuable part, and the grid can
    be rebuilt on its own.
    """
    import importlib.util

    script = Path(__file__).resolve().parent / "build_h3.py"
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping the H3 grid", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location("build_h3", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print("[dvf] building the H3 grid", flush=True)
        module.build(db_path)
    except Exception as e:
        print(f"[dvf] H3 grid failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


def _build_sections(db_path: Path) -> None:
    """Section medians and outlines (build_sections.py, same directory).

    Same contract as `_build_h3`: loaded by path, and a failure is reported
    without failing the sales build.
    """
    import importlib.util

    script = Path(__file__).resolve().parent / "build_sections.py"
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping the cadastral sections", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location("build_sections", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print("[dvf] building the cadastral sections", flush=True)
        module.build(db_path, departments=module.departments_from_env())
    except Exception as e:
        print(f"[dvf] sections failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


def _build_pois(db_path: Path) -> None:
    """Stations and schools (build_pois.py, same directory).

    Same contract as `_build_h3`: loaded by path, and a failure is reported
    without failing the sales build — the previous reference stays.
    """
    import importlib.util

    script = Path(__file__).resolve().parent / "build_pois.py"
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping stations and schools", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location("build_pois", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print("[dvf] building the stations and schools reference", flush=True)
        module.build(db_path)
    except Exception as e:
        print(f"[dvf] stations and schools failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


def _build_places(db_path: Path) -> None:
    """Shops, health and stops (build_places.py, same directory).

    Same contract as `_build_h3`: loaded by path, and a failure is reported
    without failing the sales build — the previous places stay.
    """
    import importlib.util

    script = Path(__file__).resolve().parent / "build_places.py"
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping shops, health and stops", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location("build_places", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print("[dvf] building the shops, health and stops", flush=True)
        module.build(db_path)
    except Exception as e:
        print(f"[dvf] shops, health and stops failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


def _build_rents(db_path: Path) -> None:
    """Rents per commune (build_rents.py, same directory).

    Same contract as `_build_h3`: loaded by path, and a failure is reported
    without failing the sales build — the previous reference stays.
    """
    import importlib.util

    script = Path(__file__).resolve().parent / "build_rents.py"
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping the rents per commune", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location("build_rents", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print("[dvf] building the rents per commune", flush=True)
        module.build(db_path)
    except Exception as e:
        print(f"[dvf] rents failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


if __name__ == "__main__":
    sys.exit(main())
