#!/usr/bin/env python3
"""Property tax per commune: what a cash-flow reads instead of « one month of rent ».

The REI of the DGFiP (« fichier de recensement des éléments d'imposition à la
fiscalité directe locale », Licence Ouverte v2.0) gives, for every commune of
France, the rates voted for the year and the bases they were applied to. One
zip a year on data.economie.gouv.fr (~18 MB, a ~110 MB CSV inside): `;`-
separated, Latin-1, a point as decimal mark, ~540 coded columns described in
the TRACE_REI_<year>.xlsx shipped next to it. The columns read here:

    DEP, COM, LIBCOM, Q03     department, commune (INSEE = DEP + COM), EPCI
    E12, E22, E32             foncier bâti rate: commune, syndicates, EPCI
    E52, E52A                 taxe spéciale d'équipement (EPF; SGP, SGPSO…)
    E52gGEMAPI, E52TASA       GEMAPI; Île-de-France's TASA
    F22, F71                  TEOM « taux plein » rate; who levies it (0: none)
    H11THS, J13               taxe d'habitation on second homes: net base, homes
    H11LV, K93                vacant homes taxed (THLV) on the commune's vote
    H31LV, K103               … on the EPCI's vote
    E11, E14                  foncier bâti: communal net base, articles

What a dwelling's taxe foncière is cannot be read in it: the cadastral rental
value (VLC) of each dwelling sits in MAJIC, which is not open. But the
taxe d'habitation still taxes second homes and, where voted, vacant homes, on
their gross VLC, dwelling by dwelling: their base over their count is the
mean VLC of a **dwelling** of the commune. The foncier bâti's own base per
article cannot stand in for it: an article is an owner's account, and one
account of a social landlord or a company holds hundreds of premises,
offices and plants included (Mulhouse: 4 300 € of base per article, against
825 € for a second home). Both are kept; `arpent/property_tax.py` reads them.

The median surface of the dwellings sold in the commune (DVF, same file) is
stored with them, when the sales are there, to bring the VLC to the m².

    ref_property_tax(code_commune, commune, departement, epci, year,
                     rate_commune, rate_syndicates, rate_epci, rate_tse,
                     rate_tse_other, rate_gemapi, rate_tasa, rate_teom,
                     teom_levier, vlc_second_homes, n_second_homes,
                     vlc_vacant, n_vacant, fb_base, fb_articles,
                     surface_median, surface_n)
    ref_property_tax_dept(departement, vlc_dwellings, n_dwellings,
                          surface_median, surface_n, year)
    ref_property_tax_meta(url, year, rows, built_at)

A download that is missing, unreadable or implausibly short leaves the
previous tables in place. `PROPERTY_TAX_URL` pins a zip (or a CSV).

    python docker/dvf/build_property_tax.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_property_tax.py .cache/dvf/dvf.duckdb --file REI_2025.zip

Standalone on purpose (no `arpent` import), like the other builders here.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

import duckdb

DATASET_ID = ("impots-locaux-fichier-de-recensement-des-elements-dimposition"
              "-a-la-fiscalite-dir")
ATTACHMENTS = (f"https://data.economie.gouv.fr/api/v2/catalog/datasets/{DATASET_ID}"
               "/attachments")
PINNED = os.getenv("PROPERTY_TAX_URL", "").strip()

# « REI-2025-fichier-notice-trace.zip »; the 1982-2010 files are « -fichier-trace ».
_TITLE = re.compile(r"\bREI[-_ ]?(20\d\d)\b", re.IGNORECASE)
_YEAR = re.compile(r"(20\d\d)")

# France has ~35 000 communes; fewer rows is a truncated file or another one.
MIN_ROWS = 30_000
# A mean VLC per dwelling outside this band is a misread column, not a town.
VLC_RANGE = (100.0, 50_000.0)
# Surfaces of DVF sales kept for the median: a 3 m² « dwelling » or a
# 2 000 m² one are entry errors or whole buildings.
SURFACE_RANGE = (9.0, 400.0)

RETRIES = 4
BATCH = 500

# Paris, Lyon, Marseille: one commune in the REI, arrondissements in DVF.
_DVF_CITY = """CASE WHEN code_commune LIKE '751%' THEN '75056'
                    WHEN code_commune LIKE '6938%' THEN '69123'
                    WHEN code_commune LIKE '132%' THEN '13055'
                    ELSE code_commune END"""

COLUMNS = ("code_commune", "commune", "departement", "epci", "year",
           "rate_commune", "rate_syndicates", "rate_epci", "rate_tse", "rate_tse_other",
           "rate_gemapi", "rate_tasa", "rate_teom", "teom_levier",
           "vlc_second_homes", "n_second_homes", "vlc_vacant", "n_vacant",
           "fb_base", "fb_articles")

DDL = """
CREATE TABLE IF NOT EXISTS ref_property_tax (
    code_commune VARCHAR, commune VARCHAR, departement VARCHAR, epci VARCHAR,
    year INTEGER, rate_commune DOUBLE, rate_syndicates DOUBLE, rate_epci DOUBLE,
    rate_tse DOUBLE, rate_tse_other DOUBLE, rate_gemapi DOUBLE, rate_tasa DOUBLE,
    rate_teom DOUBLE, teom_levier VARCHAR, vlc_second_homes DOUBLE,
    n_second_homes INTEGER, vlc_vacant DOUBLE, n_vacant INTEGER, fb_base DOUBLE,
    fb_articles INTEGER, surface_median DOUBLE, surface_n INTEGER
)
"""
DEPT_DDL = """
CREATE TABLE IF NOT EXISTS ref_property_tax_dept (
    departement VARCHAR, vlc_dwellings DOUBLE, n_dwellings INTEGER,
    surface_median DOUBLE, surface_n INTEGER, year INTEGER
)
"""
META_DDL = """
CREATE TABLE IF NOT EXISTS ref_property_tax_meta (
    url VARCHAR, year INTEGER, rows INTEGER, built_at TIMESTAMP
)
"""


# ------------------------------------------------------------------ parse

def _number(raw: Any) -> Optional[float]:
    """« 43.01000 » (or « 43,01 »); None for an empty or masked cell."""
    s = str(raw).strip() if raw is not None else ""
    if not s:
        return None
    try:
        v = float(s.replace(",", "."))
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _rate(raw: Any) -> float:
    """A rate in %; a missing one is no tax of that kind here."""
    v = _number(raw)
    return v if v is not None and v >= 0 else 0.0


def _count(raw: Any) -> Optional[int]:
    v = _number(raw)
    return int(round(v)) if v is not None and v > 0 else None


def _homes(base: Any, count: Any) -> tuple[Optional[float], Optional[int]]:
    """(total VLC, dwellings) when both are there and their mean is plausible."""
    b, n = _number(base), _count(count)
    if b is None or n is None or not VLC_RANGE[0] <= b / n <= VLC_RANGE[1]:
        return None, None
    return b, n


def commune_rows(lines: Iterable[str], year: Optional[int]) -> Iterator[tuple]:
    """`ref_property_tax` rows (without the surfaces) from the REI's CSV."""
    reader = csv.reader(lines, delimiter=";")
    header = [h.strip().upper() for h in next(reader, [])]
    col = {name: i for i, name in enumerate(header)}
    missing = {"DEP", "COM", "E12", "E32"} - col.keys()
    if missing:
        raise ValueError(f"colonnes REI absentes : {sorted(missing)}")

    def get(row: list[str], name: str) -> Optional[str]:
        i = col.get(name.upper())
        return row[i] if i is not None and i < len(row) else None

    for row in reader:
        dep, com = (get(row, "DEP") or "").strip(), (get(row, "COM") or "").strip()
        code = dep + com
        rate = _number(get(row, "E12"))
        if len(code) != 5 or rate is None:
            continue
        vacant = _homes(get(row, "H11LV"), get(row, "K93"))
        if vacant[0] is None:
            vacant = _homes(get(row, "H31LV"), get(row, "K103"))
        second = _homes(get(row, "H11THS"), get(row, "J13"))
        levier = (get(row, "F71") or "").strip() or None
        yield (code, (get(row, "LIBCOM") or "").strip() or None, dep,
               (get(row, "Q03") or "").strip() or None, year,
               rate, _rate(get(row, "E22")), _rate(get(row, "E32")),
               _rate(get(row, "E52")), _rate(get(row, "E52A")),
               _rate(get(row, "E52gGEMAPI")), _rate(get(row, "E52TASA")),
               0.0 if levier == "0" else _rate(get(row, "F22")), levier,
               second[0], second[1], vacant[0], vacant[1],
               _number(get(row, "E11")), _count(get(row, "E14")))


