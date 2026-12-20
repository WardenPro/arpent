#!/usr/bin/env python3
"""Shops, health and public-transport stops: the places the « Environs » read.

The detail page scores what is near an ad (transport, schools, shops, health).
Asking OpenStreetMap's public Overpass servers at each visit took 15 to 60 s,
when they answered at all: these places are now read from the DVF file, as
the stations and schools already are (build_pois.py). Two sources:

* **Shops and health** — INSEE « Base permanente des équipements » (BPE),
  file of geolocated equipments (Licence Ouverte v2.0), ~170 MB of Parquet,
  one edition a year. Kept: general practitioners (D265), pharmacies (D307),
  supermarkets and hypermarkets (B105 and B104, restricted to the food
  retailers' activity codes 4711D and 4711F: the « multi-commerce » stores
  INSEE files with them sell no food) and bakeries (B207). Only the points
  INSEE rates « Bonne » or « Acceptable » (QUALITE_XY A or B): a « Mauvaise »
  one can sit at the town hall, a kilometre away. The name is the shop sign
  (CNOMRS) when there is one, else the company name (NOMRS).
* **Bus, tram and metro stops** — OpenStreetMap (ODbL), through Overpass, one
  query per region (eighteen, overseas included), ~25 s each: no national
  file says which stop is a bus, a tram or a metro one. A region that fails
  is tried on the next mirror, then again later; the stops are written only
  when every region came, or a region would read « no bus anywhere ».

One table, rewritten source by source (a source that comes back empty or
unreadable leaves its previous rows in place):

    ref_places(source, kind, name, lat, lng)
        kind: doctor, pharmacy, supermarket, bakery     (source « bpe »)
              bus_stop, tram_stop, metro_station        (source « osm »)
    ref_places_meta(source, url, rows, built_at)

Run alone (the worker's `arpent-init` runs it every 90 days):

    python docker/dvf/build_places.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_places.py .cache/dvf/dvf.duckdb --bpe-file BPE25.parquet

DuckDB refuses to write a file other processes have open: stop the site and
the MCP server first.

Env vars:
    PLACES_BPE_URL        the BPE Parquet file (the next edition's, say)
    PLACES_OVERPASS_URLS  comma-separated Overpass endpoints, tried in order

Standalone on purpose (no `arpent` import): the DVF builder image holds this
directory and nothing else.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

import duckdb

BPE_URL = os.getenv(
    "PLACES_BPE_URL",
    "https://www.insee.fr/fr/statistiques/fichier/8217525/BPE25.parquet",
)
OVERPASS_URLS = [u.strip() for u in os.getenv(
    "PLACES_OVERPASS_URLS",
    "https://overpass-api.de/api/interpreter,"
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter,"
    "https://overpass.kumi.systems/api/interpreter",
).split(",") if u.strip()]

# BPE type → our kind, and the activity codes (APET) kept for it, if not all.
BPE_KINDS: dict[str, tuple[str, Optional[tuple[str, ...]]]] = {
    "D265": ("doctor", None),
    "D307": ("pharmacy", None),
    "B104": ("supermarket", ("4711F",)),
    "B105": ("supermarket", ("4711D",)),
    "B207": ("bakery", None),
}
BPE_QUALITY = ("A", "B")

# The regions by their ISO 3166-2 code: Martinique's and Guyane's INSEE codes
# in OSM are « 972R » and « 973R », the ISO ones are as plain as the others.
REGIONS = (
    "FR-IDF", "FR-CVL", "FR-BFC", "FR-NOR", "FR-HDF", "FR-GES", "FR-PDL",
    "FR-BRE", "FR-NAQ", "FR-OCC", "FR-ARA", "FR-PAC", "FR-20R",
    "FR-971", "FR-972", "FR-GF", "FR-RE", "FR-976",
)
STOP_KINDS = ("bus_stop", "tram_stop", "metro_station")

PLACES_DDL = """
CREATE TABLE IF NOT EXISTS ref_places (
    source VARCHAR, kind VARCHAR, name VARCHAR, lat DOUBLE, lng DOUBLE
)
"""
META_DDL = """
CREATE TABLE IF NOT EXISTS ref_places_meta (
    source VARCHAR, url VARCHAR, rows INTEGER, built_at TIMESTAMP
)
"""

# Mainland France and the overseas departments, generously: a point outside is
# a swapped or zeroed coordinate.
LAT_RANGE = (-22.0, 52.0)
LNG_RANGE = (-62.0, 56.0)

RETRIES = 4
# Overpass asks its users for a pause between queries.
COURTESY_S = 2.0


# ------------------------------------------------------------------ helpers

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


def _text(raw: Any) -> Optional[str]:
    s = " ".join(str(raw).split()) if raw is not None else ""
    return s or None


# Legal forms a company name starts or ends with: « SELARL PHARMACIE DES
# ANDAINES » is the Pharmacie des Andaines.
LEGAL_FORMS = frozenset({
    "SA", "SARL", "SARLU", "SAS", "SASU", "EURL", "SNC", "SCM", "SCP", "SEL",
    "SELARL", "SELAS", "SELASU", "SELAFA", "SELURL", "SELCA",
})


def display_name(raw: Any) -> Optional[str]:
    """INSEE writes names in capitals: « SELARL PHARMACIE D HAUTVIE » →
    « Pharmacie D Hautvie », without its legal form. A name already in mixed
    case is left as it is."""
    s = _text(raw)
    if s is None:
        return None
    words = s.split()
    while len(words) > 1 and words[0].upper().strip(".") in LEGAL_FORMS:
        words.pop(0)
    while len(words) > 1 and words[-1].upper().strip(".") in LEGAL_FORMS:
        words.pop()
    s = " ".join(words)
    return s.title() if s.isupper() else s


# --------------------------------------------------------------------- BPE

def bpe_rows(con: Any, parquet: Path) -> list[tuple]:
    """`ref_places` rows of the kept equipments in the BPE Parquet file."""
    clauses = []
    params: list[Any] = []
    for code, (_, apet) in BPE_KINDS.items():
        if apet is None:
            clauses.append("TYPEQU = ?")
            params.append(code)
        else:
            clauses.append(f"(TYPEQU = ? AND APET IN ({', '.join('?' * len(apet))}))")
            params.extend([code, *apet])
    sql = f"""
        SELECT TYPEQU, CNOMRS, NOMRS, LATITUDE, LONGITUDE
        FROM read_parquet(?)
        WHERE ({' OR '.join(clauses)})
          AND QUALITE_XY IN ({', '.join('?' * len(BPE_QUALITY))})
    """
    out = []
    for code, sign, company, lat, lng in con.execute(
            sql, [str(parquet), *params, *BPE_QUALITY]).fetchall():
        lat, lng = _coord(lat), _coord(lng)
        if not _valid(lat, lng):
            continue
        name = display_name(sign) or display_name(company)
        out.append(("bpe", BPE_KINDS[code][0], name, lat, lng))
    return out


# --------------------------------------------------------------------- OSM

def stops_query(region: str) -> str:
    """Every bus, tram and metro stop of one region."""
    return (
        "[out:json][timeout:300];"
        f'area["ISO3166-2"="{region}"]["admin_level"="4"]["boundary"="administrative"]->.r;'
        '(node["highway"="bus_stop"](area.r);'
        'nwr["railway"="tram_stop"](area.r);'
        'nwr["station"="subway"](area.r););'
        "out center tags;"
    )


def stop_kind(tags: dict[str, Any]) -> str:
    """The best mode a stop serves: a tram stop that buses share is a tram stop."""
    if tags.get("station") == "subway":
        return "metro_station"
    if tags.get("railway") == "tram_stop":
        return "tram_stop"
    return "bus_stop"


def stop_rows(elements: Iterable[Any]) -> Iterator[tuple]:
    for el in elements:
        if not isinstance(el, dict):
            continue
        if "lat" in el and "lon" in el:
            lat, lng = _coord(el["lat"]), _coord(el["lon"])
        else:
            center = el.get("center") or {}
            lat, lng = _coord(center.get("lat")), _coord(center.get("lon"))
        if not _valid(lat, lng):
            continue
        tags = el.get("tags") or {}
        yield ("osm", stop_kind(tags), _text(tags.get("name")), lat, lng)


def overpass(query: str, *, urls: Optional[list[str]] = None, retries: int = RETRIES,
             pause_s: float = 30.0, opener: Callable[..., Any] = urllib.request.urlopen,
             sleep: Callable[[float], None] = time.sleep) -> Optional[list[Any]]:
    """The elements Overpass answers, or None when every mirror failed `retries`
    times. An answer whose `remark` reports an error (a timeout, out of
    memory) is partial: a failure too."""
    body = urllib.parse.urlencode({"data": query}).encode()
    for attempt in range(1, retries + 1):
        for url in urls or OVERPASS_URLS:
            sleep(COURTESY_S)
            req = urllib.request.Request(url, data=body,
                                         headers={"User-Agent": "arpent-dvf-builder"})
            try:
                # Constant base URLs, or mirrors the operator configured.
                with opener(req, timeout=400) as r:  # nosec B310
                    data = json.loads(r.read().decode("utf-8"))
                remark = str(data.get("remark") or "")
                if "error" in remark.lower():
                    raise RuntimeError(remark[:200])
                elements = data.get("elements")
                if not isinstance(elements, list):
                    raise ValueError("no elements")
                return elements
            except Exception as e:  # noqa: BLE001 — network: next mirror
                print(f"[places] {url[:60]}: {type(e).__name__}: {str(e)[:120]} "
                      f"(try {attempt}/{retries})", flush=True)
        if attempt < retries:
            sleep(pause_s * attempt)
    return None


def osm_rows(fetch: Callable[[str], Optional[list[Any]]] = overpass) -> Optional[list[tuple]]:
    """Every region's stops, or None when one region could not be had."""
    rows: list[tuple] = []
    for region in REGIONS:
        t0 = time.time()
        elements = fetch(stops_query(region))
        if elements is None:
            print(f"[places] stops: {region} unavailable — previous stops kept", flush=True)
            return None
        found = list(stop_rows(elements))
        print(f"[places] stops: {region} {len(found):,} ({time.time() - t0:.0f}s)", flush=True)
        rows.extend(found)
    return rows


