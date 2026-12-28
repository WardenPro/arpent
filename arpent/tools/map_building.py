"""« Fiche bâtiment » : what is known of the building under a point.

    Parcelle, surface      API Carto cadastre (parcel.py)
    Zone PLU               API Carto GPU (parcel.py)
    Identifiant, adresses  RNB — Référentiel national des bâtiments
    Logements, niveaux,    BDNB open API, through the RNB's BDNB id; left
    période                « non renseigné » (None) when BDNB has nothing
    Biens (DPE)            ADEME, the certificates of the building's BAN
                           addresses (by coordinates when the RNB is silent),
                           one per dwelling, grouped by floor
    Ventes, médianes       local DVF: the parcel's own sales, the median of
                           its cadastral section and of its commune

Two rounds: the parcel, the zoning and the RNB go out together; BDNB, the DPE
and DVF follow, since they need an id or an address from the first round.
Every source is isolated (map_sources.guard) and named in `errors` when it
failed; the answer is remembered a quarter of an hour (a minute if degraded).
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import duckdb

from .. import buildings, market, opendata, parcel
from ..duck import query
from .map_sections import section_label
from .map_sources import Memo, guard
from .map_zones import commune_prices

_memo = Memo()

# The sales a sheet lists: the parcel's notarial sales, one line per mutation
# (a flat sold with its cellar is one sale, not two). Interpolates a module
# constant only; the parcel and commune are bound parameters.
_SALES_SQL = f"""
SELECT CAST(date_mutation AS VARCHAR) AS date, year,
       any_value(valeur_fonciere) AS price,
       sum(surface_reelle_bati) FILTER (type_local IN ('Appartement', 'Maison')) AS surface,
       string_agg(DISTINCT type_local, ', ' ORDER BY type_local) AS type_local,
       count(*) AS lots,
       bool_and(type_local IN ('Appartement', 'Maison', 'Dépendance')) AS dwelling
FROM dvf
WHERE code_commune = ? AND id_parcelle = ? AND type_local IS NOT NULL
  AND nature_mutation IN ('Vente', 'Vente en l''état futur d''achèvement')
