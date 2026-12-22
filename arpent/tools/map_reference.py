"""The estimated rent of every commune (« Carte des loyers », `rents.py`), for
the map of rents: our ads cover a few towns, this covers the country.

What is read is the segment of all flats: the asking rent of a 52 m² flat,
charges included, let unfurnished. For the furnished side the whole map is
raised by the one national premium, so that two towns stay comparable.

An average over several communes (a département, the visible area) weighs each
by the rental ads the reference saw in it (`n_obs_commune`), at least 1: a
measure of its rental stock, and one that exists everywhere, where the DVF
sales would leave Alsace-Moselle and Mayotte with a village equal to a city.

Paris, Lyon and Marseille are published by arrondissement. Our ads carry the
city's own code: it is answered with the mean of the arrondissements, the
figure `rent_estimate` gives.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Optional

from .. import rents
from ..duck import query

SEGMENT = "apartment"

# (city code, prefix of its arrondissements), as a constant table.
_CITIES = "(VALUES " + ", ".join(
    f"('{code}', '{prefix}')" for code, prefix in rents.ARRONDISSEMENTS.items()) + ") AS city(code, prefix)"

_PUBLISHED = f"""
SELECT code_commune AS code, any_value(commune) AS name, avg(rent_ppsqm) AS ppsqm,
       greatest(coalesce(max(n_obs_commune), 0), 1) AS weight, max(year) AS year
FROM ref_rents
WHERE segment = '{SEGMENT}' AND rent_ppsqm IS NOT NULL
GROUP BY code_commune
"""  # nosec B608 — a constant

_REFERENCES = f"""
SELECT * FROM ({_PUBLISHED})
UNION ALL
SELECT city.code, NULL, round(avg(ppsqm), 2), sum(weight), max(year)
FROM ({_PUBLISHED}) AS p JOIN {_CITIES} ON starts_with(p.code, city.prefix)
GROUP BY city.code
"""  # nosec B608 — constants

# Every commune with a sales cell in the box, placed at the middle of its
# sales, plus those named in the last parameter (the ads').
_SOLD = """
SELECT code_commune AS code, sum(n * lat) / sum(n) AS lat, sum(n * lng) / sum(n) AS lng
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
GROUP BY code_commune
"""
_NOTHING_SOLD = "SELECT NULL::VARCHAR AS code, NULL::DOUBLE AS lat, NULL::DOUBLE AS lng WHERE false"
_AREAS = f"""
WITH sold AS ({{sold}})
SELECT r.code, r.name, r.ppsqm, r.weight, r.year, sold.lat, sold.lng
FROM ({_REFERENCES}) AS r LEFT JOIN sold ON sold.code = r.code
WHERE sold.code IS NOT NULL OR r.code IN (SELECT unnest(?::VARCHAR[]))
"""  # nosec B608 — constants, every value bound

_DEPARTMENTS = f"""
SELECT CASE WHEN code LIKE '97%' THEN substr(code, 1, 3) ELSE substr(code, 1, 2) END AS code,
       sum(weight * ppsqm) / sum(weight) AS ppsqm, sum(weight) AS weight, max(year) AS year
FROM ({_PUBLISHED})
GROUP BY 1
"""  # nosec B608 — constants

# The sales cells of the box in a commune the reference knows, for the map to
# colour where there is no ad. Same columns when there is nothing to read.
_SOLD_CELLS = f"""
SELECT cell, code_commune AS code, n
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
  AND code_commune IN (SELECT code FROM ({_REFERENCES}))
"""  # nosec B608 — constants, every value bound
_NO_CELLS = "SELECT NULL::UBIGINT AS cell, NULL::VARCHAR AS code, 0 AS n WHERE false"

# An ad filed under the city, in a cell whose sales name the arrondissement.
ARRONDISSEMENT_OF_CITY = (
    f"EXISTS (SELECT 1 FROM {_CITIES} WHERE city.code = ads.code "  # nosec B608 — constants
    "AND starts_with(sold.code, city.prefix))")


def _built(*tables: str) -> bool:
    """Whether the DVF file holds these tables: each comes from a build step
    that an older or a partial file may lack."""
    # equivalent mutant: SQL keywords and column names are case-insensitive
    rows = query("SELECT DISTINCT table_name FROM duckdb_tables() "
                 # equivalent mutant: SQL keywords and column names are case-insensitive
                 "WHERE table_name IN (SELECT unnest(?))", (list(tables),))
    return len(rows) == len(tables)


def sold_cells(box: tuple[float, float, float, float]) -> tuple[str, tuple[float, ...]]:
    """The SQL of the reference's cells in `box`, and its parameters."""
    return (_SOLD_CELLS, box) if _built("ref_rents", "dvf_h3") else (_NO_CELLS, ())


def areas(box: tuple[float, float, float, float], codes: Iterable[str]) -> dict[str, dict]:
    """The reference of the communes sold in `box` and of `codes`, by code."""
    if not _built("ref_rents"):
        return {}
    sold, params = (_SOLD, box) if _built("dvf_h3") else (_NOTHING_SOLD, ())
    return {r["code"]: r for r in query(_AREAS.format(sold=sold), (*params, list(codes)))}


def departments() -> dict[str, dict]:
    """The reference of every département, by code."""
    return {r["code"]: r for r in query(_DEPARTMENTS)} if _built("ref_rents") else {}


def asked(ppsqm: float, furnished: Optional[bool]) -> float:
    """The €/m² shown for the side asked: the model's, or raised for a furnished let."""
    return round(ppsqm * (1 + rents.NATIONAL_PREMIUM_PCT / 100) if furnished else ppsqm, 2)


def mean(found: dict[str, dict], furnished: Optional[bool]) -> Optional[float]:
    """The weighted mean over `found`, a city not counted beside its own arrondissements."""
    twice = {city for city, prefix in rents.ARRONDISSEMENTS.items()
             if any(code.startswith(prefix) for code in found)}
    counted = [r for code, r in found.items() if code not in twice]
    weight = sum(r["weight"] for r in counted)
    if not weight:
        return None
    return asked(sum(r["weight"] * r["ppsqm"] for r in counted) / weight, furnished)


def describe(found: dict[str, dict], furnished: Optional[bool]) -> Optional[dict[str, Any]]:
    """What the estimated rents shown are, or None when there is none."""
    if not found:
        return None
    return {"source": rents.SOURCE,
            "year": max((r["year"] for r in found.values() if r["year"] is not None), default=None),
            "surface": rents.TYPICAL_SURFACE[SEGMENT], "furnished": bool(furnished),
            "premium_pct": rents.NATIONAL_PREMIUM_PCT if furnished else None}


def caveats(reference: dict[str, Any]) -> list[str]:
    """The same, in words."""
    edition = f" {reference['year']}" if reference["year"] else ""
    state = (f"pour un logement meublé : le loyer non meublé augmenté de {reference['premium_pct']:g} %, "
             "un écart moyen en France, pas mesuré dans chaque commune"
             if reference["furnished"] else "pour un logement non meublé")
    return [f"loyers estimés par un modèle (Carte des loyers{edition}), charges comprises, pour un "
            f"appartement type de {reference['surface']:g} m²",
            f"loyers estimés {state}",
            "le loyer médian de nos annonces peut s'en écarter : autres surfaces, autres types de "
            "biens, charges parfois à part"]
