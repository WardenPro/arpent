"""« Zones comparables » : two to four zones side by side, tab by tab.

A zone is a commune (INSEE code, « 33063 ») or a cadastral section
(« 33063000HT »). Every figure comes from a dataset we really hold or query;
the tabs nothing backs stay listed but switched off, with « donnée non
disponible », rather than filled with a plausible guess.

    Prix, Évolution  DVF, local — a section from the build's per-section
                     tables, a commune computed on the same population
                     (dwellings, single-lot mutations, 200-30 000 €/m²).
    DPE              ADEME, every certificate counted A→G: on the section's
                     bounding box when it is a section, on the commune else.
    Loyers,          our cached rental ads against DVF (yields.py), at the
    Rendement        commune level — a section rarely holds enough rentals.
    Cadre de vie,    the commune's score and rank, its recorded crime and the
    Sécurité, Santé  nearest emergency and maternity units (living.py) — the
                     distances from the section's centre when it is one; and
                     OpenStreetMap doctors (Overpass) around the zone's centre.

Each source is isolated (map_sources.guard): ADEME down empties the DPE tab of
that zone and nothing else.
"""
from __future__ import annotations

import asyncio
import math
import re
from typing import Any, Optional

import duckdb

from .. import geo, living, market, opendata, yields
from ..commune_names import reference_names, usual
from ..duck import query
from .map_sections import section_label
from .map_sources import Memo, guard

MAX_ZONES = 4
CODE_RE = re.compile(r"^\d[\dAB]\d{3}(\d{3}[0-9A-Z]{2})?$")

# A median over fewer sales than this in a year is one or two flats: it is
# listed, but the trend is measured between years that clear the bar.
MIN_YEAR_SALES = 3

DOCTOR_RADIUS_MIN_M, DOCTOR_RADIUS_MAX_M = 300, 2000

_KIND_LOCAL = {"apartment": "Appartement", "house": "Maison"}

# (key, label, source) — source None: no dataset behind it, the tab is off.
TABS: list[tuple[str, str, Optional[str]]] = [
    ("prix", "Prix", "DVF (ventes notariées)"),
    ("evolution", "Évolution", "DVF (ventes notariées)"),
    ("loyers", "Loyers", "annonces de location en cache"),
    ("rendement", "Rendement", "loyers en cache contre ventes DVF"),
    ("cadre_de_vie", "Cadre de vie", "SSMSI et base des équipements de l'Insee"),
    ("securite", "Sécurité", "SSMSI (délinquance enregistrée)"),
    ("sante", "Santé", "base des équipements de l'Insee, OpenStreetMap"),
    ("negociation", "Négociation", None),
    ("tension", "Tension", None),
    ("dpe", "DPE", "ADEME (DPE logements existants)"),
    ("vacance", "Vacance", None),
    ("revenus", "Revenus", None),
    ("taxe_fonciere", "Taxe foncière", None),
]

_memo = Memo()


def parse_codes(raw: str) -> list[str]:
    """« 33063000HT,33063 » → ['33063000HT', '33063'], deduplicated, in order.

    Raises ValueError on an unknown shape or more than MAX_ZONES codes.
    """
    codes: list[str] = []
    for part in raw.split(","):
        code = part.strip().upper()
        if not code:
            continue
        if not CODE_RE.match(code):
            raise ValueError(f"code de zone invalide : {code!r}")
        if code not in codes:
            codes.append(code)
    if not codes:
        raise ValueError("au moins une zone est requise")
    if len(codes) > MAX_ZONES:
        raise ValueError(f"au plus {MAX_ZONES} zones")
    return codes


def tabs() -> list[dict[str, Any]]:
    return [{"key": key, "label": label, "available": source is not None,
             "source": source, "reason": None if source else "donnée non disponible"}
            for key, label, source in TABS]


async def compare(codes: list[str], kind: str = "all",
                  furnished: Optional[bool] = None) -> dict[str, Any]:
    """The zones in the order given (the first is the reference), and the tabs.
    `furnished` narrows the rents and the yield, nothing else."""
    zones = await asyncio.gather(*(zone(code, kind, furnished) for code in codes))
    return {"kind": kind, "furnished": furnished, "zones": list(zones), "tabs": tabs()}


async def zone(code: str, kind: str = "all", furnished: Optional[bool] = None) -> dict[str, Any]:
    return await _memo.get_or_build((code, kind, furnished),
                                    lambda: _build_zone(code, kind, furnished))