def _csv_text(body: bytes) -> io.TextIOBase:
    """The REI's CSV as text: the zip's `REI_<year>.csv`, or a bare CSV."""
    if body[:2] == b"PK":
        archive = zipfile.ZipFile(io.BytesIO(body))
        names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise ValueError("aucun CSV dans l'archive REI")
        raw = archive.open(max(names, key=lambda n: archive.getinfo(n).file_size))
        return io.TextIOWrapper(raw, encoding="latin-1", newline="")
    return io.StringIO(body.decode("latin-1"), newline="")


def parse(body: bytes, year: Optional[int]) -> list[tuple]:
    return list(commune_rows(_csv_text(body), year))


# --------------------------------------------------------------- download

def fetch(url: str, *, retries: int = RETRIES, pause_s: float = 5.0,
          opener: Callable[..., Any] = urllib.request.urlopen) -> Optional[bytes]:
    """The body at `url`, or None after `retries` failures (429 and 5xx retried)."""
    req = urllib.request.Request(url, headers={"User-Agent": "arpent-dvf-builder"})
    for attempt in range(1, retries + 1):
        try:
            # data.economie.gouv.fr URLs, or the one the operator pinned.
            with opener(req, timeout=300) as r:  # nosec B310
                return bytes(r.read())
        except urllib.error.HTTPError as e:
            print(f"[taxe foncière] {url[:80]}…: HTTP {e.code} (try {attempt}/{retries})",
                  flush=True)
            if not (e.code == 429 or e.code >= 500) or attempt == retries:
                return None
            time.sleep(pause_s * attempt)
        except Exception as e:  # noqa: BLE001 — network: report and give up
            print(f"[taxe foncière] {url[:80]}…: {type(e).__name__}: {e} "
                  f"(try {attempt}/{retries})", flush=True)
            if attempt == retries:
                return None
            time.sleep(pause_s * attempt)
    return None


