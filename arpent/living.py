"""What living in a commune is like: safety, hospitals, shops, leisure, trains.

Reads the tables `docker/dvf/build_living.py` writes in the DVF file (its
docstring says where each figure comes from and how the score is made), for the
map's commune panel, « Zones comparables » and the `dossier` tool.

No official ranking of the well-being of every commune exists: `score` and
`rank` are Arpent's, among the communes of the same size, and `caveats` says
so with every answer; `safety` and `mafrance` carry their own. A commune under 2 000 inhabitants has its figures and no
rank (`unranked` says why).

`mafrance` holds the two rankings of mafrance.app (`docker/dvf/build_mafrance.py`)
as that site scores them, ranked among the same communes; `score` reads none of
them, and a file without them only lacks this block.

Read-only and offline.
"""
from __future__ import annotations

from typing import Any, Optional

import duckdb

from . import geo
from .duck import query

SIZE_CLASSES = {
    "2000": "communes de 2 000 à 5 000 habitants",
    "5000": "communes de 5 000 à 10 000 habitants",
    "10000": "communes de 10 000 à 20 000 habitants",
    "20000": "communes de 20 000 à 50 000 habitants",
    "50000": "communes de 50 000 à 100 000 habitants",
    "100000": "communes de plus de 100 000 habitants",
    "arrondissement": "arrondissements de Paris, Lyon et Marseille",
}
CRITERIA = (("safety", "Sécurité"), ("health", "Santé"), ("shops", "Commerces et restaurants"),
            ("leisure", "Sport, culture et loisirs"), ("station", "Gare"))
_DWELLINGS, _PEOPLE = "pour 1 000 logements", "pour 1 000 habitants"
INDICATORS = (("burglary", "Cambriolages de logement", _DWELLINGS),
              ("violence", "Violences physiques hors famille", _PEOPLE),
              ("theft", "Vols sans violence", _PEOPLE),
              ("damage", "Dégradations volontaires", _PEOPLE))

UNRANKED = ("moins de 2 000 habitants : presque aucun chiffre de délinquance n'y est publié, "
            "un classement n'aurait pas de sens")
UNRANKED_DATA = "il manque un des cinq critères pour classer cette commune"
SCORE_CAVEAT = (
    "classement calculé par Arpent, pas un classement officiel : cinq critères de même poids "
    "(sécurité, santé, commerces, loisirs, gare), chacun noté de 0 à 100 parmi les communes de "
    "même taille")
EQUIPMENT_CAVEAT = (
    "les équipements sont comptés dans la commune seule : une banlieue qui profite de la ville "
    "voisine est sous-estimée. L'air, le bruit et les espaces verts ne sont pas mesurés")
SAFETY_CAVEAT = (
    "faits enregistrés par la police et la gendarmerie, là où ils ont eu lieu, rapportés aux "
    "habitants : une ville touristique ou commerçante paraît moins sûre qu'elle ne l'est pour "
    "eux")
MAFRANCE_URL = "https://mafrance.app/classements"
# Named so that the 1st place reads as the best one.
MAFRANCE = (("safety", "Sécurité"), ("environment", "Environnement"))
MAFRANCE_CAVEAT = (
    "mafrance.app est un site indépendant, avec sa propre méthode : son score monte avec "
    "l'insécurité ou avec les atteintes à l'environnement (surtout les sols construits), le 1er "
    "rang est donc le meilleur. Le score d'Arpent n'en tient pas compte")

# The tables are missing: a DVF file built before build_living.py.
MISSING = "données de cadre de vie non construites (docker/dvf/build_living.py)"


