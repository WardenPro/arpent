"""The rent a commune asks, when no rental of ours was cached there.

The listings cache only holds rentals for the departments actually swept: in
Mulhouse, Saint-Étienne or Bourg-en-Bresse it holds none, so `rental_yield`
answered n = 0 and no cash-flow could be computed for an ad that gave no rent.
The « Carte des loyers » of ANIL and the housing ministry (built into the DVF
file by `docker/dvf/build_rents.py`) predicts an asking rent in €/m² for every
commune of France, flats and houses apart, from the ads of leboncoin and
SeLoger. This module reads it.

What the figure is, said with every answer (`caveats`):

* an **asking** rent, **charges included**, for an **unfurnished** let — not
  a signed lease, not the « hors charges » rent `rental_cashflow` expects, and
  not what the same flat would fetch furnished;
* a **model**: the €/m² of a dwelling of reference (52 m² flat, 37 m² T1-T2,
  72 m² T3+, 92 m² house), with a 95 % prediction interval. A studio rents
  for more per m², a large house for less;
* predicted for the commune itself (`scope = "commune"`) or, where it had too
  few ads, for a group of neighbouring communes (`"maille"`) or for its
  intercommunality (`"epci"`).

Read-only and offline: one indexed lookup in the local DuckDB file.
"""
from __future__ import annotations

import logging
import unicodedata
from typing import Any, Optional

log = logging.getLogger(__name__)

SOURCE = ("Carte des loyers (ANIL / ministère du Logement), "
          "loyers d'annonce leboncoin et SeLoger")

SEGMENT_LABELS = {
    "apartment": "appartements",
    "apartment_12": "appartements T1-T2",
    "apartment_3": "appartements T3 et plus",
    "house": "maisons",
}

# Below this adjusted R², the model explains less than half of what rents do
# in the commune's area: the figure is an order of magnitude.
WEAK_R2 = 0.5
# Fewer ads than this behind a commune-level prediction: thin.
THIN_OBS = 30

# The dwelling of reference of each segment, per the dataset's methodology
# note: its €/m² is what the model predicts. Scaled linearly, a far smaller or
# larger dwelling drifts from what it would really ask.
TYPICAL_SURFACE = {"apartment": 52.0, "apartment_12": 37.0, "apartment_3": 72.0,
                   "house": 92.0}

# Paris, Lyon and Marseille are published by arrondissement: the commune's own
# code (what a geocoder gives) is answered with the mean of its arrondissements.
ARRONDISSEMENTS = {"75056": "751", "69123": "6938", "13055": "132"}
_CITY_NAMES = {"75056": "Paris", "69123": "Lyon", "13055": "Marseille"}


def segment_for(property_type: Optional[str], rooms: Optional[int] = None) -> str:
    """The segment a dwelling is priced against: a house is a house; a flat is
    a T1-T2 or a T3+ when its rooms are known, any flat otherwise."""
    if property_type == "house":
        return "house"
    if rooms is not None and rooms > 0:
        return "apartment_12" if rooms <= 2 else "apartment_3"
    return "apartment"


def _fold(name: str) -> str:
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(s.replace("-", " ").replace("'", " ").split())


def _available(con: Any) -> bool:
    return bool(con.execute(
        "SELECT 1 FROM duckdb_tables() WHERE table_name = 'ref_rents'").fetchall())


def _connect() -> Any:
    from .opendata import _open_duckdb

    return _open_duckdb()


def resolve(city: str, department: Optional[str] = None) -> list[dict]:
    """The communes of the reference named `city` (accents, case and hyphens
    ignored), at most ten. Several means the name is ambiguous."""
    for code, name in _CITY_NAMES.items():
        if _fold(city) == _fold(name):
            return [{"insee": code, "commune": name, "department": code[:2]}]
    con = _connect()
    try:
        if not _available(con):
            return []
        rows = con.execute(
            """SELECT DISTINCT code_commune, commune, departement FROM ref_rents
               WHERE replace(replace(lower(strip_accents(commune)), '-', ' '), '''', ' ') = ?
                 AND (? IS NULL OR departement = ?)
               ORDER BY code_commune LIMIT 10""",
            [_fold(city), department, department]).fetchall()
    finally:
        con.close()
    return [{"insee": c, "commune": n, "department": d} for c, n, d in rows]


def _row(con: Any, insee: str, segment: str) -> Optional[dict]:
    if insee in ARRONDISSEMENTS:
        return _city_row(con, insee, segment)
    cur = con.execute(
        """SELECT code_commune, commune, departement, segment, rent_ppsqm, low_ppsqm,
                  high_ppsqm, scope, n_obs_commune, n_obs_maille, r2_adj, year
           FROM ref_rents WHERE code_commune = ? AND segment = ? LIMIT 1""",
        [insee, segment])
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def _city_row(con: Any, insee: str, segment: str) -> Optional[dict]:
    """The mean of the arrondissements of Paris, Lyon or Marseille."""
    cur = con.execute(
        """SELECT count(*) AS n, avg(rent_ppsqm) AS rent_ppsqm, avg(low_ppsqm) AS low_ppsqm,
                  avg(high_ppsqm) AS high_ppsqm, sum(n_obs_commune) AS n_obs_commune,
                  min(r2_adj) AS r2_adj, max(year) AS year, any_value(departement) AS dep
           FROM ref_rents WHERE segment = ? AND code_commune LIKE ? || '%'
             AND length(code_commune) = 5""",
        [segment, ARRONDISSEMENTS[insee]])
    n, rent, low, high, obs, r2, year, dep = cur.fetchone()
    if not n:
        return None
    return {"code_commune": insee, "commune": _CITY_NAMES[insee], "departement": dep, "segment": segment,
            "rent_ppsqm": round(rent, 2), "low_ppsqm": round(low, 2) if low else None,
            "high_ppsqm": round(high, 2) if high else None,
            "scope": f"moyenne de {n} arrondissements", "n_obs_commune": int(obs or 0),
            "n_obs_maille": None, "r2_adj": r2, "year": year}


