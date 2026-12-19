#!/usr/bin/env python3
"""Rents per commune: the reference a cash-flow reads when the ad gives no rent.

« Carte des loyers » (ANIL with the housing ministry, DGALN; Licence Ouverte
v2.0): a predicted asking rent in €/m², charges included, for an unfurnished
dwelling of reference in every commune of France, modelled from the rental
ads of leboncoin and SeLoger. Four files of ~35 000 rows each, one per
segment (with the reference surface of the model):

    apartment       every flat, 52 m²         (pred-app-mef-dhup.csv)
    apartment_12    flats T1-T2, 37 m²        (pred-app12-mef-dhup.csv)
    apartment_3     flats T3 and more, 72 m²  (pred-app3-mef-dhup.csv)
    house           houses, 92 m²             (pred-mai-mef-dhup.csv)

`;`-separated, decimal comma, Windows-1252, header
`id_zone;INSEE_C;LIBGEO;EPCI;DEP;REG;loypredm2;lwr.IPm2;upr.IPm2;TYPPRED;
nbobs_com;nbobs_mail;R2_adj`. Paris, Lyon and Marseille come by arrondissement.

Each row carries the predicted rent, its 95 % prediction interval, the level
it was predicted at (`TYPPRED`: the commune itself, a « maille » of
neighbouring communes or the EPCI, when the commune had too few ads), the
number of ads behind it and the model's adjusted R². All of it is kept: a rent predicted on
three ads from the communes around is a different statement from one on four
hundred ads of the commune itself, and only the caller can weigh it.

The edition is chosen from data.gouv.fr: the newest dataset titled « Carte
des loyers … en <year> ». `RENTS_DATASET` pins one (its slug or id).

The tables live in the DVF DuckDB file, next to the other open references:

    ref_rents(code_commune, commune, departement, segment, rent_ppsqm,
              low_ppsqm, high_ppsqm, scope, n_obs_commune, n_obs_maille,
              r2_adj, year)
    ref_rents_meta(segment, url, year, rows, built_at)

A segment that comes back empty, unreadable or implausibly short leaves its
previous rows in place: a half-built reference would answer « no data » for
communes it used to know.

Run after build_dvf.py (which calls it unless DVF_SKIP_RENTS=1), or alone:

    python docker/dvf/build_rents.py .cache/dvf/dvf.duckdb
    python docker/dvf/build_rents.py .cache/dvf/dvf.duckdb --file apartment=pred-app.csv

DuckDB refuses to write a file other processes have open: stop the site and
the MCP server first.

Standalone on purpose (no `arpent` import): the DVF builder image holds this
directory and nothing else.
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
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Optional

import duckdb

API = "https://www.data.gouv.fr/api/1/datasets/"
SEARCH_URL = API + "?" + urllib.parse.urlencode(
    {"q": "carte des loyers indicateurs de loyers d'annonce par commune", "page_size": 50})
DATASET = os.getenv("RENTS_DATASET", "").strip()

SEGMENTS = ("apartment", "apartment_12", "apartment_3", "house")

# « Carte des loyers : indicateurs de loyers d'annonce par commune en 2024 ».
_TITLE = re.compile(r"carte des loyers.*\b(20\d\d)\b", re.IGNORECASE)
_DATASET_YEAR = re.compile(r"\b(20\d\d)\b")

# A commune of France is one of ~35 000; a segment that parses to fewer than
# this is a truncated download or another file, not the reference.
MIN_ROWS = 20_000

# A predicted rent outside this band is a parsing error (a decimal comma read
# as a thousands separator), not a market: the national range runs ~5-40 €/m².
PPSQM_RANGE = (2.0, 100.0)

RETRIES = 4

DDL = """
CREATE TABLE IF NOT EXISTS ref_rents (
    code_commune VARCHAR, commune VARCHAR, departement VARCHAR, segment VARCHAR,
    rent_ppsqm DOUBLE, low_ppsqm DOUBLE, high_ppsqm DOUBLE, scope VARCHAR,
    n_obs_commune INTEGER, n_obs_maille INTEGER, r2_adj DOUBLE, year INTEGER
)
"""
META_DDL = """
CREATE TABLE IF NOT EXISTS ref_rents_meta (
    segment VARCHAR, url VARCHAR, year INTEGER, rows INTEGER, built_at TIMESTAMP
)
"""


# ------------------------------------------------------------------ helpers

def _key(name: Any) -> str:
    """« lwr.IPm2 » → « lwripm2 », « INSEE_C » → « inseec »: one column whatever
    its casing, accents and punctuation across editions."""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return "".join(c for c in s if c.isalnum())


def _text(raw: Any) -> Optional[str]:
    s = str(raw).strip() if raw is not None else ""
    return s or None


def _number(raw: Any) -> Optional[float]:
    """« 12,4 » or « 12.4 »; None for an empty cell, « NA » or garbage."""
    s = _text(raw)
    if s is None:
        return None
    try:
        v = float(s.replace("\u00a0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _int(raw: Any) -> Optional[int]:
    v = _number(raw)
    return int(round(v)) if v is not None else None


def _commune(raw: Any) -> Optional[str]:
    """« 1004 » → « 01004 »: some exports drop the leading zero; « 2a004 » → « 2A004 »."""
    s = _text(raw)
    if s is None:
        return None
    return s.zfill(5) if s.isdigit() and len(s) < 5 else s.upper()


def _scope(raw: Any) -> Optional[str]:
    """TYPPRED: « commune » (predicted for the commune itself), « maille » (for
    a group of neighbouring communes) or « epci » (for its intercommunality)."""
    s = _key(raw or "")
    if s.startswith("com"):
        return "commune"
    if s.startswith("mail"):
        return "maille"
    if s.startswith("epci"):
        return "epci"
    return s or None


def segment_of(name: str) -> Optional[str]:
    """The segment a resource holds, from its file name or title.

    `pred-app12-mef-dhup.csv` and `pred-app3-…` must be tested before the
    bare `pred-app-…`, which every flat file would otherwise match.
    """
    s = _key(Path(urllib.parse.urlparse(name).path).name or name)
    if "app12" in s or "t1t2" in s:
        return "apartment_12"
    if "app3" in s or "t3" in s:
        return "apartment_3"
    if "mai" in s:
        return "house"
    if "app" in s:
        return "apartment"
    return None


def decode(body: bytes) -> str:
    """UTF-8 (with or without a byte-order mark) or, failing that, Windows-1252:
    the editions have shipped in both."""
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return body.decode("cp1252", errors="replace")


# ------------------------------------------------------------------- parse

def rent_rows(lines: Iterable[str], segment: str, year: Optional[int]) -> Iterator[tuple]:
    """`ref_rents` rows from one segment's CSV (`;` or `,`, header first)."""
    lines = iter(lines)
    header = next(lines, "")
    delimiter = ";" if header.count(";") >= header.count(",") else ","
    reader = csv.DictReader([header, *lines], delimiter=delimiter)
    for raw in reader:
        row = {_key(k): v for k, v in raw.items() if k is not None}
        code = _commune(row.get("inseec") or row.get("codeinsee") or row.get("insee"))
        rent = _number(row.get("loypredm2"))
        if code is None or rent is None or not PPSQM_RANGE[0] <= rent <= PPSQM_RANGE[1]:
            continue
        yield (code, _text(row.get("libgeo")), _text(row.get("dep")), segment,
               round(rent, 2), _round(_number(row.get("lwripm2"))),
               _round(_number(row.get("upripm2"))), _scope(row.get("typpred")),
               _int(row.get("nbobscom")), _int(row.get("nbobsmail")),
               _round(_number(row.get("r2adj")), 3), year)


