"""Stations and schools around Nancy, in the shape of the two real exports.

`SCHOOLS_CSV` is the « Annuaire de l'éducation » CSV (`;`, header first, a
byte-order mark), `STATIONS` the SNCF « Gares de voyageurs » GeoJSON, both cut
down to the rows the tests need and each with the traps the builder must
dodge: a closed school, one without coordinates, an école with no level, keys
in another casing. Nothing reaches the network.

Distances are laid out from `ORIGIN` (the explorer's test ads sit there), due
north or due east, so each expected figure is known to the metre.
"""
from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = (48.693, 6.183)
M_PER_DEG_LAT = 111_320.0


def _load(name: str) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_pois = _load("build_pois")


def north(metres: float, origin: tuple[float, float] = ORIGIN) -> tuple[float, float]:
    return origin[0] + metres / M_PER_DEG_LAT, origin[1]


def east(metres: float, origin: tuple[float, float] = ORIGIN) -> tuple[float, float]:
    k = M_PER_DEG_LAT * math.cos(math.radians(origin[0]))
    return origin[0], origin[1] + metres / k


HEADER = ("identifiant_de_l_etablissement;nom_etablissement;type_etablissement;"
          "statut_public_prive;code_commune;nom_commune;ecole_maternelle;ecole_elementaire;"
          "code_nature;etat;latitude;longitude")


def _school(uai: str, name: str, kind: str, status: str, mat: str, elem: str,
            point: tuple[float, float] | None, etat: str = "OUVERT") -> str:
    lat, lng = (f"{point[0]:.7f}", f"{point[1]:.7f}") if point else ("", "")
    return f"{uai};{name};{kind};{status};54395;Nancy;{mat};{elem};151;{etat};{lat};{lng}"


# metres from ORIGIN, for the expected distances below.
PRIMARY_M = 300        # maternelle + élémentaire, one row each
MATERNELLE_ONLY_M = 200
COLLEGE_M = 900
LYCEE_M = 1800
STATION_M = 650

SCHOOLS_CSV = "﻿" + "\n".join([
    HEADER,
    _school("0540001A", "École primaire Jules Ferry", "Ecole", "Public", "1", "1", north(PRIMARY_M)),
    _school("0540002B", "École maternelle Les Tilleuls", "Ecole", "Privé", "1", "0",
            east(MATERNELLE_ONLY_M)),
    _school("0540003C", "Collège Jacques Callot", "Collège", "Public", "", "", north(COLLEGE_M)),
    _school("0540004D", "Lycée Henri Poincaré", "Lycée", "Public", "", "", east(LYCEE_M)),
    # Closed: never a reference, however close.
    _school("0540005E", "École fermée", "Ecole", "Public", "1", "1", north(50), etat="FERME"),
    # No coordinates: dropped (351 such rows in the real export).
    _school("0540006F", "École sans adresse", "Ecole", "Public", "1", "1", None),
    # An école with neither level (special-needs): no level to ask for.
    _school("0540007G", "École spécialisée", "Ecole", "Public", "0", "0", north(100)),
    # Far away, for the 25 km bound: Strasbourg.
    _school("0670001H", "Lycée de Strasbourg", "Lycée", "Public", "", "", (48.58, 7.75)),
]) + "\n"

SCHOOL_ROWS = 6  # two for the primary school, one each for the next three, Strasbourg

STATIONS: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [east(STATION_M)[1], east(STATION_M)[0]]},
         "properties": {"Nom_Gare": "Nancy-Ville", "Code commune": "54395",
                        "Segment(s) DRG": "a", "Code_UIC": "87141002"}},
        # Lower-case keys, the API's field names: the same columns.
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [6.2, 48.75]},
         "properties": {"nom_gare": "Pompey", "code_commune": "54430",
                        "segment_drg": "c"}},
        # No geometry, but the position field: still a station.
        {"type": "Feature", "geometry": None,
         "properties": {"nom_gare": "Frouard", "code_commune": "54215",
                        "position_geographique": {"lat": 48.76, "lon": 6.13}}},
        # No name, or no point at all: skipped.
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [6.1, 48.7]},
         "properties": {"code_commune": "54000"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]},
         "properties": {"nom_gare": "Nulle part"}},
    ],
}
STATION_ROWS = 3


def stations_bytes() -> bytes:
    return json.dumps(STATIONS).encode()


def write_reference(dvf_path: Path) -> None:
    """Both tables into the DVF file, through the builder itself."""
    import duckdb

    con = duckdb.connect(str(dvf_path))
    try:
        build_pois.write_schools(con, build_pois._schools_from(SCHOOLS_CSV.encode()), "test")
        build_pois.write_stations(con, build_pois._stations_from(stations_bytes()), "test")
    finally:
        con.close()