# ---------------------------------------------------------------- download

def download(url: str, dest: Path, *, retries: int = RETRIES, pause_s: float = 10.0,
             opener: Callable[..., Any] = urllib.request.urlopen) -> bool:
    """`url` written to `dest`, streamed (the BPE is ~170 MB); False after
    `retries` failures."""
    req = urllib.request.Request(url, headers={"User-Agent": "arpent-dvf-builder"})
    for attempt in range(1, retries + 1):
        try:
            # A constant base URL, or a mirror the operator configured.
            with opener(req, timeout=600) as r, open(dest, "wb") as f:  # nosec B310
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            return True
        except Exception as e:  # noqa: BLE001 — network: report, retry, give up
            print(f"[places] {url[:80]}: {type(e).__name__}: {e} (try {attempt}/{retries})",
                  flush=True)
            if attempt < retries:
                time.sleep(pause_s * attempt)
    return False


# ------------------------------------------------------------------- write

def write(con: Any, source: str, rows: list[tuple], url: str = "") -> int:
    """Replace `source`'s rows with `rows`, in one transaction. Empty: untouched.

    Sorted by position, so DuckDB's per-block min/max skip most of the table
    when a page asks for the few hundred metres around one ad.
    """
    if not rows:
        return 0
    # Through a CSV file: `executemany` inserts some 4 000 rows a second, and
    # the stops are 400 000.
    with tempfile.TemporaryDirectory(prefix="arpent-places-") as tmp:
        staged = Path(tmp) / "rows.csv"
        with open(staged, "w", newline="", encoding="utf-8") as f:
            csv.writer(f, lineterminator="\n").writerows(sorted(rows, key=lambda r: (r[3], r[4])))
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(PLACES_DDL)
            con.execute(META_DDL)
            con.execute("DELETE FROM ref_places WHERE source = ?", [source])
            con.execute(
                "INSERT INTO ref_places SELECT * FROM read_csv(?, header = false, "
                "columns = {'source': 'VARCHAR', 'kind': 'VARCHAR', 'name': 'VARCHAR', "
                "'lat': 'DOUBLE', 'lng': 'DOUBLE'}, delim = ',', quote = '\"', escape = '\"', "
                "auto_detect = false)",
                [str(staged)])
            con.execute("DELETE FROM ref_places_meta WHERE source = ?", [source])
            con.execute("INSERT INTO ref_places_meta VALUES (?, ?, ?, current_timestamp)",
                        [source, url, len(rows)])
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    return len(rows)