def _round(v: Optional[float], digits: int = 2) -> Optional[float]:
    return round(v, digits) if v is not None else None


def parse(body: bytes, segment: str, year: Optional[int]) -> list[tuple]:
    return list(rent_rows(io.StringIO(decode(body)), segment, year))


# ---------------------------------------------------------------- download

def fetch(url: str, *, retries: int = RETRIES, pause_s: float = 5.0,
          opener: Callable[..., Any] = urllib.request.urlopen) -> Optional[bytes]:
    """The body at `url`, or None after `retries` failures (429 and 5xx retried)."""
    req = urllib.request.Request(url, headers={"User-Agent": "arpent-dvf-builder"})
    for attempt in range(1, retries + 1):
        try:
            # data.gouv.fr URLs, or a file the operator named.
            with opener(req, timeout=180) as r:  # nosec B310
                return bytes(r.read())
        except urllib.error.HTTPError as e:
            print(f"[rents] {url[:80]}…: HTTP {e.code} (try {attempt}/{retries})", flush=True)
            if not (e.code == 429 or e.code >= 500) or attempt == retries:
                return None
            time.sleep(pause_s * attempt)
        except Exception as e:  # noqa: BLE001 — network: report and give up
            print(f"[rents] {url[:80]}…: {type(e).__name__}: {e} (try {attempt}/{retries})",
                  flush=True)
            if attempt == retries:
                return None
            time.sleep(pause_s * attempt)
    return None


def _json(body: Optional[bytes]) -> Any:
    if not body:
        return None
    try:
        return json.loads(decode(body))
    except ValueError:
        return None