def reference(insee: str, property_type: Optional[str] = None,
              rooms: Optional[int] = None, surface: Optional[float] = None) -> Optional[dict]:
    """The commune's reference rent, and the monthly rent for `surface`.

    None when the reference is not built in this DVF file, or does not know
    the commune. A T1-T2 / T3+ the reference lacks falls back to all flats,
    and says so.
    """
    insee = insee.strip().upper()
    asked = segment_for(property_type, rooms)
    con = _connect()
    try:
        if not _available(con):
            return None
        row = _row(con, insee, asked)
        if row is None and asked.startswith("apartment_"):
            row = _row(con, insee, "apartment")
    finally:
        con.close()
    if row is None:
        return None
    return _shape(row, asked, surface)


def _shape(row: dict, asked: str, surface: Optional[float]) -> dict:
    segment = row["segment"]
    rent, low, high = row["rent_ppsqm"], row["low_ppsqm"], row["high_ppsqm"]
    caveats = [
        "loyer d'annonce CHARGES COMPRISES : pour rental_cashflow (loyer hors charges), "
        "retire les charges récupérables, ou compte les charges de copropriété entières "
        "dans co_ownership_annual",
        "location VIDE (non meublée) : un meublé se loue plus cher, ce chiffre ne le dit pas",
        "modèle statistique sur les annonces, pas un bail signé : les loyers signés "
        "sont en général un peu plus bas",
    ]
    if asked != segment:
        caveats.append(f"pas d'indicateur « {SEGMENT_LABELS[asked]} » pour cette commune : "
                       f"chiffre de tous les appartements")
    if row["scope"] == "maille":
        caveats.append("trop peu d'annonces dans la commune : loyer prédit pour un groupe "
                       "de communes voisines (maille)")
    elif row["scope"] == "epci":
        caveats.append("trop peu d'annonces dans la commune : loyer prédit pour "
                       "l'intercommunalité entière (EPCI)")
    elif str(row["scope"] or "").startswith("moyenne"):
        caveats.append(f"ville publiée par arrondissement : {row['scope']}, l'écart entre "
                       "arrondissements est large — passe le code de l'arrondissement")
    elif row["n_obs_commune"] is not None and row["n_obs_commune"] < THIN_OBS:
        caveats.append(f"seulement {row['n_obs_commune']} annonce(s) dans la commune")
    if row["r2_adj"] is not None and row["r2_adj"] < WEAK_R2:
        caveats.append(f"modèle peu explicatif ici (R² ajusté {row['r2_adj']:.2f}) : "
                       "ordre de grandeur seulement")

    out: dict[str, Any] = {
        "source": SOURCE,
        "year": row["year"],
        "insee": row["code_commune"],
        "commune": row["commune"],
        "segment": segment,
        "segment_label": SEGMENT_LABELS.get(segment, segment),
        "charges": "comprises",
        "rent_ppsqm": rent,
        "reference_surface": TYPICAL_SURFACE.get(segment),
        "interval_ppsqm": [low, high] if low is not None and high is not None else None,
        "scope": row["scope"],
        "n_obs_commune": row["n_obs_commune"],
        "n_obs_maille": row["n_obs_maille"],
        "r2_adj": row["r2_adj"],
    }
    if surface is not None and surface > 0:
        out["estimate"] = {
            "surface": round(float(surface), 1),
            "rent_monthly": round(rent * surface),
            "low": round(low * surface) if low is not None else None,
            "high": round(high * surface) if high is not None else None,
        }
        typical = TYPICAL_SURFACE[segment]
        if surface < typical * 0.6:
            caveats.append(f"{surface:g} m² est bien plus petit que le logement type du modèle "
                           f"(~{typical:g} m²) : le loyer réel au m² est sans doute plus haut")
        elif surface > typical * 1.6:
            caveats.append(f"{surface:g} m² est bien plus grand que le logement type du modèle "
                           f"(~{typical:g} m²) : le loyer réel au m² est sans doute plus bas")
    out["caveats"] = caveats
    return out


def estimate(*, insee: Optional[str] = None, city: Optional[str] = None,
             department: Optional[str] = None, property_type: Optional[str] = None,
             rooms: Optional[int] = None, surface: Optional[float] = None) -> dict:
    """`rent_estimate`: resolve the commune, then read its reference."""
    if property_type not in (None, "apartment", "house"):
        return {"error": "property_type : apartment ou house (la carte des loyers "
                         "ne couvre que les logements)"}
    if not insee:
        if not city:
            return {"error": "city or insee is required"}
        found = resolve(city, department)
        if not found:
            return {"error": f"commune inconnue de la carte des loyers : {city}",
                    "hint": "passe le code INSEE (geocode le donne), ou reconstruis la "
                            "référence : python docker/dvf/build_rents.py"}
        if len(found) > 1:
            return {"error": f"{len(found)} communes s'appellent {city} : précise insee "
                             f"ou department", "candidates": found}
        insee = found[0]["insee"]
    ref = reference(insee, property_type, rooms, surface)
    if ref is None:
        return {"error": f"pas de loyer de référence pour la commune {insee}",
                "hint": "la référence n'est peut-être pas construite dans ce fichier DVF : "
                        "python docker/dvf/build_rents.py <dvf.duckdb>"}
    return ref