GROUP BY {market._MUTATION_KEY}, year
ORDER BY date DESC, price, adresse_nom_voie, adresse_numero
LIMIT 200
"""  # nosec B608


async def building(lat: float, lng: float) -> dict[str, Any]:
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(f"point out of range: lat={lat}, lng={lng}")
    key = (round(lat, 5), round(lng, 5))
    return await _memo.get_or_build(key, lambda: _build(lat, lng))


async def _build(lat: float, lng: float) -> dict[str, Any]:
    errors: dict[str, str] = {}
    first = await asyncio.gather(
        guard("parcelle", parcel.parcel_at(lat, lng)),
        guard("plu", parcel.zoning_at(lat, lng)),
        guard("rnb", buildings.rnb_closest(lat, lng)),
    )
    got: dict[str, Any] = {}
    for name, payload, err in first:
        if err:
            errors[name] = err
        got[name] = payload
    plot: Optional[dict] = got["parcelle"]
    rnb: Optional[dict] = got["rnb"]
    idu = (plot or {}).get("idu")
    insee = (plot or {}).get("code_insee") or _insee_from(rnb)

    second = [guard("dpe", _dpe(rnb, lat, lng)),
              guard("dvf", asyncio.to_thread(dvf_block, idu, insee))]
    if rnb and (rnb.get("bdnb_ids") or rnb.get("rnb_id")):
        second.append(guard("bdnb", buildings.bdnb_building(
            rnb_id=rnb.get("rnb_id"), bdnb_ids=rnb.get("bdnb_ids"))))
    for name, payload, err in await asyncio.gather(*second):
        if err:
            errors[name] = err
        got[name] = payload

    dvf = got.get("dvf") or {}
    bdnb: Optional[dict] = got.get("bdnb")
    return {
        "lat": lat, "lng": lng,
        "id": (rnb or {}).get("rnb_id") or idu or f"{lat:.5f}, {lng:.5f}",
        "rnb_id": (rnb or {}).get("rnb_id"),
        "address": next((a["label"] for a in (rnb or {}).get("addresses") or [] if a["label"]),
                        None),
        "parcel": _parcel(plot),
        "zoning": _zoning(got["plu"]),
        "building": _building(bdnb),
        "section_median": dvf.get("section_median"),
        "commune_median": dvf.get("commune_median"),
        "dpe": group_dpe(got.get("dpe") or []),
        "sales": dvf.get("sales") or {"total": 0, "years": [], "available": False},
        "errors": errors,
    }


def _insee_from(rnb: Optional[dict]) -> Optional[str]:
    for a in (rnb or {}).get("addresses") or []:
        if a.get("insee"):
            return str(a["insee"])
    return None


def _parcel(p: Optional[dict]) -> Optional[dict]:
    if not p or not p.get("idu"):
        return None
    idu = str(p["idu"])
    return {"idu": idu, "section_code": idu[:10] if len(idu) >= 10 else None,
            "code_insee": p.get("code_insee"), "commune": p.get("commune"),
            "section": p.get("section"), "numero": p.get("numero"),
            "contenance_m2": p.get("contenance_m2")}


def _zoning(z: Optional[dict]) -> Optional[dict]:
    if not z or not z.get("document"):
        return None
    return {"document": z.get("document"), "zone": z.get("zone"),
            "zone_type": z.get("zone_type"), "label_long": z.get("label_long")}


def _building(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return None
    return {"logements": b.get("logements"), "niveaux": b.get("niveaux"),
            "annee_construction": b.get("annee_construction"), "periode": b.get("periode"),
            "usage": b.get("usage"), "source": "BDNB"}


async def _dpe(rnb: Optional[dict], lat: float, lng: float) -> list[dict]:
    ban_ids = [a["ban_id"] for a in (rnb or {}).get("addresses") or [] if a.get("ban_id")]
    found: list[dict]
    if ban_ids:
        found = await opendata.dpe_at_address(ban_ids=ban_ids)
    else:
        found = await opendata.dpe_at_address(lat=lat, lng=lng)
    return found


def floor_label(floor: Optional[int]) -> str:
    if floor is None:
        return "Étage non renseigné"
    if floor <= 0:
        return "Rez-de-chaussée" if floor == 0 else f"Sous-sol {abs(floor)}"
    return "1er étage" if floor == 1 else f"{floor}e étage"


def group_dpe(records: list[dict]) -> dict[str, Any]:
    """One DPE per dwelling (the latest), grouped by floor, ground floor first.

    ADEME has no dwelling id: a flat diagnosed twice shows twice. Two
    certificates on the same floor, with the same surface and the same address
    complement, are taken for the same dwelling and only the most recent kept.
    """
    latest: dict[tuple, dict] = {}
    for r in sorted(records, key=lambda r: r.get("date") or "", reverse=True):
        surface = r.get("surface")
        key = (r.get("identifiant_ban"), r.get("etage"),
               round(surface) if surface is not None else None, r.get("complement"))
        latest.setdefault(key, r)
    floors: dict[Optional[int], list[dict]] = {}
    for r in latest.values():
        floors.setdefault(r.get("etage"), []).append({
            "etiquette_dpe": r.get("etiquette_dpe"), "etiquette_ges": r.get("etiquette_ges"),
            "surface": r.get("surface"), "conso_kwh_m2": r.get("conso_kwh_m2"),
            "energie": r.get("energie"), "date": r.get("date"),
            "complement": r.get("complement"),
        })
    order = sorted(floors, key=lambda f: (f is None, f if f is not None else 0))
    return {
        "total": len(latest),
        "floors": [{"floor": f, "label": floor_label(f),
                    "items": sorted(floors[f], key=lambda i: i.get("surface") or 0)}
                   for f in order],
    }


# ------------------------------------------------------------------ DVF


def dvf_block(idu: Optional[str], insee: Optional[str]) -> dict[str, Any]:
    """The parcel's sales by year, and the section and commune medians."""
    out: dict[str, Any] = {"sales": {"total": 0, "years": [], "available": True},
                           "section_median": None, "commune_median": None}
    if insee:
        prices, _ = commune_prices(insee)
        name = query("SELECT any_value(nom_commune) AS c FROM dvf WHERE code_commune = ?",
                     (insee,))
        if prices:
            out["commune_median"] = {"code": insee, "label": name[0]["c"] if name else None,
                                     "median_ppsqm": prices["median"], "n": prices["n"]}
    if not idu or len(idu) < 10:
        return out
    out["section_median"] = _section_median(idu[:10])
    try:
        rows = query(_SALES_SQL, (idu[:5], idu))
    except duckdb.BinderException:
        # A DVF file built before `id_parcelle` was kept: the parcel's sales
        # are unknown, which is not the same as none.
        out["sales"]["available"] = False
        return out
    out["sales"] = sales_by_year(rows)
    return out


def _section_median(code: str) -> Optional[dict]:
    try:
        rows = query("SELECT commune, n, median_ppsqm FROM dvf_sections "
                     "WHERE code = ? AND kind = 'all'", (code,))
        geo = query("SELECT prefixe, section FROM cadastre_sections WHERE code = ?", (code,))
    except duckdb.CatalogException:
        return None  # sections not built: the commune median still shows
    if not rows:
        return None
    g = geo[0] if geo else {"prefixe": code[5:8], "section": code[8:].lstrip("0") or code[8:]}
    return {"code": code, "label": section_label(rows[0]["commune"], g["section"], g["prefixe"]),
            "median_ppsqm": _round(rows[0]["median_ppsqm"]), "n": int(rows[0]["n"])}


def sales_by_year(rows: list[dict]) -> dict[str, Any]:
    years: dict[int, list[dict]] = {}
    for r in rows:
        surface = r.get("surface")
        price = r.get("price")
        ppsqm = (round(price / surface) if r.get("dwelling") and price and surface
                 and surface >= 5 else None)
        years.setdefault(int(r["year"]), []).append({
            "date": r["date"], "price": _round(price), "ppsqm": ppsqm,
            "surface": round(surface, 1) if surface else None,
            "type_local": r.get("type_local"), "lots": int(r.get("lots") or 1),
        })
    out = []
    for year in sorted(years, reverse=True):
        sales = years[year]
        values = sorted(s["ppsqm"] for s in sales if s["ppsqm"] is not None)
        out.append({"year": year, "n": len(sales), "median_ppsqm": _median(values),
                    "sales": sales})
    return {"total": len(rows), "years": out, "available": True}


def _median(xs: list[float]) -> Optional[float]:
    if not xs:
        return None
    mid = len(xs) // 2
    return float(xs[mid]) if len(xs) % 2 else round((xs[mid - 1] + xs[mid]) / 2)


def _round(v: Any) -> Optional[float]:
    return round(float(v)) if v is not None else None