def latest_dataset(listing: Any) -> Optional[dict]:
    """The newest « Carte des loyers … en <year> » of a data.gouv.fr search."""
    best: tuple[int, dict] | None = None
    for ds in (listing or {}).get("data") or []:
        if not isinstance(ds, dict) or ds.get("deleted") or ds.get("archived"):
            continue
        m = _TITLE.search(ds.get("title") or "")
        if not m:
            continue
        year = int(m.group(1))
        if best is None or year > best[0]:
            best = (year, ds)
    return best[1] if best else None


def dataset_year(ds: dict) -> Optional[int]:
    m = _DATASET_YEAR.search(ds.get("title") or "") or _DATASET_YEAR.search(ds.get("slug") or "")
    return int(m.group(1)) if m else None


def resources(ds: dict) -> dict[str, str]:
    """Segment → CSV URL. The first matching resource of a segment wins: the
    dataset also lists the methodology note and older formats."""
    out: dict[str, str] = {}
    for r in ds.get("resources") or []:
        url = r.get("url") or ""
        fmt = (r.get("format") or "").lower()
        if not (fmt == "csv" or url.lower().endswith(".csv")):
            continue
        seg = segment_of(url) or segment_of(r.get("title") or "")
        if seg and seg not in out:
            out[seg] = url
    return out


def find_dataset(download: Callable[[str], Optional[bytes]] = fetch) -> Optional[dict]:
    if DATASET:
        return _json(download(API + urllib.parse.quote(DATASET) + "/"))
    return latest_dataset(_json(download(SEARCH_URL)))


# ------------------------------------------------------------------- write

def write_segment(con: Any, segment: str, rows: list[tuple], url: str,
                  year: Optional[int], *, min_rows: int = MIN_ROWS) -> int:
    """Replace one segment's rows, in one transaction. Too few: untouched."""
    if len(rows) < min_rows:
        return 0
    con.execute("BEGIN TRANSACTION")
    try:
        con.execute(DDL)
        con.execute(META_DDL)
        con.execute("DELETE FROM ref_rents WHERE segment = ?", [segment])
        con.executemany(
            "INSERT INTO ref_rents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.execute("DELETE FROM ref_rents_meta WHERE segment = ?", [segment])
        con.execute("INSERT INTO ref_rents_meta VALUES (?, ?, ?, ?, current_timestamp)",
                    [segment, url, year, len(rows)])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(rows)


def build(db_path: Path, *, files: Optional[dict[str, Path]] = None,
          year: Optional[int] = None,
          download: Callable[[str], Optional[bytes]] = fetch,
          min_rows: int = MIN_ROWS) -> int:
    """Every segment; 0 when all four were written, 1 when one kept its old rows."""
    sources: dict[str, str] = {}
    if files:
        sources = {seg: str(p) for seg, p in files.items()}
    else:
        ds = find_dataset(download)
        if not ds:
            print("[rents] no « Carte des loyers » dataset found on data.gouv.fr — "
                  "previous reference kept", flush=True)
            return 1
        year = year or dataset_year(ds)
        sources = resources(ds)
        print(f"[rents] {ds.get('title')} ({len(sources)} file(s))", flush=True)

    con = duckdb.connect(str(db_path))
    failed: list[str] = []
    try:
        con.execute(DDL)
        con.execute(META_DDL)
        for segment in SEGMENTS:
            origin = sources.get(segment)
            if origin is None:
                failed.append(segment)
                print(f"[rents] {segment}: no file — previous rows kept", flush=True)
                continue
            t0 = time.time()
            body = Path(origin).read_bytes() if files else download(origin)
            rows = parse(body, segment, year) if body else []
            n = write_segment(con, segment, rows, origin, year, min_rows=min_rows)
            if n == 0:
                failed.append(segment)
                print(f"[rents] {segment}: {len(rows):,} usable row(s) from {origin[:80]} — "
                      f"previous rows kept", flush=True)
                continue
            print(f"[rents] {segment}: {n:,} communes ({time.time() - t0:.1f}s)", flush=True)
        return 1 if failed else 0
    finally:
        con.close()


def _file_arg(raw: str) -> tuple[str, Path]:
    seg, sep, path = raw.partition("=")
    if not sep or seg not in SEGMENTS:
        raise argparse.ArgumentTypeError(f"attendu <segment>=<fichier>, segment parmi {SEGMENTS}")
    return seg, Path(path)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    ap.add_argument("--file", action="append", type=_file_arg, default=[],
                    help="CSV déjà téléchargé, ex. apartment=pred-app-mef-dhup.csv (répétable)")
    ap.add_argument("--year", type=int, default=None, help="millésime des fichiers --file")
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db, files=dict(args.file) or None, year=args.year)


if __name__ == "__main__":
    raise SystemExit(main())
