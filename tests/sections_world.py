"""A small Bordeaux for the section map, the zone comparison and the building
sheet: DVF sales carrying their parcel id, the per-section tables built by
`docker/dvf/build_sections.py`, a hand-written cadastre and a few rentals.

Everything is hard-coded; nothing reaches the network.

    33063000HT  Bordeaux, flats 2021-2024 (4 000 → 4 600 €/m²) + 3 houses
    33063000HU  Bordeaux, 4 flats at 5 000 €/m², a two-lot sale and an outlier
    33063123AB  Bordeaux, prefix 123 (a merged commune's old section), 1 sale
    33063000KI  Bordeaux outline with no sale: never stored
    33281000AB  Mérignac, 3 flats at 3 000 €/m²
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import sqlite3
import sys
import time
from pathlib import Path

import duckdb
import pytest

from arpent import duck, opendata, store

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_dvf = _load("build_dvf")
build_sections = _load("build_sections")

COLUMNS = ("date_mutation", "year", "nature_mutation", "valeur_fonciere", "adresse_numero",
           "adresse_nom_voie", "code_commune", "nom_commune", "type_local",
           "surface_reelle_bati", "longitude", "latitude", "price_per_sqm", "id_parcelle")

PARCEL = "33063000HT0012"  # the building sheet's parcel
CENTER = (44.835, -0.575)  # inside 33063000HT


def _row(n: int, date: str, price: float, surface: float, insee: str, commune: str,
         parcel: str, lng: float, lat: float, type_local: str = "Appartement",
         nature: str = "Vente", street: str = "RUE TEST") -> tuple:
    ppsqm = price / surface if surface and surface >= 5 else None
    return (date, int(date[:4]), nature, price, str(n), street, insee, commune, type_local,
            surface, lng, lat, ppsqm, parcel)


def sales() -> list[tuple]:
    rows: list[tuple] = []
    n = 0
    # 33063000HT: five flats a year, the median rising then easing.
    for year, ppsqm in ((2021, 4000), (2022, 4300), (2023, 4600), (2024, 4500)):
        for k in range(5):
            n += 1
            surface = 40.0 + k * 5
            price = (ppsqm + (k - 2) * 50) * surface
            parcel = PARCEL if k < 2 else f"33063000HT{k:04d}"
            rows.append(_row(n, f"{year}-0{k + 3}-1{k}", price, surface, "33063", "Bordeaux",
                             parcel, -0.575 + k * 0.001, 44.835))
    for k in range(3):
        n += 1
        rows.append(_row(n, "2024-09-01", 3500.0 * 100, 100.0, "33063", "Bordeaux",
                         f"33063000HT01{k:02d}", -0.578, 44.832, type_local="Maison"))
    # A flat sold with its cellar on PARCEL: one sale, two rows.
    n += 1
    rows.append(_row(n, "2025-08-20", 117_000.0, 26.0, "33063", "Bordeaux", PARCEL,
                     -0.575, 44.835))
    rows.append(_row(n, "2025-08-20", 117_000.0, 0.0, "33063", "Bordeaux", PARCEL,
                     -0.575, 44.835, type_local="Dépendance"))
    # 33063000HU: four flats at ~5 000 €/m².
    for k in range(4):
        n += 1
        rows.append(_row(n, "2024-05-0" + str(k + 1), (5000 + k * 10) * 50.0, 50.0, "33063",
                         "Bordeaux", f"33063000HU{k:04d}", -0.565, 44.835))
    # A two-lot mutation (same date, price, address): excluded from medians.
    n += 1
    for _ in range(2):
        rows.append(_row(n, "2024-06-01", 900_000.0, 30.0, "33063", "Bordeaux",
                         "33063000HU0099", -0.565, 44.836))
    # Outlier at 50 €/m²: outside the sanity band.
    n += 1
    rows.append(_row(n, "2024-06-02", 2_500.0, 50.0, "33063", "Bordeaux", "33063000HU0098",
                     -0.565, 44.836))
    # 33063123AB: a section under a non-default prefix.
    n += 1
    rows.append(_row(n, "2023-01-05", 4200.0 * 45, 45.0, "33063", "Bordeaux", "33063123AB0001",
                     -0.545, 44.835))
    # Mérignac.
    for k in range(3):
        n += 1
        rows.append(_row(n, "2023-04-0" + str(k + 1), 3000.0 * 60, 60.0, "33281", "Mérignac",
                         f"33281000AB{k:04d}", -0.645, 44.835))
    return rows


def _square(code: str, commune: str, prefixe: str, section: str, w: float) -> dict:
    s, n, e = 44.83, 44.84, w + 0.01
    ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
    return {"type": "Feature", "id": code,
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": {"id": code, "commune": commune, "prefixe": prefixe, "code": section}}


FEATURES = [
    _square("33063000HT", "33063", "000", "HT", -0.58),
    _square("33063000HU", "33063", "000", "HU", -0.57),
    _square("33063000KI", "33063", "000", "KI", -0.56),
    _square("33063123AB", "33063", "123", "AB", -0.55),
    _square("33281000AB", "33281", "000", "AB", -0.65),
]


def write_cadastre(path: Path, features: list[dict]) -> Path:
    """An Etalab-shaped file: the collection's header, one feature per line."""
    lines = ['{"type":"FeatureCollection","features":[']
    lines += [json.dumps(f, separators=(",", ":")) + ("," if i < len(features) - 1 else "")
              for i, f in enumerate(features)]
    lines.append("]}")
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def build_db(path: Path, *, with_sections: bool = True) -> Path:
    con = duckdb.connect(str(path))
    build_dvf._init_schema(con)
    con.executemany(
        f"INSERT INTO dvf ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
        sales())
    if with_sections:
        build_sections.aggregate(con)
        build_sections.write_sections(con, FEATURES, None)
        # Same rule as the build: only sections with sales are kept.
        con.execute("DELETE FROM cadastre_sections WHERE code NOT IN "
                    "(SELECT code FROM dvf_sections)")
    con.close()
    return path


def _rentals() -> list[tuple]:
    now = int(time.time())
    out = []
    for i in range(5):
        out.append((f"bx-rent-{i}", "leboncoin", "for_rent", "apartment", 40.0, 2,
                    600.0 + i * 20, "private", f"T2 {i}", f"https://example.test/bx{i}",
                    44.835, -0.57, "33000", "Bordeaux", "33", "33063", now - 86400, now))
    return out


def build_listings(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(store._SCHEMA)
    conn.executemany(
        """INSERT INTO listings (id, site, kind, property_type, surface, rooms, price,
                                 seller_kind, title, url, lat, lng, zipcode, city,
                                 department, insee_code, first_seen_at, last_seen_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        _rentals())
    conn.commit()
    conn.close()
    return path


def point_duck(monkeypatch, dvf_path: Path, listings_path: Path) -> None:
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf_path))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings_path)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(dvf_path))
    monkeypatch.setattr(duck, "_con", None)


@pytest.fixture
def bordeaux(tmp_path, monkeypatch):
    """The world above, wired into `duck`; yields its directory."""
    from arpent.tools import map_building, map_zones

    dvf = build_db(tmp_path / "dvf.duckdb")
    listings = build_listings(tmp_path / "listings.db")
    point_duck(monkeypatch, dvf, listings)
    map_zones._memo.clear()
    map_building._memo.clear()
    yield tmp_path
    duck.close()
    map_zones._memo.clear()
    map_building._memo.clear()
