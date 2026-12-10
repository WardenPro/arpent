"""A small, deterministic France for the end-to-end tests and demos.

Four towns of the reference captures — La Ciotat, Boulogne-Billancourt,
Paris 15e, Nancy — each with a block of DVF sales around a known €/m², and a
few dozen listings priced around (and some well under) that market, with
photos. Everything is derived from a fixed seed and from `now`, so two runs
draw the same page: the visual snapshots depend on it.

Nothing here touches the network: photos are generated PNGs served by a
patched image proxy (see server.py).
"""
from __future__ import annotations

import importlib.util
import json
import random
import struct
import sys
import time
import zlib
from pathlib import Path

import duckdb

from arpent import store

ROOT = Path(__file__).resolve().parent.parent

# name, INSEE, zipcode, department, lat, lng, DVF €/m², sea view words?
TOWNS = [
    ("La Ciotat", "13028", "13600", "13", 43.1748, 5.6045, 5200.0, True),
    ("Boulogne-Billancourt", "92012", "92100", "92", 48.8352, 2.2410, 8800.0, False),
    ("Paris 15e Arrondissement", "75115", "75015", "75", 48.8421, 2.2988, 10500.0, False),
    ("Nancy", "54395", "54000", "54", 48.6921, 6.1844, 2400.0, False),
]

DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
)"""

PHRASES = [
    "Appartement traversant et lumineux, séjour ouvert sur balcon.",
    "Cuisine équipée, salle d'eau refaite, double vitrage.",
    "Proche commerces, écoles et transports, quartier calme.",
    "Cave et place de parking en sous-sol.",
    "Copropriété bien entretenue, faibles charges.",
]
SEA = "Superbe vue mer depuis la terrasse, à deux pas des plages."


def _sales(rng: random.Random) -> list[tuple]:
    rows: list[tuple] = []
    for name, insee, _zip, _dep, lat, lng, ppsqm, _sea in TOWNS:
        commune = name
        for i in range(10):
            for j in range(10):
                p = ppsqm * (1 + (i - 5) * 0.01) * rng.uniform(0.95, 1.05)
                surface = 35.0 + (i * 10 + j) % 60
                rows.append((
                    "2024-06-01", 2024, "Vente", round(p * surface), insee, commune,
                    "RUE DEMO", str(len(rows) + 1), "Appartement", surface, None,
                    lng + (j - 5) * 0.0012, lat + (i - 5) * 0.0009, p,
                ))
    return rows


# Four years of sales around Bordeaux, no listing there: what the chat's price
# chart (« L'Analyste de zone », e2e/server.py) draws — Bordeaux sliding from
# ~4 520 to ~4 025 €/m², its neighbours on their own course.
HISTORY = [
    ("Bordeaux", "33063", 44.8378, -0.5792, [4520, 4580, 4690, 4600, 4560, 4540, 4520, 4520,
                                             4480, 4420, 4350, 4300, 4250, 4180, 4120, 4090,
                                             4050, 4025]),
    ("Mérignac", "33281", 44.8386, -0.6436, [3600 + 8 * q for q in range(18)]),
    ("Pessac", "33318", 44.8067, -0.6311, [3500 - 5 * q for q in range(18)]),
    ("Talence", "33522", 44.8079, -0.5886, [3900 - 12 * q for q in range(18)]),
]


def _history(start: int) -> list[tuple]:
    rows: list[tuple] = []
    for name, insee, lat, lng, medians in HISTORY:
        for q, median in enumerate(medians):  # T1 2022 → T2 2026
            year, month = 2022 + q // 4, 3 * (q % 4) + 2
            for k in range(7):
                p = median + (k - 3) * 15.0
                surface = 30.0 + 4 * k
                rows.append((
                    f"{year}-{month:02d}-15", year, "Vente", round(p * surface), insee, name,
                    "COURS DEMO", str(start + len(rows)), "Appartement", surface, None,
                    lng + (k - 3) * 0.002, lat + (q % 6 - 3) * 0.002, p,
                ))
    return rows


def build_dvf(path: Path) -> None:
    con = duckdb.connect(str(path))
    con.execute(DVF_DDL)
    sales = _sales(random.Random(1))
    con.executemany(f"INSERT INTO dvf VALUES ({','.join('?' * 14)})",
                    sales + _history(len(sales) + 1))
    con.close()
    spec = importlib.util.spec_from_file_location("build_h3", ROOT / "docker" / "dvf" / "build_h3.py")
    assert spec and spec.loader
    build_h3 = importlib.util.module_from_spec(spec)
    sys.modules["build_h3"] = build_h3
    spec.loader.exec_module(build_h3)
    if build_h3.build(path) != 0:
        raise RuntimeError("H3 grid build failed")


def _listing(rng: random.Random, n: int, town: tuple, kind: str, now: int) -> dict:
    name, insee, zipcode, dep, lat, lng, ppsqm, sea = town
    rooms = rng.randint(1, 5)
    surface = float(18 + rooms * 17 + rng.randint(0, 9))
    # One ad in four is a real discount, so « Opportunité » badges appear.
    factor = rng.choice([0.68, 0.8, 0.95, 1.0, 1.05, 1.1]) if kind == "for_sale" else 1.0
    price = round(ppsqm * surface * factor, -2) if kind == "for_sale" else round(surface * ppsqm / 330, -1)
    desc = " ".join(rng.sample(PHRASES, 3))
    if sea and n % 2 == 0:
        desc = SEA + " " + desc
    city = name.split(" ")[0] if name.startswith("Paris") else name
    return {
        "id": f"demo{n:03d}", "site": "leboncoin", "kind": kind, "property_type": "apartment",
        "surface": surface, "rooms": rooms, "dpe": "ABCDEFG"[n % 7], "price": price,
        "seller_kind": "private" if n % 3 else "pro",
        "title": f"{'T' + str(rooms)} {('vue mer ' if sea and n % 2 == 0 else '')}{surface:.0f} m²",
        "url": f"https://www.leboncoin.fr/ad/ventes_immobilieres/{1000 + n}",
        "lat": lat + rng.uniform(-0.003, 0.003), "lng": lng + rng.uniform(-0.004, 0.004),
        "zipcode": zipcode, "city": city, "department": dep, "insee_code": insee,
        # Fixed offsets from now: « Nouvelle annonce » and the recent sort are stable.
        "first_seen_at": now - (n % 9) * 86400, "last_seen_at": now - n * 60,
        "description": desc,
        "images": json.dumps([f"https://img.leboncoin.fr/demo/{n}-{k}.jpg" for k in range(n % 6)]) or None,
    }


def build_listings(path: Path, now: int) -> int:
    rng = random.Random(2)
    rows = []
    for town in TOWNS:
        for kind in ["for_sale"] * 12 + ["for_rent"] * 4:
            rows.append(_listing(rng, len(rows), town, kind, now))
    cols = list(rows[0])
    with store._connect(path) as conn:
        conn.executemany(
            f"INSERT INTO listings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [tuple(r[c] for c in cols) for r in rows],
        )
        # One price drop, for the alerts (lot 9): demo002, a La Ciotat sale,
        # asked 10 % more until two days ago.
        old = next(r for r in rows if r["id"] == "demo002")
        conn.executemany(
            "INSERT INTO price_history (listing_id, observed_at, price, last_observed_at) "
            "VALUES (?, ?, ?, ?)",
            [("demo002", now - 30 * 86400, round(old["price"] * 1.1), now - 3 * 86400),
             ("demo002", now - 2 * 86400, old["price"], now)])
    return len(rows)


def build(directory: Path, now: int | None = None) -> tuple[Path, Path]:
    """Writes `dvf.duckdb` and `listings.db` under `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    dvf, listings = directory / "dvf.duckdb", directory / "listings.db"
    build_dvf(dvf)
    build_listings(listings, now or int(time.time()))
    return dvf, listings


# What Géorisques answers for every demo town, in the shape of its real
# endpoints (see tests/test_environs.py): enough for each line of the
# « Risques » block to show a different state.
RISKS: dict[str, dict] = {
    "sismicite": {"results": 1, "data": [{"code_zone": "2", "zone_sismicite": "2 - FAIBLE"}]},
    "radon": {"results": 1, "data": [{"classe_potentiel": "1"}]},
    "rga": {"codeExposition": "2", "exposition": "Exposition moyenne"},
    "azi": {"results": 0, "data": []},
    "catnat": {"results": 2, "data": [
        {"date_debut_evt": "23/10/2019", "libelle_risque_jo": "Inondations et/ou Coulées de Boue"},
        {"date_debut_evt": "14/09/2006", "libelle_risque_jo": "Mouvements de terrain"},
    ]},
    "icpe": {"results": 1, "data": [
        {"raisonSociale": "Garage de démonstration", "regime": "Enregistrement",
         "statutSeveso": "Non Seveso"},
    ]},
}

# category → [(name, metres from the listing)], the same around every ad.
PLACES: dict[str, list[tuple[str, float]]] = {
    "rail_station": [("Gare centrale", 1450.0)],
    "bus_stop": [("Mairie", 180.0), ("Les Platanes", 320.0)],
    "nursery_school": [("École maternelle des Pins", 520.0)],
    "primary_school": [("École Jean Jaurès", 450.0)],
    "middle_school": [("Collège Marcel Pagnol", 1300.0)],
    "high_school": [("Lycée Victor Hugo", 2100.0)],
    "doctor": [("Cabinet médical du Port", 400.0)],
    "pharmacy": [("Pharmacie du Port", 260.0)],
    "supermarket": [("Supermarché du centre", 640.0)],
    "bakery": [("Boulangerie Martin", 150.0)],
}


async def georisques(kind: str, **_where: object) -> dict:
    """`opendata.georisques` without the network: the same answer everywhere."""
    return RISKS.get(kind, {"results": 0, "data": []})


async def places(categories: dict[str, int], lat: float, lng: float, **_opts: object) -> dict:
    """`geo.pois_many` without Overpass: each place due north of the point."""
    from arpent.geo import POI

    return {
        cat: [POI(name=name, lat=lat + d / 111_320, lng=lng, distance_m=d)
              for name, d in PLACES.get(cat, []) if d <= radius]
        for cat, radius in categories.items()
    }


def png(seed: str, width: int = 320, height: int = 240) -> bytes:
    """A two-tone gradient PNG, coloured by `seed` — a stand-in photo."""
    h = zlib.crc32(seed.encode())
    a = ((h >> 16) & 0xFF, (h >> 8) & 0xFF, h & 0xFF)
    b = (40, 40, 48)
    rows = bytearray()
    for y in range(height):
        t = y / height
        px = bytes(int(a[c] * (1 - t) + b[c] * t) for c in range(3))
        rows += b"\x00" + px * width

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))