def commune(insee: str, lat: Optional[float] = None,
            lng: Optional[float] = None) -> Optional[dict[str, Any]]:
    """The commune's figures beside those of the communes of its size, or None
    when it is unknown. The hospitals are the nearest to `lat`, `lng` (a
    section, a listing), else to the middle of the commune.

    Raises RuntimeError when the file has no such tables."""
    try:
        # equivalent mutant: SQL keywords and column names are case-insensitive
        rows = query("SELECT * FROM ref_living WHERE code_commune = ?", (insee,))
        # equivalent mutant: SQL keywords and column names are case-insensitive
        years = query("SELECT from_year, to_year FROM ref_living_meta WHERE source = 'ssmsi'")
    except duckdb.CatalogException as exc:
        raise RuntimeError(MISSING) from exc
    if not rows:
        return None
    row = rows[0]
    peers = _peers(row["size_class"])
    if lat is None or lng is None:
        lat, lng = row["lat"], row["lng"]
    estimated = [label for key, label, _ in INDICATORS
                 if row[key] is not None and not row[f"{key}_published"]]
    ranked = row["score"] is not None
    return {
        "code_commune": row["code_commune"],
        "population": row["population"],
        "peers": SIZE_CLASSES.get(row["size_class"]),
        "score": row["score"],
        "rank": row["rank"],
        "rank_of": row["rank_of"],
        "unranked": None if ranked else UNRANKED if row["size_class"] is None else UNRANKED_DATA,
        "criteria": [{"key": key, "label": label, "score": row[f"score_{key}"]}
                     for key, label in CRITERIA] if ranked else [],
        "safety": {
            "from_year": years[0]["from_year"], "to_year": years[0]["to_year"],
            "indicators": [{"key": key, "label": label, "unit": unit, "rate": row[key],
                            "published": row[f"{key}_published"], "peers_rate": peers.get(key)}
                           for key, label, unit in INDICATORS],
            "caveats": [SAFETY_CAVEAT, *([_estimated_caveat(estimated)] if estimated else [])],
        },
        "health": {
            "emergency": _nearest("emergency", lat, lng),
            "maternity": _nearest("maternity", lat, lng),
            "doctors_10k": row["doctors_10k"], "peers_doctors_10k": peers.get("doctors_10k"),
        },
        "mafrance": _mafrance(insee, row["size_class"]),
        "caveats": [SCORE_CAVEAT, EQUIPMENT_CAVEAT] if ranked else [],
    }


def _estimated_caveat(labels: list[str]) -> str:
    names = ", ".join(label[:1].lower() + label[1:] for label in labels)
    return (f"non publié pour cette commune ({names}) : trop peu de faits. Le chiffre est la "
            "moyenne des communes non publiées du département")


def _peers(size_class: Optional[str]) -> dict[str, Any]:
    """The medians of the communes of one size; nothing for the smallest."""
    if size_class is None:
        return {}
    columns = [*(key for key, _, _ in INDICATORS), "doctors_10k"]
    medians = ", ".join(f"round(median({c}), 1) AS {c}" for c in columns)
    # B608: this module's column names, the class is bound.
    return query(f"SELECT {medians} FROM ref_living WHERE size_class = ?",  # nosec B608
                 (size_class,))[0]


def _mafrance(insee: str, size_class: Optional[str]) -> Optional[dict[str, Any]]:
    """The two rankings of mafrance.app among the communes of the same size, the
    lowest score first; None for a commune too small for one, or unknown there."""
    if size_class is None:
        return None
    try:
        rows = query("""
            WITH peers AS (
                SELECT code_commune, m.safety, m.environment,
                       rank() OVER (ORDER BY m.safety) AS safety_rank,
                       rank() OVER (ORDER BY m.environment) AS environment_rank,
                       count(*) OVER () AS rank_of
                FROM ref_mafrance m JOIN ref_living l USING (code_commune)
                WHERE l.size_class = ?)
            SELECT p.*, strftime(built_at, '%Y-%m-%d') AS fetched_on
            FROM peers p, ref_mafrance_meta WHERE code_commune = ?
        """, (size_class, insee))
    except duckdb.CatalogException:
        return None
    if not rows:
        return None
    row = rows[0]
    return {"source": "mafrance.app", "url": MAFRANCE_URL, "fetched_on": row["fetched_on"],
            "rankings": [{"key": key, "label": label, "score": row[key],
                          "rank": row[f"{key}_rank"], "rank_of": row["rank_of"]}
                         for key, label in MAFRANCE],
            "caveats": [MAFRANCE_CAVEAT]}


def _nearest(kind: str, lat: Optional[float], lng: Optional[float]) -> Optional[dict[str, Any]]:
    """The closest hospital of a kind, and how far in a straight line."""
    if lat is None or lng is None:
        return None
    rows = query("""
        SELECT name, lat, lng FROM ref_hospitals WHERE kind = ?
        ORDER BY pow(lat - ?, 2) + pow((lng - ?) * cos(radians(?)), 2), name LIMIT 1
    """, (kind, lat, lng, lat))
    if not rows:
        return None
    km = geo.haversine_m(lat, lng, rows[0]["lat"], rows[0]["lng"]) / 1000
    return {"name": rows[0]["name"], "distance_km": round(km, 1)}
