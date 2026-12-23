#!/usr/bin/env python3
"""Living conditions per commune: safety, hospitals, shops, leisure, trains.

What the zone analysis says of a commune beyond its prices, from two national
files (Licence Ouverte v2.0):

* **Safety** — the SSMSI's « base statistique communale de la délinquance
  enregistrée par la police et la gendarmerie nationales » (ministère de
  l'Intérieur, data.gouv.fr, ~16 MB of Parquet, two editions a year): the
  facts recorded in each commune, by the place they happened. Four indicators
  are kept, each as its mean yearly rate over the last three years: a small
  town's single year moves with a handful of facts. SSMSI publishes a commune's
  figure only when it is large enough three years in a row, or nil three years
  in a row; for the others it gives the mean rate of the department's
  unpublished communes, kept here and flagged (`*_published` false).
* **Everything else** — INSEE's « Base permanente des équipements » (BPE, ~170
  MB of Parquet, the file build_places.py reads too): emergency departments
  (D106), maternity units (D107), general practitioners (D265), shops (domain
  B) and restaurants (A504), sport, leisure and culture (domain F), passenger
  stations (E107 to E109).

No official ranking of the well-being of every commune exists. `score` is
Arpent's own: five criteria of equal weight, each a commune's place (0 to 100,
100 the best) among the communes of its size (`size_class`), then their mean.

    safety    mean place on the four rates
    health    mean place on the distance to an emergency department and on the
              general practitioners per inhabitant
    shops     shops and restaurants per inhabitant
    leisure   sport, leisure and culture equipments per inhabitant
    station   distance to a passenger station

Distances are straight lines from the middle of the commune's equipments. Below
NEAR_EMERGENCY_KM and NEAR_STATION_KM they all count the same: a few hundred
metres more do not make a town worse. Communes under MIN_RANKED inhabitants
keep their figures and get no score: 81 % of the safety figures behind it are
not published there (49 % between 2 000 and 5 000 inhabitants, 9 % between
5 000 and 10 000, about none above).

Three tables, rewritten together (a source missing or unreadable leaves the
previous ones in place):

    ref_living(code_commune, population, size_class, lat, lng, …)
    ref_hospitals(kind, name, code_commune, lat, lng)   kind: emergency, maternity
    ref_living_meta(source, url, from_year, to_year, rows, built_at)

Paris, Lyon and Marseille are there by arrondissement, compared with one
another: the BPE files nothing under the city itself.

Run alone (the worker's `arpent-init` runs it every 6 months):

    python docker/dvf/build_living.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_living.py .cache/dvf/dvf.duckdb \\
        --safety-file communes.parquet --bpe-file BPE25.parquet

DuckDB refuses to write a file other processes have open: stop the site and
the MCP server first.

Env vars:
    LIVING_SAFETY_URL     the SSMSI's communal Parquet file, instead of the latest
    PLACES_BPE_URL        the BPE Parquet file (shared with build_places.py)

Standalone on purpose (no `arpent` import): the DVF builder image holds this
directory and nothing else.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import duckdb

SAFETY_DATASET = "https://www.data.gouv.fr/api/1/datasets/621df2954fa5a3b5a023e23c/"
SAFETY_URL = os.getenv("LIVING_SAFETY_URL", "").strip()
BPE_URL = os.getenv(
    "PLACES_BPE_URL",
    "https://www.insee.fr/fr/statistiques/fichier/8217525/BPE25.parquet",
)

# Our column → the SSMSI's indicator. A rate per 1 000 dwellings for the
# burglaries, per 1 000 inhabitants for the others.
INDICATORS = {
    "burglary": "Cambriolages de logement",
    "violence": "Violences physiques hors cadre familial",
    "theft": "Vols sans violence contre des personnes",
    "damage": "Destructions et dégradations volontaires",
}
YEARS = 3

EMERGENCY, MATERNITY = "D106", "D107"
DOCTOR = "D265"
RESTAURANT = "A504"
STATIONS = ("E107", "E108", "E109")

NEAR_EMERGENCY_KM = 5.0
NEAR_STATION_KM = 3.0
MIN_RANKED = 2_000

# France has ~35 000 communes: a file that covers fewer than this is truncated.
MIN_ROWS = 30_000
RETRIES = 4

SCORES = ("safety", "health", "shops", "leisure", "station")


# ------------------------------------------------------------------ helpers

# Kept in capitals, or in small letters, in a hospital's name.
_ACRONYMS = frozenset({
    "AP", "APHP", "APHM", "CH", "CHI", "CHR", "CHRU", "CHU", "CHIC", "GCS", "GH", "GHI", "GHT",
    "GHU", "HCL", "HIA", "HP", "SA", "SAS",
})
_SMALL = frozenset({"a", "au", "aux", "de", "des", "du", "en", "et", "sur"})
# Small after one of those (« Paul de la Croix »), part of a name else (« La Ciotat »).
_ARTICLES = frozenset({"la", "le", "les"})
# The accents the capitals dropped, on the words most of the names hold.
_ACCENTS = {
    "Cite": "Cité", "General": "Général", "Hopital": "Hôpital", "Hopitaux": "Hôpitaux",
    "Hotel": "Hôtel", "Maternite": "Maternité", "Mere": "Mère", "Pole": "Pôle", "Prive": "Privé",
    "Regional": "Régional", "Sante": "Santé", "Universite": "Université",
}


def hospital_name(raw: Any) -> Optional[str]:
    """INSEE writes names in capitals and drops the apostrophes: « CENTRE
    HOSPITALIER GENERAL D AUBAGNE » → « Centre Hospitalier Général d'Aubagne »."""
    words = str(raw or "").split()
    out: list[str] = []
    elided = ""
    for i, word in enumerate(words):
        if word in ("D", "L") and i + 1 < len(words):
            elided = word.lower() + "'"
            continue
        if word in _ACRONYMS or not word.isupper():
            shown = word
        elif i and not elided and (word.lower() in _SMALL or (
                word.lower() in _ARTICLES and words[i - 1].lower() in _SMALL)):
            shown = word.lower()
        else:
            shown = _ACCENTS.get(word.title(), word.title())
        out.append(elided + shown)
        elided = ""
    return " ".join(out) or None


