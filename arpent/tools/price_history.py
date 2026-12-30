"""Quarterly sale prices of a town, measured on DVF: the chat's price chart.

« Prix médian au m² des appartements, Bordeaux — ventes notariées DVF, T1 2022
à T2 2026 », with two views: the town against its département (« Ville ») and
its parts — arrondissements for Paris, Lyon and Marseille, else the
neighbouring towns with the most sales (« Secteurs »).

Every figure is read from the sales here, never from the model: the
assistant names a town (`ui_tools.present_price_chart`) and the site measures
it. Same population as the map (`web.data`): dwellings, single-lot sales,
inside the €/m² band. A quarter with fewer than `MIN_SALES` sales is a gap
(`None`), not a guess.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from .. import market
from ..commune_names import reference_names
from ..duck import query

MIN_SALES = 5
YEARS_BACK = 4          # default window: the four years before this one, then this one
MAX_SECTORS = 5         # categorical slots the chart validates (see ChartBlockView)
NEIGHBOUR_DEG = 0.15    # ~ 12-16 km around the town's centre of sales
TYPES = {
    "apartment": ("Appartement",),
    "house": ("Maison",),
    "all": ("Appartement", "Maison"),
}
TYPE_LABELS = {"apartment": "appartements", "house": "maisons", "all": "logements"}

_ARRONDISSEMENT = re.compile(r"\s+\d+(er|e|ème)?\s+arrondissement$", re.IGNORECASE)

# Every single-lot dwelling sale of the given communes, in the band. `where`
# and `types` are this module's own fragments (placeholders and the constant
# names of `TYPES`): every value the caller gives is a bound parameter.
_SALES_CTE = f"""
WITH sales AS (
    SELECT code_commune, date_mutation, price_per_sqm,
           count(*) OVER (PARTITION BY date_mutation, valeur_fonciere,
                code_commune, adresse_nom_voie, adresse_numero) AS lots
    FROM dvf
    WHERE {{where}}
      AND type_local IN ({{types}})
      AND price_per_sqm BETWEEN {market.PPSQM_MIN} AND {market.PPSQM_MAX}
      AND surface_reelle_bati > 0
      AND date_mutation >= ?
)
"""  # nosec B608

_RESOLVE_SQL = """
SELECT code_commune, count(*) AS n, avg(latitude) AS lat, avg(longitude) AS lng
FROM dvf
WHERE {where}
GROUP BY code_commune
ORDER BY n DESC, code_commune
"""


def _named(towns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each town under its name: that of all its sales (commune_names.py), read
    apart from the sales a query keeps, by the codes it found."""
    names = reference_names(t["code_commune"] for t in towns)
    return [{**t, "commune": names.get(t["code_commune"])} for t in towns]


def _types(property_type: str) -> tuple[str, str]:
    names = TYPES.get(property_type) or TYPES["apartment"]
    return ", ".join(f"'{n}'" for n in names), TYPE_LABELS.get(property_type, "appartements")


def resolve(commune: str) -> list[dict[str, Any]]:
    """The DVF communes a name stands for: one town, or every arrondissement
    of Paris, Lyon, Marseille. An INSEE code is taken as is."""
    name = commune.strip()
    if re.fullmatch(r"\d[0-9AB]\d{3}", name):
        # equivalent mutant: DuckDB identifiers are case-insensitive
        return _named(query(_RESOLVE_SQL.format(where="code_commune = ?"), (name,)))
    where = ("(lower(strip_accents(nom_commune)) = lower(strip_accents(?)) "
             "OR lower(strip_accents(nom_commune)) LIKE lower(strip_accents(?)) "
             "|| ' %arrondissement')")
    return _named(query(_RESOLVE_SQL.format(where=where), (name, name)))


def _department(code: str) -> str:
    return code[:3] if code.startswith("97") else code[:2]


def _quarters(where: str, params: tuple, types: str, since: dt.date,
              by_commune: bool = False) -> list[dict[str, Any]]:
    group = "code_commune, " if by_commune else ""
    return query(
        _SALES_CTE.format(where=where, types=types) + f"""
        SELECT {group}year(date_mutation) AS y, quarter(date_mutation) AS q,
               count(*) AS n, median(price_per_sqm) AS median
        FROM sales WHERE lots = 1
        GROUP BY ALL ORDER BY y, q""",  # nosec B608
        (*params, since),
    )


def _label(y: int, q: int) -> str:
    return f"T{q} {y}"