def latest(listing: Any) -> Optional[tuple[int, str]]:
    """(year, url) of the newest REI zip in the dataset's attachments."""
    best: Optional[tuple[int, str]] = None
    for item in (listing or {}).get("attachments") or []:
        if not isinstance(item, dict):
            continue
        metas = item.get("metas") or {}
        m = _TITLE.search(metas.get("title") or "")
        url = metas.get("url") or item.get("href")
        if not m or not url:
            continue
        year = int(m.group(1))
        if best is None or year > best[0]:
            best = (year, url)
    return best


def find_source(download: Callable[[str], Optional[bytes]] = fetch
                ) -> Optional[tuple[Optional[int], str]]:
    if PINNED:
        m = _YEAR.search(PINNED.rsplit("/", 1)[-1])
        return (int(m.group(1)) if m else None), PINNED
    body = download(ATTACHMENTS)
    try:
        return latest(json.loads(body)) if body else None
    except ValueError:
        return None


# ------------------------------------------------------------------ write

def _has(con: Any, table: str) -> bool:
    return bool(con.execute(
        "SELECT 1 FROM duckdb_tables() WHERE table_name = ?", [table]).fetchall())


def write(con: Any, rows: list[tuple], url: str, year: Optional[int], *,
          min_rows: int = MIN_ROWS) -> int:
    """Replace the reference in one transaction. Too few rows: untouched."""
    if len(rows) < min_rows:
        return 0
    con.execute("BEGIN TRANSACTION")
    try:
        for ddl in (DDL, DEPT_DDL, META_DDL):
            con.execute(ddl)
        con.execute("DELETE FROM ref_property_tax")
        # Rows by the hundred: executemany takes a minute for 35 000 of them.
        one = f"({', '.join('?' * len(COLUMNS))})"
        for i in range(0, len(rows), BATCH):
            chunk = rows[i:i + BATCH]
            # Constants and placeholders only: the values go as parameters.
            con.execute(f"INSERT INTO ref_property_tax ({', '.join(COLUMNS)}) "  # nosec B608
                        f"VALUES {', '.join([one] * len(chunk))}",
                        [v for row in chunk for v in row])
        _surfaces(con)
        con.execute("DELETE FROM ref_property_tax_dept")
        con.execute("""
            INSERT INTO ref_property_tax_dept (departement, vlc_dwellings, n_dwellings, year)
            SELECT departement,
                   (sum(coalesce(vlc_second_homes, 0)) + sum(coalesce(vlc_vacant, 0)))
                   / nullif(sum(coalesce(n_second_homes, 0)) + sum(coalesce(n_vacant, 0)), 0),
                   (sum(coalesce(n_second_homes, 0)) + sum(coalesce(n_vacant, 0)))::INTEGER,
                   max(year)
            FROM ref_property_tax GROUP BY departement""")
        _dept_surfaces(con)
        con.execute("DELETE FROM ref_property_tax_meta")
        con.execute("INSERT INTO ref_property_tax_meta VALUES (?, ?, ?, current_timestamp)",
                    [url, year, len(rows)])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(rows)


