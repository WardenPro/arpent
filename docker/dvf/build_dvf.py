"""Build a DuckDB database of DVF (Demandes Valeurs Foncières) from
Etalab's official geo-dvf yearly files.

Lists the yearly `full-<year>.csv.gz` files of the data.gouv.fr dataset
« Demandes de valeurs foncières géolocalisées », downloads the requested
years and ingests them into a single `dvf` table indexed for fast lookups by
postal code, INSEE code, type_local, and year.

Re-running with the same year refreshes that year: Etalab republishes the
files twice a year, and the most recent year is first published for its
first half only (`full-2026-s1.csv.gz`), then replaced by the whole year.

Once the years are in, the table is rewritten in the order its readers ask
for it (`ORDER`). `python build_dvf.py --tidy` does that alone, on a file
built before the rows were ordered: nothing is downloaded.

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

import importlib.util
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

# The order the rows are stored in. DuckDB keeps the min and max of each
# column for every row group (122 880 rows) and skips the row groups a filter
# cannot match, so what a query reads depends on what sits together. Etalab
# publishes a file per year, department after department: a commune was in
# one row group per year at least, and the sales around a point in most of
# the table (127 row groups read out of 178, on the whole of France).
#
# A commune's sales together, in the order of the INSEE codes, and inside it
# the parcels in the order of their id, whose first ten characters are the
# cadastral section. Measured with every query that reads the table
# (perf/bench_layout.py), row groups read per query:
#
#                               around a point   a commune   a parcel
#     year, department (was)         127            19          15
#     this order                      30             3           2
#     along a space-filling curve      9           137         111
#
# The curve is the best for a rectangle and the worst for everything else:
# INSEE codes are not in the order of the map, so their min and max per row
# group no longer exclude anything, and the commune sheet, the yields, the
# price history and the `dvf` tool each read most of the table, slower than
# before any ordering. This order makes every reader faster: a department is
# compact on the map, a commune more so, a section more still.
ORDER = "code_commune, id_parcelle, date_mutation"
# Written on the table once it is in that order, for `arpent-init` to tell a
# file built before this from one that is (arpent/bootstrap.py).
MARK = f"rows ordered by {ORDER}"
INDEXED = ("code_postal", "code_commune", "year", "type_local")


def _sibling(name: str):
    """A script of this directory, loaded by path: it is not a package, and
    these scripts are themselves loaded by path (arpent-init)."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# One name per commune, written beside the sales when they are ordered, for the
# site to read without counting the spellings again (arpent/commune_names.py).
NAMES_SQL = _sibling("build_names").reference_names_sql()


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
    # The year lands after the rows already there, in Etalab's order: the
    # table is no longer in `ORDER` until `sort` has run. `sort` makes the
    # indexes again, so they are not kept up to date row by row meanwhile.
    con.execute("COMMENT ON TABLE dvf IS NULL")
    # The names counted on the sales there until now: `sort` counts them again.
    con.execute("DROP TABLE IF EXISTS dvf_communes")
    _unindex(con)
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
    _index(con)


def _index(con: duckdb.DuckDBPyConnection) -> None:
    for col in INDEXED:
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_dvf_{col} ON dvf({col});")


def _unindex(con: duckdb.DuckDBPyConnection) -> None:
    for col in INDEXED:
        con.execute(f"DROP INDEX IF EXISTS idx_dvf_{col}")


def _scratch(con: duckdb.DuckDBPyConnection) -> Path:
    """Where the sorted rows wait while the table is rewritten: next to the file."""
    path = con.execute("SELECT path FROM duckdb_databases() "
                       "WHERE database_name = current_database()").fetchone()[0]
    return Path(f"{path}.sorting")


def _drop_scratch(scratch: Path) -> None:
    for f in (scratch, scratch.with_name(scratch.name + ".wal")):
        f.unlink(missing_ok=True)


def _recover(con: duckdb.DuckDBPyConnection) -> None:
    """Put back the sales of a sort that died halfway.

    `sort` empties the table once every row is safe in its scratch file, then
    fills it again. Killed in between, it leaves no sale here and all of them
    there: they are read back. A scratch file next to a table that has its
    rows is from a sort that died earlier, or later: it is only removed.
    """
    scratch = _scratch(con)
    if not scratch.exists():
        return
    try:
        if con.execute("SELECT count(*) FROM dvf").fetchone()[0] == 0:
            con.execute(f"ATTACH '{scratch}' AS sorting (READ_ONLY)")
            try:
                con.execute("INSERT INTO dvf BY NAME SELECT * FROM sorting.dvf")
                print("[dvf] sales restored from an interrupted sort", flush=True)
            finally:
                con.execute("DETACH sorting")
    except duckdb.Error as e:
        # Unreadable, or without its table: the sort died before it was whole.
        print(f"[dvf] leftover {scratch.name} ignored ({e})", flush=True)
    finally:
        _drop_scratch(scratch)