def _series(name: str, rows: list[dict[str, Any]], axis: list[tuple[int, int]]) -> dict[str, Any]:
    at = {(r["y"], r["q"]): r for r in rows}
    values: list[Optional[int]] = []
    counts: list[int] = []
    for key in axis:
        r = at.get(key)
        n = int(r["n"]) if r else 0
        counts.append(n)
        values.append(round(r["median"]) if r and n >= MIN_SALES else None)
    return {"name": name, "values": values, "n": counts}


def _neighbours(lat: float, lng: float, exclude: set[str]) -> list[dict[str, Any]]:
    rows = query(
        _RESOLVE_SQL.format(where="latitude BETWEEN ? AND ? AND longitude BETWEEN ? AND ?"),
        (lat - NEIGHBOUR_DEG, lat + NEIGHBOUR_DEG, lng - NEIGHBOUR_DEG, lng + NEIGHBOUR_DEG),
    )
    # Only the towns shown are named: a box holds many more.
    return _named([r for r in rows if r["code_commune"] not in exclude][:MAX_SECTORS])


def _sector_name(row: dict[str, Any]) -> str:
    name = str(row["commune"] or row["code_commune"])
    m = re.search(r"(\d+)(?:er|e|ème)?\s+arrondissement$", name, re.IGNORECASE)
    if m:
        n = int(m.group(1))
        return f"{n}{'er' if n == 1 else 'e'} arr."
    return name


def price_history(commune: str, property_type: str = "apartment",
                  since_year: Optional[int] = None,
                  today: Optional[dt.date] = None) -> Optional[dict[str, Any]]:
    """The chart block for a town, or None when DVF does not know it."""
    found = resolve(commune)
    if not found:
        return None
    today = today or dt.date.today()
    first_year = since_year if since_year and 2014 <= since_year <= today.year \
        else today.year - YEARS_BACK
    since = dt.date(first_year, 1, 1)
    types, label = _types(property_type)
    codes = [r["code_commune"] for r in found]
    split = len(codes) > 1
    town = _ARRONDISSEMENT.sub("", str(found[0]["commune"])) if split else str(found[0]["commune"])
    marks = ", ".join("?" * len(codes))
    city_rows = _quarters(f"code_commune IN ({marks})", tuple(codes), types, since)
    if not city_rows:
        return None
    dep = _department(codes[0])
    dep_rows = _quarters("starts_with(code_commune, ?)", (dep,), types, since)

    # Sectors: the town's own arrondissements, else the busiest towns around it.
    if split:
        sectors = found[:MAX_SECTORS]
        sectors_label = "Arrondissements"
    else:
        sectors = _neighbours(found[0]["lat"], found[0]["lng"], set(codes))
        sectors_label = "Communes voisines"
    sector_rows: list[dict[str, Any]] = []
    if sectors:
        sector_codes = [s["code_commune"] for s in sectors]
        sector_rows = _quarters(f"code_commune IN ({', '.join('?' * len(sector_codes))})",
                                tuple(sector_codes), types, since, by_commune=True)

    # The axis runs from the first to the last quarter the town has sales in.
    keys = [(r["y"], r["q"]) for r in city_rows]
    axis = _axis(min(keys), max(keys))
    city = _series(town, city_rows, axis)
    views = [{"label": "Ville", "series": [
        city, _series(f"Département {dep}", dep_rows, axis)]}]
    if sectors:
        parts = [_series(_sector_name(s), [r for r in sector_rows
                                            if r["code_commune"] == s["code_commune"]], axis)
                 for s in sectors]
        parts = [p for p in parts if any(v is not None for v in p["values"])]
        if parts:
            if not split:
                parts = [city, *parts][:MAX_SECTORS]
            views.append({"label": sectors_label, "series": parts})
    first, last = _label(*axis[0]), _label(*axis[-1])
    return {
        "type": "chart", "kind": "line",
        "title": f"Prix médian au m² des {label}, {town}",
        "subtitle": f"ventes notariées DVF (prix réels de transaction), {first} à {last}",
        "unit": "€/m²", "measure": "Prix médian au m², par trimestre",
        "x": [_label(y, q) for y, q in axis], "views": views,
        "source": "DVF",
        "sales": sum(int(r["n"]) for r in city_rows),
        "caveat": f"Trimestre vide : moins de {MIN_SALES} ventes.",
    }


def _axis(first: tuple[int, int], last: tuple[int, int]) -> list[tuple[int, int]]:
    out = []
    y, q = first
    while (y, q) <= last:
        out.append((y, q))
        y, q = (y + 1, 1) if q == 4 else (y, q + 1)
    return out