async def _build_zone(code: str, kind: str, furnished: Optional[bool]) -> dict[str, Any]:
    _, base, error = await guard("dvf", asyncio.to_thread(dvf_zone, code, kind))
    out: dict[str, Any] = base or _blank(code)
    errors: dict[str, str] = {}
    if error:
        errors["dvf"] = error
    if not out["found"]:
        out["errors"] = errors
        return out
    pending = [
        guard("dpe", _dpe(out)),
        guard("loyers", asyncio.to_thread(_rents, out["code_commune"], kind, furnished)),
        guard("living", asyncio.to_thread(_living, out)),
        guard("medecins", _doctors(out), timeout=20.0),
    ]
    for name, payload, err in await asyncio.gather(*pending):
        if err:
            errors[name] = err
        elif name == "dpe":
            out["dpe"] = payload
        elif name == "loyers":
            out["rents"], out["yield"] = payload
        elif name == "living":
            out["living"] = payload
        else:
            out["doctors"] = payload
    out["errors"] = errors
    return out


def _blank(code: str) -> dict[str, Any]:
    kind = "section" if len(code) == 10 else "commune"
    return {"code": code, "type": kind, "label": code, "commune": None,
            "code_commune": code[:5], "found": False, "lat": None, "lng": None,
            "bbox": None, "prices": None, "evolution": None, "dpe": None,
            "rents": None, "yield": None, "living": None, "doctors": None}


# ------------------------------------------------------------------ DVF


def dvf_zone(code: str, kind: str = "all") -> dict[str, Any]:
    """Name, centre, box, P25/median/P75 and the yearly medians of one zone."""
    return _section(code, kind) if len(code) == 10 else _commune(code, kind)


def _section(code: str, kind: str) -> dict[str, Any]:
    out = _blank(code)
    try:
        geo_rows = query("SELECT code_commune, prefixe, section, w, s, e, n, lat, lng "
                         "FROM cadastre_sections WHERE code = ?", (code,))
        stats = query("SELECT commune, n, p25_ppsqm, median_ppsqm, p75_ppsqm "
                      "FROM dvf_sections WHERE code = ? AND kind = ?", (code, kind))
        years = query("SELECT year, n, median_ppsqm FROM dvf_sections_year "
                      "WHERE code = ? AND kind = ? ORDER BY year", (code, kind))
        # B608: `usual` is given a fixed column, nothing comes from outside.
        # equivalent mutant: DuckDB identifiers are case-insensitive, and the alias names the column
        named = f"SELECT {usual('commune')} AS commune FROM dvf_sections WHERE code = ?"  # nosec B608
        names = query(named, (code,))
    except duckdb.CatalogException as exc:
        raise RuntimeError("sections cadastrales non construites") from exc
    commune = names[0]["commune"] if names else None
    g = geo_rows[0] if geo_rows else None
    if g is None and commune is None:
        return out
    prefixe = g["prefixe"] if g else code[5:8]
    section = g["section"] if g else (code[8:].lstrip("0") or code[8:])
    out.update(found=True, commune=commune, label=section_label(commune, section, prefixe))
    if g:
        out.update(lat=g["lat"], lng=g["lng"], bbox=[g["w"], g["s"], g["e"], g["n"]])
    if stats:
        out["prices"] = _prices(stats[0]["n"], stats[0]["p25_ppsqm"],
                                stats[0]["median_ppsqm"], stats[0]["p75_ppsqm"])
    out["evolution"] = evolution(years)
    return out


def _clean_where(kind: str) -> tuple[str, list[Any]]:
    where = (f"code_commune = ? AND price_per_sqm BETWEEN {market.PPSQM_MIN} AND "
             f"{market.PPSQM_MAX} AND surface_reelle_bati > 0 "
             f"AND type_local IN ('Appartement', 'Maison')")
    params: list[Any] = []
    if kind in _KIND_LOCAL:
        where += " AND type_local = ?"
        params.append(_KIND_LOCAL[kind])
    return where, params


def commune_prices(code: str, kind: str = "all") -> tuple[Optional[dict], list[dict]]:
    """A commune's P25/median/P75 and yearly medians, on the map's population."""
    # Only constants are interpolated (the mutation key, the bounds, and a
    # `type_local = ?` placeholder); the commune and the type are bound.
    where, extra = _clean_where(kind)
    clean = f"""WITH clean AS (
        SELECT year, price_per_sqm,
               count(*) OVER (PARTITION BY {market._MUTATION_KEY}) AS lots
        FROM dvf WHERE {where}
    )"""  # nosec B608
    params = (code, *extra)
    total = query(f"""{clean}
        SELECT count(*) AS n, quantile_cont(price_per_sqm, 0.25) AS p25,
               median(price_per_sqm) AS median, quantile_cont(price_per_sqm, 0.75) AS p75
        FROM clean WHERE lots = 1""", params)  # nosec B608
    years = query(f"""{clean}
        SELECT year, count(*) AS n, median(price_per_sqm) AS median_ppsqm
        FROM clean WHERE lots = 1 GROUP BY year ORDER BY year""", params)  # nosec B608
    t = total[0] if total else {"n": 0}
    prices = _prices(t["n"], t.get("p25"), t.get("median"), t.get("p75")) if t["n"] else None
    return prices, years