# ---------------------------------------------------------------- download

def _opened(url: str, opener: Callable[..., Any]) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "arpent-dvf-builder"})
    # Constant https URLs, or a mirror the operator configured.
    return opener(req, timeout=600)  # nosec B310


def download(url: str, dest: Path, *, retries: int = RETRIES, pause_s: float = 10.0,
             opener: Callable[..., Any] = urllib.request.urlopen,
             sleep: Callable[[float], None] = time.sleep) -> bool:
    """`url` streamed to `dest`; False after `retries` failures."""
    for attempt in range(1, retries + 1):
        try:
            with _opened(url, opener) as r, open(dest, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            return True
        except Exception as e:  # noqa: BLE001 — network: report, retry, give up
            print(f"[living] {url[:80]}: {type(e).__name__}: {e} (try {attempt}/{retries})",
                  flush=True)
            if attempt < retries:
                sleep(pause_s * attempt)
    return False


def safety_url(dataset: Any) -> Optional[str]:
    """The communal Parquet file among the dataset's resources: it also lists
    the departments', the regions', the atlas and the same file as CSV."""
    for r in (dataset or {}).get("resources") or []:
        url = str(r.get("url") or "")
        name = url.rsplit("/", 1)[-1].lower()
        if name.endswith(".parquet") and "comm" in name:
            return url
    return None


def find_safety(fetch_file: Callable[[str, Path], bool], tmp: Path) -> Optional[str]:
    if SAFETY_URL:
        return SAFETY_URL
    listing = tmp / "dataset.json"
    if not fetch_file(SAFETY_DATASET, listing):
        return None
    try:
        return safety_url(json.loads(listing.read_text(encoding="utf-8")))
    except ValueError:
        return None


# ------------------------------------------------------------------- build

def _load_safety(con: Any, parquet: Path) -> tuple[int, int]:
    """`_safety`: population and one rate and one flag per indicator, for every
    commune; returns the first and the last year averaged."""
    columns = [r[0] for r in con.execute(
        "DESCRIBE SELECT * FROM read_parquet(?)", [str(parquet)]).fetchall()]
    # « CODGEO_2026 »: the column carries the year of the map it is drawn on.
    code = next((c for c in columns if re.fullmatch(r"CODGEO_\d{4}", c)), None)
    if code is None:
        raise ValueError("no CODGEO_<year> column")
    last = con.execute("SELECT max(annee) FROM read_parquet(?)", [str(parquet)]).fetchone()[0]
    first = last - YEARS + 1
    rates = ", ".join(
        f"avg(coalesce(taux_pour_mille, complement_info_taux)) "
        f"FILTER (WHERE indicateur = '{label}') AS {name}, "
        f"coalesce(bool_and(taux_pour_mille IS NOT NULL) FILTER (WHERE indicateur = '{label}'), "
        f"false) AS {name}_published"
        for name, label in INDICATORS.items())
    # B608: a column name checked above and this module's constants.
    con.execute(f"""
        CREATE TEMP TABLE _safety AS
        SELECT {code} AS code_commune, arg_max(insee_pop, annee) AS population, {rates}
        FROM read_parquet(?) WHERE annee BETWEEN ? AND ? GROUP BY 1
    """, [str(parquet), first, last])  # nosec B608
    return first, last


def _load_equipments(con: Any, parquet: Path) -> None:
    """`_bpe` (what is read of the file), `_towns` (centre and counts per
    commune) and `_hospitals`."""
    con.create_function("hospital_name", hospital_name, ["VARCHAR"], "VARCHAR",
                        null_handling="special")
    con.execute("""
        CREATE TEMP TABLE _bpe AS
        SELECT DEPCOM AS code_commune, DOM AS domain, TYPEQU AS kind, NOMRS AS name,
               LATITUDE::DOUBLE AS lat, LONGITUDE::DOUBLE AS lng
        FROM read_parquet(?)
    """, [str(parquet)])
    con.execute("""
        CREATE TEMP TABLE _towns AS
        SELECT code_commune, median(lat) AS lat, median(lng) AS lng,
               count(*) FILTER (WHERE kind = ?) AS doctors,
               count(*) FILTER (WHERE domain = 'B' OR kind = ?) AS shops,
               count(*) FILTER (WHERE domain = 'F') AS leisure
        FROM _bpe GROUP BY 1
    """, [DOCTOR, RESTAURANT])
    # INSEE's worst-placed points (« Mauvaise », at the town hall) are kept:
    # they are off by a kilometre, on a distance told in kilometres.
    con.execute("""
        CREATE TEMP TABLE _hospitals AS
        SELECT CASE kind WHEN ? THEN 'emergency' ELSE 'maternity' END AS kind,
               hospital_name(name) AS name, code_commune, lat, lng
        FROM _bpe WHERE kind IN (?, ?) AND lat IS NOT NULL AND lng IS NOT NULL
        ORDER BY 1, 3, 2
    """, [EMERGENCY, EMERGENCY, MATERNITY])


def _nearest(con: Any, table: str, points: str) -> None:
    """`table`(code_commune, km): from each commune's centre to its nearest point."""
    # B608: both are literals of `_measure`.
    con.execute(f"""
        CREATE TEMP TABLE {table} AS
        SELECT t.code_commune, min(sqrt(pow((p.lat - t.lat) * 111.32, 2)
                   + pow((p.lng - t.lng) * 111.32 * cos(radians(t.lat)), 2))) AS km
        FROM _towns t, ({points}) p WHERE t.lat IS NOT NULL GROUP BY 1
    """)  # nosec B608


def _place(expr: str, *, best: str) -> str:
    """Where a commune stands on `expr` among those of its size, 0 to 100, the
    ties sharing the middle of the places they take."""
    order = "DESC" if best == "low" else "ASC"
    return (f"100 * (rank() OVER (PARTITION BY size_class ORDER BY {expr} {order}) - 1"
            f" + (count(*) OVER (PARTITION BY size_class, {expr}) - 1) / 2.0)"
            f" / nullif(count(*) OVER (PARTITION BY size_class) - 1, 0)")


SIZE_CLASS = f"""
    CASE WHEN s.code_commune BETWEEN '75101' AND '75120'
           OR s.code_commune BETWEEN '69381' AND '69389'
           OR s.code_commune BETWEEN '13201' AND '13216' THEN 'arrondissement'
         WHEN population < {MIN_RANKED} THEN NULL
         WHEN population < 5000 THEN '2000'
         WHEN population < 10000 THEN '5000'
         WHEN population < 20000 THEN '10000'
         WHEN population < 50000 THEN '20000'
         WHEN population < 100000 THEN '50000'
         ELSE '100000' END"""


def _measure(con: Any) -> None:
    """`_living`: every commune's figures, scored and ranked when it is large enough."""
    _nearest(con, "_emergency", "SELECT lat, lng FROM _hospitals WHERE kind = 'emergency'")
    stations = ", ".join(f"'{s}'" for s in STATIONS)
    _nearest(con, "_station",
             f"SELECT lat, lng FROM _bpe WHERE kind IN ({stations}) AND lat IS NOT NULL")  # nosec B608
    rates = ", ".join(f"round({name}, 2) AS {name}, {name}_published" for name in INDICATORS)
    # B608, here and below: this module's constants only.
    con.execute(f"""
        CREATE TEMP TABLE _figures AS
        SELECT s.code_commune, population, {SIZE_CLASS} AS size_class, t.lat, t.lng, {rates},
               round(doctors * 10000.0 / nullif(population, 0), 1) AS doctors_10k,
               round(shops * 1000.0 / nullif(population, 0), 1) AS shops_1k,
               round(leisure * 1000.0 / nullif(population, 0), 1) AS leisure_1k,
               round(e.km, 1) AS emergency_km, round(g.km, 1) AS station_km
        FROM _safety s JOIN _towns t USING (code_commune)
        LEFT JOIN _emergency e USING (code_commune) LEFT JOIN _station g USING (code_commune)
    """)  # nosec B608
    safety = " + ".join(f"({_place(name, best='low')})" for name in INDICATORS)
    emergency = f"greatest(emergency_km, {NEAR_EMERGENCY_KM})"
    station = f"greatest(station_km, {NEAR_STATION_KM})"
    ranked = f"""
        SELECT code_commune, ({safety}) / {len(INDICATORS)} AS safety,
               (({_place(emergency, best='low')}) + ({_place('doctors_10k', best='high')})) / 2
                   AS health,
               {_place('shops_1k', best='high')} AS shops,
               {_place('leisure_1k', best='high')} AS leisure,
               {_place(station, best='low')} AS station
        FROM _figures
        WHERE size_class IS NOT NULL AND emergency_km IS NOT NULL AND station_km IS NOT NULL
          AND {' AND '.join(f'{name} IS NOT NULL' for name in INDICATORS)}"""  # nosec B608
    kept = ", ".join(f"round({s})::INTEGER AS score_{s}" for s in SCORES)
    con.execute(f"""
        CREATE TEMP TABLE _living AS
        WITH places AS ({ranked}),
        scored AS (SELECT code_commune, {kept}, ({' + '.join(SCORES)}) / {len(SCORES)} AS mean
                   FROM places)
        SELECT f.*, s.* EXCLUDE (code_commune, mean), round(mean)::INTEGER AS score,
               CASE WHEN mean IS NOT NULL THEN rank() OVER (
                   PARTITION BY size_class, mean IS NULL ORDER BY round(mean, 6) DESC) END AS rank,
               CASE WHEN mean IS NOT NULL THEN count(mean) OVER (PARTITION BY size_class) END
                   AS rank_of
        FROM _figures f LEFT JOIN scored s USING (code_commune) ORDER BY code_commune
    """)  # nosec B608


_RATES = ", ".join(f"{name} DOUBLE, {name}_published BOOLEAN" for name in INDICATORS)
DDL = f"""
CREATE OR REPLACE TABLE ref_living (
    code_commune VARCHAR, population INTEGER, size_class VARCHAR, lat DOUBLE, lng DOUBLE,
    {_RATES},
    doctors_10k DOUBLE, shops_1k DOUBLE, leisure_1k DOUBLE, emergency_km DOUBLE,
    station_km DOUBLE, {", ".join(f"score_{s} INTEGER" for s in SCORES)},
    score INTEGER, rank INTEGER, rank_of INTEGER
);
CREATE OR REPLACE TABLE ref_hospitals (
    kind VARCHAR, name VARCHAR, code_commune VARCHAR, lat DOUBLE, lng DOUBLE
);
CREATE OR REPLACE TABLE ref_living_meta (
    source VARCHAR, url VARCHAR, from_year INTEGER, to_year INTEGER, rows INTEGER,
    built_at TIMESTAMP
);
"""


def write(con: Any, years: tuple[int, int], urls: tuple[str, str], *,
          min_rows: int = MIN_ROWS) -> int:
    """The three tables, in one transaction. Too few communes: untouched."""
    communes = con.execute("SELECT count(*) FROM _living").fetchone()[0]
    hospitals = con.execute("SELECT count(*) FROM _hospitals").fetchone()[0]
    if communes < min_rows or not hospitals:
        return 0
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(DDL)
        con.execute("INSERT INTO ref_living BY NAME SELECT * FROM _living")
        con.execute("INSERT INTO ref_hospitals BY NAME SELECT * FROM _hospitals")
        con.executemany("INSERT INTO ref_living_meta VALUES (?, ?, ?, ?, ?, current_timestamp)",
                        [("ssmsi", urls[0], *years, communes),
                         ("bpe", urls[1], None, None, hospitals)])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return communes


def build(db_path: Path, *, safety_file: Optional[Path] = None, bpe_file: Optional[Path] = None,
          fetch_file: Optional[Callable[[str, Path], bool]] = None,
          min_rows: int = MIN_ROWS) -> int:
    """0 when the tables were written, 1 when the previous ones were kept."""
    fetch_file = fetch_file or download
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="arpent-living-") as name:
        tmp = Path(name)
        origins = [str(safety_file), str(bpe_file)]
        if safety_file is None:
            safety_file = tmp / "safety.parquet"
            url = find_safety(fetch_file, tmp)
            if url is None or not fetch_file(url, safety_file):
                print("[living] safety: no usable file — previous tables kept", flush=True)
                return 1
            origins[0] = url
        if bpe_file is None:
            bpe_file = tmp / "bpe.parquet"
            if not fetch_file(BPE_URL, bpe_file):
                print("[living] bpe: no usable file — previous tables kept", flush=True)
                return 1
            origins[1] = BPE_URL
        con = duckdb.connect(str(db_path))
        try:
            years = _load_safety(con, safety_file)
            _load_equipments(con, bpe_file)
            _measure(con)
            n = write(con, years, (origins[0], origins[1]), min_rows=min_rows)
        except (duckdb.Error, ValueError) as e:
            print(f"[living] unreadable ({e}) — previous tables kept", flush=True)
            return 1
        finally:
            con.close()
    if not n:
        print("[living] too few communes or no hospital — previous tables kept", flush=True)
        return 1
    print(f"[living] {n:,} communes, safety {years[0]}-{years[1]} ({time.time() - t0:.0f}s)",
          flush=True)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--safety-file", type=Path, default=None,
                    help="Parquet communal du SSMSI déjà téléchargé")
    ap.add_argument("--bpe-file", type=Path, default=None,
                    help="Parquet de la BPE déjà téléchargé (au lieu de PLACES_BPE_URL)")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db, safety_file=args.safety_file, bpe_file=args.bpe_file)


if __name__ == "__main__":
    raise SystemExit(main())