def _sorted_copy(con: duckdb.DuckDBPyConnection) -> None:
    """Fill `sorting.dvf` with the sales in `ORDER`, a department at a time.

    One ORDER BY over the whole table gives the same rows, and has to hold
    them all at once: on the whole of France it spilled 3.5 GB next to the
    file and took the process to 1.7 GB. `ORDER` starts with the commune,
    whose code starts with its department: the departments one after the
    other, each sorted in memory, are the whole table in order.
    """
    con.execute("CREATE TABLE sorting.dvf AS SELECT * FROM dvf LIMIT 0")
    starts = [r[0] for r in con.execute(
        "SELECT DISTINCT left(code_commune, 2) AS start FROM dvf "
        "WHERE code_commune IS NOT NULL ORDER BY start").fetchall()]
    # Bounds on the column itself, not on its first two characters: DuckDB
    # then skips the row groups that hold nothing of the department.
    for start, following in zip(starts, [*starts[1:], None], strict=False):
        where, bounds = "code_commune >= ?", [start]
        if following is not None:
            where, bounds = where + " AND code_commune < ?", [start, following]
        con.execute(f"INSERT INTO sorting.dvf SELECT * FROM dvf WHERE {where} "
                    f"ORDER BY {ORDER}", bounds)
    # An ORDER BY puts the sales without commune last: so do they come here.
    con.execute("INSERT INTO sorting.dvf SELECT * FROM dvf WHERE code_commune IS NULL "
                f"ORDER BY {ORDER}")


def sort(con: duckdb.DuckDBPyConnection) -> None:
    """Rewrite the sales in `ORDER`, with their indexes, and mark the table.

    The years are ingested one after the other, so the order can only be
    given once they are all in: one more pass over the table.

    The sorted rows go to a scratch file first, then back in place of the old
    ones. Sorting straight into the file (CREATE OR REPLACE ... ORDER BY)
    writes the new table after the old one and frees the old one's blocks in
    the middle: a DuckDB file only shrinks from its end, so it kept the size of
    both for good (2.2 GB for 0.95 GB of data, measured). Emptied first, the
    file takes the sorted rows where the old ones were.
    """
    _recover(con)
    scratch = _scratch(con)
    con.execute(f"ATTACH '{scratch}' AS sorting")
    try:
        _sorted_copy(con)
        con.execute("CHECKPOINT sorting")
        # From here to the INSERT the rows are in the scratch file alone:
        # `_recover` reads them back if this process dies.
        _unindex(con)
        con.execute("TRUNCATE dvf")
        con.execute("CHECKPOINT")
        # A plain scan of one table keeps the order of its rows.
        con.execute("INSERT INTO dvf BY NAME SELECT * FROM sorting.dvf")
    finally:
        con.execute("DETACH sorting")
    _drop_scratch(scratch)
    # Made on rows a commune holds together, the indexes are four times smaller.
    _index(con)
    con.execute(f"CREATE OR REPLACE TABLE dvf_communes AS {NAMES_SQL} ORDER BY code_commune")
    con.execute(f"COMMENT ON TABLE dvf IS '{MARK}'")
    con.execute("CHECKPOINT")


def is_tidy(con: duckdb.DuckDBPyConnection) -> bool:
    """Whether the sales of this file are stored in `ORDER`."""
    row = con.execute(
        "SELECT comment FROM duckdb_tables() WHERE table_name = 'dvf'").fetchone()
    return row is not None and row[0] == MARK


def tidy(path: Path) -> None:
    """Put the sales a file already holds in `ORDER`: the same rows, read
    faster. For a file built before the rows were ordered, or whose years
    were merged by hand; nothing is downloaded."""
    con = duckdb.connect(str(path))
    try:
        _init_schema(con)  # a file older than `id_parcelle` gets the column first
        sort(con)
    finally:
        con.close()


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
    _recover(con)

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

    # Not when no year came and the rows are in order already: a run that
    # downloaded nothing has nothing to rewrite.
    if not is_tidy(con):
        t0 = time.time()
        sort(con)
        print(f"[dvf] rows ordered by {ORDER} in {time.time() - t0:.1f}s", flush=True)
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
    db_total = sum(n for _, n in covered)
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


def _build_reference(db_path: Path, name: str, label: str, *,
                     error_label: str, skip_label: str | None = None) -> None:
    """Load a sibling script by path in the standalone Docker build context.

    Each reference can be rebuilt separately. Report failures and keep the sales.
    """
    script = Path(__file__).resolve().with_name(f"build_{name}.py")
    if not script.exists():
        print(f"[dvf] {script.name} missing — skipping {skip_label or label}", flush=True)
        return
    try:
        spec = importlib.util.spec_from_file_location(script.stem, script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        print(f"[dvf] building {label}", flush=True)
        if name == "sections":
            module.build(db_path, departments=module.departments_from_env())
        else:
            module.build(db_path)
    except Exception as e:
        print(f"[dvf] {error_label} failed ({type(e).__name__}: {e}) — run "
              f"`python {script} {db_path}` once the cause is fixed", flush=True)


def _build_h3(db_path: Path) -> None:
    _build_reference(db_path, "h3", "the H3 grid", error_label="H3 grid")


def _build_sections(db_path: Path) -> None:
    _build_reference(db_path, "sections", "the cadastral sections", error_label="sections")


def _build_pois(db_path: Path) -> None:
    _build_reference(db_path, "pois", "the stations and schools reference",
                     error_label="stations and schools", skip_label="stations and schools")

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
    _build_reference(db_path, "rents", "the rents per commune", error_label="rents")


if __name__ == "__main__":
    if sys.argv[1:] == ["--tidy"]:
        tidy(Path(os.getenv("DVF_DB_PATH", "/data/dvf.duckdb")))
        sys.exit(0)
    sys.exit(main())
