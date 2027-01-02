"""A small, deterministic France for the end-to-end tests and demos.

Four towns of the reference captures — La Ciotat, Boulogne-Billancourt,
Paris 15e, Nancy — each with a block of DVF sales around a known €/m², and a
few dozen listings priced around (and some well under) that market, with
photos. Everything is derived from a fixed seed and from `now`, so two runs
draw the same page: the visual snapshots depend on it.

Each town is cut into four cadastral sections (AB, AC, AD, AE, one per
quadrant of its block of sales) with their outlines, so the section map, the
zone comparison and the building sheet have something to show; the open
sources those call (cadastre, PLU, RNB, BDNB, ADEME, OpenStreetMap) are
answered by `patch_open_data`, never the network.

Nancy has a train station and a few schools (`build_pois.py`'s tables), and
every ad its distances to them, computed by `arpent.proximity` itself: the
« près de la gare » search has something true to find. The other towns have
none within 25 km, as a town without a reference would.

Rents know furnished from unfurnished: of each town's four rentals one is
furnished, two are not and one does not say. The specs count those four, too
few for a median on each side, so every town also has rentals let and gone
since (`_let_since`): off the lists and the pins, still in the year of rents
that the yields and the furnished premium are measured on.

Every town has its living conditions (safety, hospitals, rank) beside the
median of the communes of its size: the « Cadre de vie » of the map.

Each town says how well its ads are followed (`READINGS`).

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
from typing import Any

import duckdb

from arpent import departements, store

ROOT = Path(__file__).resolve().parent.parent

# name, INSEE, zipcode, department, lat, lng, DVF €/m², sea view words?
TOWNS = [
    ("La Ciotat", "13028", "13600", "13", 43.1748, 5.6045, 5200.0, True),
    ("Boulogne-Billancourt", "92012", "92100", "92", 48.8352, 2.2410, 8800.0, False),
    ("Paris 15e Arrondissement", "75115", "75015", "75", 48.8421, 2.2988, 10500.0, False),
    ("Nancy", "54395", "54000", "54", 48.6921, 6.1844, 2400.0, False),
]

NANCY = "54395"
LA_CIOTAT = "13028"

DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE, id_parcelle VARCHAR
)"""

# The sales sit on a 10 x 10 grid around each town's centre, row `i` north
# and column `j` east by these steps; a quadrant of it is one section.
STEP_LAT, STEP_LNG = 0.0009, 0.0012
SECTIONS = {(False, False): "AB", (False, True): "AC", (True, False): "AD", (True, True): "AE"}

PHRASES = [
    "Appartement traversant et lumineux, séjour ouvert sur balcon.",
    "Cuisine équipée, salle d'eau refaite, double vitrage.",
    "Proche commerces, écoles et transports, quartier calme.",
    "Cave et place de parking en sous-sol.",
    "Copropriété bien entretenue, faibles charges.",
]
SEA = "Superbe vue mer depuis la terrasse, à deux pas des plages."


def section_of(insee: str, i: int, j: int) -> str:
    return f"{insee}000{SECTIONS[(i >= 5, j >= 5)]}"


def parcel_of(insee: str, i: int, j: int) -> str:
    """Up to four sales to a parcel (two rows by two columns)."""
    return f"{section_of(insee, i, j)}{(i % 5) // 2 + 1:02d}{(j % 5) // 2 + 1:02d}"