# Module constants only, no outside text, in the three queries below.
_SALES = f"""SELECT {_DVF_CITY} AS code, code_departement AS dep, surface_reelle_bati AS s
             FROM dvf WHERE type_local IN ('Appartement', 'Maison')
               AND surface_reelle_bati BETWEEN {SURFACE_RANGE[0]} AND {SURFACE_RANGE[1]}"""  # nosec B608


def _surfaces(con: Any) -> None:
    """The median surface of the dwellings sold in each commune, if the sales
    are in this file; NULL otherwise (the reader then says so)."""
    if not _has(con, "dvf"):
        return
    con.execute(f"""
        UPDATE ref_property_tax SET surface_median = s.m, surface_n = s.n
        FROM (SELECT code, median(s) AS m, count(*)::INTEGER AS n FROM ({_SALES}) GROUP BY code) s
        WHERE ref_property_tax.code_commune = s.code""")  # nosec B608


def _dept_surfaces(con: Any) -> None:
    if not _has(con, "dvf"):
        return
    con.execute(f"""
        UPDATE ref_property_tax_dept SET surface_median = s.m, surface_n = s.n
        FROM (SELECT dep, median(s) AS m, count(*)::INTEGER AS n FROM ({_SALES}) GROUP BY dep) s
        WHERE ref_property_tax_dept.departement = s.dep""")  # nosec B608


def build(db_path: Path, *, file: Optional[Path] = None, year: Optional[int] = None,
          download: Callable[[str], Optional[bytes]] = fetch,
          min_rows: int = MIN_ROWS) -> int:
    """0 when the reference was written, 1 when the previous one was kept."""
    if file is not None:
        origin, body = str(file), file.read_bytes()
        if year is None:
            m = _YEAR.search(file.name)
            year = int(m.group(1)) if m else None
    else:
        source = find_source(download)
        if source is None:
            print("[taxe foncière] no REI file found on data.economie.gouv.fr — "
                  "previous reference kept", flush=True)
            return 1
        found_year, origin = source
        year = year or found_year
        body = download(origin) or b""
    t0 = time.time()
    try:
        rows = parse(body, year) if body else []
    except (ValueError, zipfile.BadZipFile) as e:
        print(f"[taxe foncière] {origin[:80]}: unreadable ({e}) — previous reference kept",
              flush=True)
        return 1
    con = duckdb.connect(str(db_path))
    try:
        n = write(con, rows, origin, year, min_rows=min_rows)
    finally:
        con.close()
    if n == 0:
        print(f"[taxe foncière] {len(rows):,} usable row(s) from {origin[:80]} — "
              "previous reference kept", flush=True)
        return 1
    print(f"[taxe foncière] REI {year}: {n:,} communes ({time.time() - t0:.1f}s)", flush=True)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--file", type=Path, default=None,
                    help="REI déjà téléchargé (zip ou CSV), ex. REI_2025.zip")
    ap.add_argument("--year", type=int, default=None, help="millésime du fichier --file")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db, file=args.file, year=args.year)


if __name__ == "__main__":
    raise SystemExit(main())