def _commune(code: str, kind: str) -> dict[str, Any]:
    out = _blank(code)
    info = query("""SELECT count(*) AS rows,
                           avg(latitude) AS lat, avg(longitude) AS lng,
                           min(longitude) AS w, min(latitude) AS s,
                           max(longitude) AS e, max(latitude) AS n
                    FROM dvf WHERE code_commune = ?""", (code,))
    if not info or not info[0]["rows"]:
        return out
    i = info[0]
    name = reference_names([code]).get(code)
    out.update(found=True, commune=name, label=name or code,
               lat=i["lat"], lng=i["lng"])
    if i["w"] is not None:
        out["bbox"] = [i["w"], i["s"], i["e"], i["n"]]
    prices, years = commune_prices(code, kind)
    out["prices"] = prices
    out["evolution"] = evolution(years)
    return out


def _prices(n: Any, p25: Any, median: Any, p75: Any) -> dict[str, Any]:
    return {"n": int(n or 0), "p25": _round(p25), "median": _round(median), "p75": _round(p75)}


def evolution(years: list[dict]) -> Optional[dict[str, Any]]:
    """Yearly medians, and the change between the first and the last year that
    each rest on at least MIN_YEAR_SALES sales."""
    series = [{"year": int(y["year"]), "n": int(y["n"]), "median": _round(y["median_ppsqm"])}
              for y in years if y.get("year") is not None]
    if not series:
        return None
    solid = [(int(y["year"] or 0), float(y["median"] or 0)) for y in series
             if (y["n"] or 0) >= MIN_YEAR_SALES and y["median"]]
    if len(solid) < 2:
        return {"years": series, "change_pct": None, "from_year": None, "to_year": None}
    (y0, m0), (y1, m1) = solid[0], solid[-1]
    return {"years": series, "change_pct": round((m1 - m0) * 100.0 / m0, 1),
            "from_year": y0, "to_year": y1}


# ------------------------------------------------------- other sources


async def _dpe(z: dict) -> dict[str, Any]:
    if z["type"] == "section" and z["bbox"]:
        found = await opendata.dpe_distribution(bbox=tuple(z["bbox"]))
        return {"scope": "section_bbox", **found}
    found = await opendata.dpe_distribution(code_insee=z["code_commune"])
    return {"scope": "commune", **found}


def _rents(insee: str, kind: str, furnished: Optional[bool] = None) -> tuple[dict, dict]:
    y = yields.commune_yield(insee=insee, property_type=kind if kind in _KIND_LOCAL else None,
                             # equivalent mutant: None is as falsy as False
                             with_cells=False, furnished=furnished)
    r, s = y["rents"], y["sales"]
    rents = {"scope": "commune", "n": int(r["n"] or 0), "median_ppsqm": r["median_ppsqm"],
             "median_rent": r["median_rent"], "dominant_type": r["dominant_type"],
             "by_furnishing": y["by_furnishing"]}
    gross = {"scope": "commune", "gross_yield_pct": y["gross_yield_pct"],
             "sale_ppsqm": s.get("sale_ppsqm"), "sale_basis": s.get("basis"),
             "n_rents": rents["n"], "n_sales": int(s.get("n_sales") or 0),
             "rent_source": y["rent_source"], "by_furnishing": y["by_furnishing"]}
    caveat = yields.furnishing_caveat(rents["n"], y["by_furnishing"], furnished)
    rents["caveats"] = gross["caveats"] = [caveat] if caveat else []
    if y["rent_source"] == yields.FROM_REFERENCE:
        # The yield rests on the reference then, not on the few ads beside it.
        gross["caveats"] = [f"loyer pris dans la Carte des loyers ({yields.state_of(y['reference'])}) : "
                            f"seulement {rents['n']} location(s) en cache"]
    return rents, gross


def _living(z: dict) -> Optional[dict[str, Any]]:
    if z["type"] == "section":
        return living.commune(z["code_commune"], z["lat"], z["lng"])
    return living.commune(z["code_commune"])


def doctor_radius(bbox: Optional[list[float]], lat: float) -> int:
    """Half the zone's diagonal, so the circle roughly covers it, within bounds."""
    if not bbox:
        return 1000
    w, s, e, n = bbox
    dy = (n - s) * market.M_PER_DEG_LAT
    dx = (e - w) * market.M_PER_DEG_LAT * math.cos(math.radians(lat))
    half = math.hypot(dx, dy) / 2
    return int(min(DOCTOR_RADIUS_MAX_M, max(DOCTOR_RADIUS_MIN_M, round(half, -1))))


async def _doctors(z: dict) -> Optional[dict[str, Any]]:
    if z["lat"] is None or z["lng"] is None:
        return None
    radius = doctor_radius(z["bbox"], z["lat"])
    found = await geo.pois("doctor", z["lat"], z["lng"], radius, limit=500)
    return {"radius_m": radius, "n": len(found)}


def _round(v: Any) -> Optional[float]:
    return round(float(v)) if v is not None else None