def _bpe(con: Any, bpe_file: Optional[Path],
         fetch_file: Callable[[str, Path], bool]) -> tuple[list[tuple], str]:
    if bpe_file is not None:
        return bpe_rows(con, bpe_file), str(bpe_file)
    with tempfile.TemporaryDirectory(prefix="arpent-bpe-") as tmp:
        dest = Path(tmp) / "bpe.parquet"
        if not fetch_file(BPE_URL, dest):
            return [], BPE_URL
        try:
            return bpe_rows(con, dest), BPE_URL
        except duckdb.Error as e:
            print(f"[places] bpe: unreadable ({e})", flush=True)
            return [], BPE_URL


def build(db_path: Path, *, bpe_file: Optional[Path] = None,
          fetch_file: Optional[Callable[[str, Path], bool]] = None,
          fetch_stops: Optional[Callable[[str], Optional[list[Any]]]] = None) -> int:
    """Both sources; 0 when both were written, 1 when one kept its old rows."""
    fetch_file = fetch_file or download
    fetch_stops = fetch_stops or overpass
    con = duckdb.connect(str(db_path))
    failed: list[str] = []
    try:
        t0 = time.time()
        rows, origin = _bpe(con, bpe_file, fetch_file)
        if write(con, "bpe", rows, origin):
            print(f"[places] bpe: {len(rows):,} rows ({time.time() - t0:.0f}s)", flush=True)
        else:
            failed.append("bpe")
            print(f"[places] bpe: nothing usable from {origin[:80]} — previous rows kept",
                  flush=True)
        t0 = time.time()
        stops = osm_rows(fetch_stops)
        if stops and write(con, "osm", stops, "overpass"):
            print(f"[places] stops: {len(stops):,} rows ({time.time() - t0:.0f}s)", flush=True)
        else:
            failed.append("osm")
        con.execute(PLACES_DDL)
        counts = dict(con.execute("SELECT kind, count(*) FROM ref_places GROUP BY kind").fetchall())
        print("[places] by kind: " + ", ".join(
            f"{k} {counts.get(k, 0):,}" for k in (*dict.fromkeys(
                kind for kind, _ in BPE_KINDS.values()), *STOP_KINDS)), flush=True)
        return 1 if failed else 0
    finally:
        con.close()


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--bpe-file", type=Path, default=None,
                    help="Parquet de la BPE déjà téléchargé (au lieu de PLACES_BPE_URL)")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db, bpe_file=args.bpe_file)


if __name__ == "__main__":
    raise SystemExit(main())