def _sales(rng: random.Random) -> list[tuple]:
    rows: list[tuple] = []
    for name, insee, _zip, _dep, lat, lng, ppsqm, _sea in TOWNS:
        commune = name
        for i in range(10):
            for j in range(10):
                p = ppsqm * (1 + (i - 5) * 0.01) * rng.uniform(0.95, 1.05)
                surface = 35.0 + (i * 10 + j) % 60
                # Nancy's sales spread over four years, so its price curve has
                # points. La Ciotat's over five, two rows a year going north:
                # the rows already rise 1 % each, so the ads there (demo011)
                # show a « Tendance du quartier » that climbs. The other towns
                # keep their single year.
                year = (2021 + i % 4 if insee == NANCY
                        else 2020 + i // 2 if insee == LA_CIOTAT else 2024)
                rows.append((
                    f"{year}-06-01", year, "Vente", round(p * surface), insee, commune,
                    "RUE DEMO", str(len(rows) + 1), "Appartement", surface, None,
                    lng + (j - 5) * STEP_LNG, lat + (i - 5) * STEP_LAT, p,
                    parcel_of(insee, i, j),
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
                    lng + (k - 3) * 0.002, lat + (q % 6 - 3) * 0.002, p, None,
                ))
    return rows


def section_features() -> list[dict]:
    """The sections' outlines as Etalab's cadastre file has them: rectangles
    around each quadrant of a town's sales, meeting halfway between rows."""
    features = []
    for _name, insee, _zip, _dep, lat, lng, *_ in TOWNS:
        for (north, east), section in SECTIONS.items():
            s = lat + ((0 if north else -5) - 0.5) * STEP_LAT
            w = lng + ((0 if east else -5) - 0.5) * STEP_LNG
            n, e = s + 5 * STEP_LAT, w + 5 * STEP_LNG
            ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
            features.append({
                "type": "Feature",
                "properties": {"id": f"{insee}000{section}", "commune": insee,
                               "prefixe": "000", "code": section},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            })
    return features


# Around Nancy's block of ads (± 300 m north-south, ± 300 m east-west): the
# station south-west of it, so « près de la gare » keeps some ads, not all.
STATIONS = [("87141002", "Nancy-Ville (démo)", "A", NANCY, 48.6880, 6.1720)]
# uai, name, level, public, lat, lng: a primary school is two rows.
SCHOOLS = [
    ("0540001A", "École Jules Ferry (démo)", "maternelle", True, 48.6935, 6.1870),
    ("0540001A", "École Jules Ferry (démo)", "elementaire", True, 48.6935, 6.1870),
    ("0540002B", "Collège Jacques Callot (démo)", "college", True, 48.6970, 6.1790),
    ("0540003C", "Lycée Henri Poincaré (démo)", "lycee", False, 48.6880, 6.1900),
]


def build_pois(con: Any) -> None:
    """The stations and schools reference, written by the builder itself."""
    pois = _load("build_pois", "build_pois.py")
    pois.write_stations(con, [(uic, name, seg, code, lat, lng)
                              for uic, name, seg, code, lat, lng in STATIONS], "démo")
    pois.write_schools(con, [(uai, name, level, public, NANCY, "Nancy", lat, lng)
                             for uai, name, level, public, lat, lng in SCHOOLS], "démo")


# The estimated rent of a flat, €/m², where the map of rents has something to
# colour: the other towns with ads, then the towns of the price chart, which
# have sales and not a single ad. Invented, near what such towns ask.
# Boulogne-Billancourt is left out: the map falls back on its ads there.
RENTS_ELSEWHERE = [
    ("Paris 15e Arrondissement (démo)", "75115", 30.4), ("Nancy (démo)", NANCY, 12.6),
    ("Cassis (démo)", "13022", 17.9),
    ("Bordeaux (démo)", "33063", 16.2), ("Mérignac (démo)", "33281", 14.6),
    ("Pessac (démo)", "33318", 14.9), ("Talence (démo)", "33522", 15.7),
]
# And every département of the whole-France view: a town that asks this much
# (9 where not said, give or take) and a village, under made-up codes.
DEPARTMENT_RENTS = {
    "01": 13.0, "06": 19.2, "13": 15.6, "14": 12.2, "17": 13.1, "2A": 14.6, "2B": 12.6, "29": 10.8,
    "30": 11.6, "31": 13.6, "33": 14.4, "34": 14.5, "35": 13.2, "37": 11.7, "38": 13.1, "40": 12.7,
    "44": 13.7, "45": 11.2, "54": 11.3, "56": 11.8, "57": 11.0, "59": 12.6, "60": 12.4, "64": 13.0,
    "66": 11.8, "67": 13.0, "68": 10.6, "69": 14.4, "73": 14.2, "74": 17.1, "75": 30.0, "76": 11.6,
    "77": 15.0, "78": 17.4, "83": 15.5, "84": 12.4, "91": 16.1, "92": 24.0, "93": 18.3, "94": 20.2,
    "95": 16.0,
}


def _rents_of_the_country() -> list[tuple[str, str, str, float, int]]:
    """(code, name, département, €/m², ads behind it) of every demo commune but La Ciotat."""
    rows = [(code, name, code[:2], rent, 900) for name, code, rent in RENTS_ELSEWHERE]
    for i, dep in enumerate(sorted(d for d in departements.outlines() if len(d) == 2)):
        town = DEPARTMENT_RENTS.get(dep, 8.0 + i * 7 % 20 / 10)
        rows += [(f"{dep}901", f"Ville de démo ({dep})", dep, town, 2000),
                 (f"{dep}902", f"Village de démo ({dep})", dep, round(town * 0.8, 2), 20)]
    return rows


def build_rents_reference(con: Any) -> None:
    """The « Carte des loyers », in the table its builder creates: La Ciotat in
    every segment, the rest of the country in the one the map reads."""
    con.execute(_load("build_rents", "build_rents.py").DDL)
    con.executemany(
        "INSERT INTO ref_rents VALUES (?, ?, ?, 'apartment', ?, ?, ?, 'commune', ?, ?, 0.7, 2025)",
        [(code, name, dep, rent, round(rent * 0.77, 2), round(rent * 1.3, 2), n, n)
         for code, name, dep, rent, n in _rents_of_the_country()])
    con.executemany(
        "INSERT INTO ref_rents VALUES (?, 'La Ciotat', '13', ?, ?, ?, ?, 'commune', 900, 900, 0.7, 2025)",
        [(LA_CIOTAT, "apartment", 15.4, 11.9, 19.9), (LA_CIOTAT, "apartment_12", 17.8, 13.8, 23.0),
         (LA_CIOTAT, "apartment_3", 14.1, 10.9, 18.2), (LA_CIOTAT, "house", 14.6, 11.0, 19.3)])


# code, population, size class, then per 1 000 (dwellings, inhabitants…) the
# burglaries, violence, thefts and damage, the doctors per 10 000, the km to the
# emergencies and to a station, and the scores: safety, health, shops, leisure,
# station, overall, rank and out of how many.
LIVING = [
    ("13028", 38477, "20000", 7.2, 2.77, 13.77, 10.98, 12.2, 0.6, 2.6, 34, 70, 89, 9, 57, 52, 151, 349),
    ("13022", 6661, "5000", 5.02, 2.7, 18.57, 14.61, 18.0, 6.8, 2.3, 25, 72, 98, 70, 73, 68, 66, 1196),
    ("92012", 119019, "100000", 3.83, 1.74, 13.73, 7.56, 12.9, 1.5, 1.8, 85, 61, 50, 5, 53, 51, 18, 39),
    ("54395", 103671, "100000", 3.96, 6.7, 22.18, 11.57, 11.1, 1.0, 0.4, 35, 49, 82, 49, 53, 53, 16, 39),
    ("75115", 229713, "arrondissement", 7.93, 3.36, 26.98, 5.74, 9.2, 1.4, 1.4, 76, 33, 48, 8, 52, 43,
     36, 45),
]
# The other communes of each size: how many, their median rates and doctors, then
# the two scores of mafrance.app (first, step from one commune to the next), so
# that the demo's towns are compared with, and ranked among, the country's.
LIVING_PEERS = [
    ("20000", 349, (6.0, 3.4, 8.3, 9.1, 8.0), (0, 0.7755), (0, 0.929)),
    ("5000", 1202, (5.7, 2.2, 4.6, 6.9, 9.0), (0, 0.1529), (0, 0.911)),
    ("100000", 37, (5.2, 4.8, 15.2, 10.9, 11.4), (95, 8.7), (128, 3.2)),
    ("arrondissement", 19, (8.3, 4.3, 34.6, 11.2, 13.0), (150, 10), (110, 7)),
]
# code, then mafrance.app's scores for safety and the environment: the lower, the better.
MAFRANCE = [("13028", 171, 190), ("13022", 171, 77), ("92012", 103, 145), ("54395", 307, 217),
            ("75115", 145, 149)]
HOSPITALS = [
    ("emergency", "Centre Hospitalier de La Ciotat", LA_CIOTAT, 43.1793, 5.6095),
    ("maternity", "Centre Hospitalier de La Ciotat", LA_CIOTAT, 43.1796, 5.6055),
    ("emergency", "Hôpital Ambroise Paré", "92012", 48.8491, 2.2371),
    ("emergency", "Hôpital Européen Georges Pompidou", "75115", 48.8388, 2.2741),
    ("maternity", "Hôpital Necker Enfants Malades", "75115", 48.8460, 2.3145),
    ("emergency", "CHRU Nancy Hôpital Central", NANCY, 48.6840, 6.1895),
    ("maternity", "CHRU Nancy Maternité", NANCY, 48.6813, 6.1902),
]
def build_living(con: Any) -> None:
    """The living conditions, in the tables their builder creates."""
    living = _load("build_living", "build_living.py")
    con.execute(living.DDL)
    at = {code: (lat, lng) for _name, code, _zip, _dep, lat, lng, *_ in (*TOWNS, CASSIS)}
    rates = tuple(living.INDICATORS)
    rows = [{"code_commune": code, "population": people, "size_class": size,
             "lat": at[code][0], "lng": at[code][1],
             **dict(zip(rates, figures[:4], strict=True)), **{f"{r}_published": True for r in rates},
             **dict(zip(("doctors_10k", "emergency_km", "station_km",
                         *(f"score_{s}" for s in living.SCORES), "score", "rank", "rank_of"),
                        figures[4:], strict=True))}
            for code, people, size, *figures in LIVING]
    for row in rows:
        con.execute(f"INSERT INTO ref_living ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                    list(row.values()))
    con.executemany("INSERT INTO ref_hospitals VALUES (?, ?, ?, ?, ?)", HOSPITALS)
    con.execute(_load("build_mafrance", "build_mafrance.py").DDL)
    con.executemany("INSERT INTO ref_mafrance VALUES (?, ?, ?)", MAFRANCE)
    for size, count, medians, safety, environment in LIVING_PEERS:
        con.execute(f"INSERT INTO ref_living (code_commune, size_class, {', '.join(rates)}, doctors_10k) "
                    "SELECT ? || '-' || i, ?, ?, ?, ?, ?, ? FROM range(?) t(i)",
                    [size, size, *medians, count])
        con.execute("INSERT INTO ref_mafrance SELECT ? || '-' || i, ? + ? * i, ? + ? * i "
                    "FROM range(?) t(i)", [size, *safety, *environment, count])
    con.execute("INSERT INTO ref_mafrance_meta SELECT 'demo', count(*), TIMESTAMP '2026-12-01 08:00:00' "
                "FROM ref_mafrance")
    con.executemany("INSERT INTO ref_living_meta VALUES (?, 'demo', ?, ?, 0, current_timestamp)",
                    [("ssmsi", 2023, 2025), ("bpe", None, None)])


def build_dvf(path: Path) -> None:
    con = duckdb.connect(str(path))
    con.execute(DVF_DDL)
    sales = _sales(random.Random(1))
    con.executemany(f"INSERT INTO dvf VALUES ({','.join('?' * 15)})",
                    sales + _history(len(sales) + 1))
    sections = _load("build_sections", "build_sections.py")
    sections.aggregate(con)
    sections.write_sections(con, section_features(), keep=None)
    build_pois(con)
    build_rents_reference(con)
    build_living(con)
    con.close()
    if _load("build_h3", "build_h3.py").build(path) != 0:
        raise RuntimeError("H3 grid build failed")


def _load(name: str, filename: str) -> Any:
    """A build script of docker/dvf, which is not a package."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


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
    section = "ventes_immobilieres" if kind == "for_sale" else "locations"
    city = name.split(" ")[0] if name.startswith("Paris") else name
    return {
        "id": f"demo{n:03d}", "site": "leboncoin", "kind": kind, "property_type": "apartment",
        "surface": surface, "rooms": rooms, "dpe": "ABCDEFG"[n % 7], "price": price,
        "seller_kind": "private" if n % 3 else "pro",
        "title": f"{'T' + str(rooms)} {('vue mer ' if sea and n % 2 == 0 else '')}{surface:.0f} m²",
        "url": f"https://www.leboncoin.fr/ad/{section}/{1000 + n}",
        "lat": lat + rng.uniform(-0.003, 0.003), "lng": lng + rng.uniform(-0.004, 0.004),
        "zipcode": zipcode, "city": city, "department": dep, "insee_code": insee,
        # Fixed offsets from now: « Nouvelle annonce » and the recent sort are stable.
        "first_seen_at": now - (n % 9) * 86400, "last_seen_at": now - n * 60,
        "description": desc, "full_text": 1,
        "images": json.dumps([f"https://img.leboncoin.fr/demo/{n}-{k}.jpg" for k in range(n % 6)]) or None,
    }


# Of a town's four rentals, in order: 1 furnished, 0 not, None the ad does not say.
RENTAL_STATES = (0, 1, None, 0)
STATE_WORDS = {1: "Loué meublé.", 0: "Location non meublée.", None: ""}
FURNISHED_FACTOR = 1.14  # what a furnished home asks here over the same one empty

# The rentals gone since, the same sizes on both sides so that the gap between
# the two is the furniture's, and a few ads that do not say.
LET_SURFACES = {
    0: (28, 32, 36, 44, 48, 52, 56, 62, 68, 74, 80, 86),
    1: (28, 32, 36, 44, 48, 52, 56, 62, 68, 74, 80, 86),
    None: (30, 46, 58, 71),
}


def _state(row: dict, furnished: int | None) -> dict:
    """The ad with its state, in its words and in its rent."""
    if furnished:
        row["price"] = round(row["price"] * FURNISHED_FACTOR, -1)
    row["description"] = " ".join(filter(None, [row["description"], STATE_WORDS[furnished]]))
    return {**row, "furnished": furnished, "removed_at": None}


def _let_since(first: int, now: int) -> list[dict]:
    """Rentals let in the last months. A generator of their own: the ads the
    snapshots show keep the figures drawn for them."""
    rng = random.Random(3)
    rows: list[dict] = []
    for town in TOWNS:
        _name, _insee, _zip, _dep, lat, lng, ppsqm, _sea = town
        for furnished, surfaces in LET_SURFACES.items():
            for surface in surfaces:
                n = first + len(rows)
                rooms = 1 + surface // 22
                seen = now - (40 + n % 90) * 86400
                rows.append(_state({
                    **_listing(rng, n, town, "for_rent", now),
                    "surface": float(surface), "rooms": rooms,
                    "title": f"T{rooms} {surface} m²",
                    "price": round(surface * ppsqm / 330 * rng.uniform(0.96, 1.04), -1),
                    # Close to the centre: enough of them in one cell of the mesh.
                    "lat": lat + rng.uniform(-0.001, 0.001),
                    "lng": lng + rng.uniform(-0.001, 0.001),
                    "first_seen_at": seen - 20 * 86400, "last_seen_at": seen,
                }, furnished) | {"removed_at": seen})
    return rows


# Beside demo012, La Ciotat's first rental: flats of its size let there and in
# the next town, so « Loyers aux alentours » has a median at every scale.
CASSIS = ("Cassis", "13022", "13260", "13", 43.2140, 5.5390, 5800.0, True)
RENTALS_AROUND = [(TOWNS[0], 8), (CASSIS, 5)]


def _rentals_around(like: dict, first: int, now: int) -> list[dict]:
    """Drawn from their own seed, after every other ad: nothing else moves."""
    rng = random.Random(3)
    rows: list[dict] = []
    for town, count in RENTALS_AROUND:
        for i in range(count):
            ad = _listing(rng, first + len(rows), town, "for_rent", now)
            surface = round(like["surface"] * rng.uniform(0.75, 1.25))
            rows.append(_state({**ad, "surface": float(surface), "rooms": like["rooms"],
                                "title": f"T{like['rooms']} {surface} m²",
                                "price": round(town[6] / 330 * surface * rng.uniform(0.9, 1.15), -1)},
                               RENTAL_STATES[i % len(RENTAL_STATES)]))
    return rows


def build_listings(path: Path, now: int) -> int:
    rng = random.Random(2)
    rows = []
    for town in TOWNS:
        for kind, furnished in ([("for_sale", None)] * 12
                                + [("for_rent", state) for state in RENTAL_STATES]):
            rows.append(_state(_listing(rng, len(rows), town, kind, now), furnished))
    rows += _rentals_around(rows[12], len(rows), now)
    # One ad that left the site three days ago, on sale in Nancy: what a
    # favourite of a removed ad looks like. No search finds it.
    left = now - 3 * 86400
    gone = _listing(random.Random(4), len(rows), TOWNS[3], "for_sale", now)
    rows.append(_state({**gone, "last_seen_at": left}, None) | {"removed_at": left})
    rows += _let_since(len(rows), now)
    cols = list(rows[0])
    with store._connect(path, write=True) as conn:
        conn.executemany(
            f"INSERT INTO listings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [tuple(r[c] for c in cols) for r in rows],
        )
        # One price drop, for the alerts (lot 9): demo002, a La Ciotat sale,
        # asked 10 % more until two days ago.
        old = next(r for r in rows if r["id"] == "demo002")
        # Two drops in three months, for the detail page's « Historique du
        # prix »: demo011, the ad of the captures.
        cut = next(r for r in rows if r["id"] == "demo011")
        # Two of the demo account's favourites (e2e/server.py): one got cheaper
        # since it was kept, the other dearer.
        kept = {r["id"]: r["price"] for r in rows if r["id"] in ("demo050", "demo036")}
        day = 86400
        moved = {
            "demo050": [(now - 40 * day, round(kept["demo050"] * 1.05, -2), now - 4 * day),
                        (now - 3 * day, kept["demo050"], now)],
            "demo036": [(now - 40 * day, round(kept["demo036"] * 0.98, -2), now - 6 * day),
                        (now - 5 * day, kept["demo036"], now)],
            "demo002": [(now - 30 * day, round(old["price"] * 1.1), now - 3 * day),
                        (now - 2 * day, old["price"], now)],
            "demo011": [(now - 91 * day, round(cut["price"] * 1.07, -2), now - 56 * day),
                        (now - 55 * day, round(cut["price"] * 1.03, -2), now - 17 * day),
                        (now - 16 * day, cut["price"], now)],
        }
        # Online for 200 days at one price, for « Prix d'offre conseillé »: demo008,
        # a La Ciotat sale asked at the price of its neighbours.
        conn.execute("UPDATE listings SET posted_at = ? WHERE id = 'demo008'", (now - 200 * day,))
        # Every other ad has the one level `store.upsert_listings` writes at
        # first sight: a price that never moved.
        levels = [(lid, *level) for lid, history in moved.items() for level in history]
        levels += [(r["id"], r["first_seen_at"], r["price"], r["removed_at"] or now)
                   for r in rows if r["id"] not in moved]
        conn.executemany(
            "INSERT INTO price_history (listing_id, observed_at, price, last_observed_at) "
            "VALUES (?, ?, ?, ?)", levels)
    return len(rows)


# What the site last read (arpent/coverage.py): two towns whole, days ago and with a
# page since; Paris and Nancy only by their newest ads, so the « Suivi des annonces »
# shows both verdicts; Bordeaux, which has no ad, the third.
READINGS = [("La Ciotat", 3, True), ("Boulogne-Billancourt", 6, True),
            ("Nancy", 0, False), ("Paris", 0, False)]


def build_readings(path: Path, now: int) -> None:
    for city, days, whole in READINGS:
        for kind, ads in (("for_sale", 12), ("for_rent", 12 if city == "La Ciotat" else 4)):
            store.sweep_record(
                site="leboncoin", kind=kind, area_kind="city", area_value=city.lower(), scope="{}",
                total=ads if whole else 180, scanned=ads if whole else 35, complete=whole,
                swept_at=now - days * 86400 - 3600, path=path)


def build(directory: Path, now: int | None = None) -> tuple[Path, Path]:
    """Writes `dvf.duckdb` and `listings.db` under `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    dvf, listings = directory / "dvf.duckdb", directory / "listings.db"
    build_dvf(dvf)
    now = now or int(time.time())
    build_listings(listings, now)
    build_readings(listings, now)
    # The distances, as `python -m arpent.proximity` fills them in production.
    from arpent import proximity

    proximity.backfill(listings, ref=proximity.load(str(dvf)))
    # The sales, inserted above without being read: in no median until they are.
    store.read_sales(path=listings)
    # The words of the ads, as the worker indexes them: the keyword searches of
    # the demo and of the E2E suite read the index, like those of the site.
    store.index_words(path=listings)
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


def local_places(categories: dict[str, int], lat: float, lng: float) -> dict:
    """`environs.local_places` without the reference tables: each place due
    north of the point, the same around every ad."""
    from arpent.geo import POI

    return {
        cat: [POI(name=name, lat=lat + d / 111_320, lng=lng, distance_m=d)
              for name, d in PLACES.get(cat, []) if d <= radius]
        for cat, radius in categories.items()
    }


async def places(categories: dict[str, int], lat: float, lng: float, **_opts: object) -> dict:
    """`geo.pois_many` without Overpass: the same places as `local_places`."""
    return local_places(categories, lat, lng)


def _cell(lat: float, lng: float) -> tuple[tuple, int, int] | None:
    """The demo town and grid cell nearest a point (a click anywhere in town
    lands on a parcel of the grid), or None away from every town."""
    for town in TOWNS:
        if abs(lat - town[4]) < 0.05 and abs(lng - town[5]) < 0.05:
            i = min(9, max(0, round((lat - town[4]) / STEP_LAT) + 5))
            j = min(9, max(0, round((lng - town[5]) / STEP_LNG) + 5))
            return town, i, j
    return None


def patch_open_data(patch: Any) -> None:
    """Answers, made up but stable, for the open sources behind the map's
    panels: the cadastre and the PLU (API Carto), RNB, BDNB, ADEME's DPE and
    OpenStreetMap's doctors. Only the attributes the map tools look up are
    replaced; the dossier and the MCP tools are left as they are."""
    from arpent import buildings, geo, opendata, parcel

    async def parcel_at(lat: float, lng: float) -> dict | None:
        found = _cell(lat, lng)
        if found is None:
            return None
        (name, insee, *_), i, j = found
        idu = parcel_of(insee, i, j)
        return {"idu": idu, "code_insee": insee, "commune": name, "section": idu[8:10],
                "numero": idu[10:], "contenance_m2": 480.0}

    async def zoning_at(lat: float, lng: float, insee: str | None = None) -> dict:
        return {"document": "PLU", "zone": "UB", "zone_type": "U",
                "label_long": "Zone urbaine mixte"}

    async def rnb_closest(lat: float, lng: float, radius_m: int = 25) -> dict | None:
        found = _cell(lat, lng)
        if found is None:
            return None
        (name, insee, zipcode, *_), i, j = found
        number = i * 10 + j + 1
        return {"rnb_id": f"DEMO{insee}{number:03d}", "status": "constructed", "distance_m": 3.0,
                "addresses": [{"ban_id": f"{insee}_demo_{number:05d}",
                               "label": f"{number} Rue Démo, {zipcode} {name}",
                               "insee": insee}],
                "bdnb_ids": [f"bdnb-bc-demo-{insee}-{number}"]}

    async def bdnb_building(*, rnb_id: str | None = None,
                            bdnb_ids: list[str] | None = None) -> dict | None:
        return {"batiment_groupe_id": "bdnb-bg-demo", "logements": 8, "niveaux": 4,
                "annee_construction": 1965, "periode": buildings.construction_period(1965),
                "usage": "Résidentiel collectif", "parcelles": []}

    def dwelling(floor: int, label: str, surface: float, kwh: float, energy: str,
                 date: str) -> dict:
        return {"numero_dpe": f"demo-{floor}-{surface:.0f}", "etiquette_dpe": label,
                "etiquette_ges": "B", "surface": surface, "conso_kwh_m2": kwh,
                "energie": energy, "date": date, "etage": floor, "complement": None,
                "type_batiment": "appartement", "adresse": None, "identifiant_ban": None}

    async def dpe_at_address(*, ban_ids: list[str] | None = None, lat: float | None = None,
                             lng: float | None = None, radius_m: int = 20,
                             limit: int = 300) -> list[dict]:
        return [dwelling(0, "D", 25, 277, "Électricité", "2025-08-12"),
                dwelling(0, "C", 48, 160, "Gaz naturel", "2024-03-02"),
                dwelling(2, "F", 62, 380, "Fioul domestique", "2023-11-20")]

    async def dpe_distribution(*, code_insee: str | None = None,
                               bbox: tuple | None = None) -> dict:
        counts = ({"A": 1, "B": 3, "C": 10, "D": 12, "E": 8, "F": 4, "G": 2} if bbox
                  else {"A": 2, "B": 5, "C": 18, "D": 30, "E": 25, "F": 12, "G": 8})
        total = sum(counts.values())
        return {"counts": counts, "total": total,
                "passoires_pct": round(100 * (counts["F"] + counts["G"]) / total, 1)}

    async def pois(category: str, lat: float, lng: float, radius_m: int,
                   limit: int = 100) -> list[dict]:
        return [{"name": f"Cabinet {k + 1}"} for k in range(radius_m // 150)][:limit]

    patch.setattr(parcel, "parcel_at", parcel_at)
    patch.setattr(parcel, "zoning_at", zoning_at)
    patch.setattr(buildings, "rnb_closest", rnb_closest)
    patch.setattr(buildings, "bdnb_building", bdnb_building)
    patch.setattr(opendata, "dpe_at_address", dpe_at_address)
    patch.setattr(opendata, "dpe_distribution", dpe_distribution)
    patch.setattr(geo, "pois", pois)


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
