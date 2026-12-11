"""The map page's choropleth (capture 4): sale prices by commune, plus the
number of active ads per commune for the orange bubbles.

« PRIX DE VENTE (€/M², VENTES) · ZONE AFFICHÉE »: every commune with sales in
the visible box, coloured by its €/m² in six quantile classes.

Commune outlines are not in our data, and downloading Admin Express is a
deployment step (lot 11); until then a commune is drawn as the res-8 H3 cells
where it recorded sales, each cell painted with the *commune's* value. It
reads as a commune map — same colour across a town — and needs nothing more
than the grid the legacy map already uses.

The commune €/m² is the sales-weighted mean of its cells' medians: the grid
keeps medians per cell, not the raw sales. Close to the commune median when
cells are homogeneous, and said as much in the response (`value_kind`).

A box wider than a region (`too_wide`) has too many communes to draw, but an
empty map there leaves the user nowhere to zoom — and the page opens on the
whole of France. It gets the overview instead: the départements it touches,
drawn with their real outlines (`arpent.departements`), each coloured by its
€/m² — the same weighted mean, over all its cells — and labelled with its
count of active ads; a click zooms in to its communes.
"""
from __future__ import annotations

from typing import Any, Optional

from .. import departements
from ..duck import query
from ..web import data
from . import cache_search

CELL_LIMIT = 4000
MAX_SPAN_DEG = 3.0  # wider than ~ a region: too many cells to draw usefully

_COMMUNES_SQL = """
SELECT code_commune, any_value(commune) AS commune,
       sum(n)::BIGINT AS sales,
       sum(n * median_ppsqm) / nullif(sum(n) FILTER (WHERE median_ppsqm IS NOT NULL), 0)
           AS median_ppsqm,
       sum(n * lat) / sum(n) AS lat, sum(n * lng) / sum(n) AS lng
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
GROUP BY code_commune
"""

_CELLS_SQL = """
SELECT cell::VARCHAR AS cell, h3_cell_to_boundary_wkt(cell) AS wkt, code_commune,
       median_ppsqm, n
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
ORDER BY n DESC LIMIT ?
"""

# The overview: each département's €/m² over all its sales, not only those in
# the box — a département half on screen keeps its own colour. The département
# is read off the INSEE code like `insee.department_of`: three characters
# overseas (« 974 »), else two (« 2A »). Every dvf_h3 cell has a median: its
# sales are those with a €/m² (build_h3.py).
_DEPARTMENT_PRICES_SQL = """
SELECT CASE WHEN code_commune LIKE '97%' THEN substr(code_commune, 1, 3)
            ELSE substr(code_commune, 1, 2) END AS code,
       sum(n)::BIGINT AS sales, sum(n * median_ppsqm) / sum(n) AS median_ppsqm
FROM dvf_h3
WHERE res = 8
GROUP BY 1
"""

# And its active ads, those the map can place, wherever they are in it.
_DEPARTMENT_ADS_SQL = """
SELECT CASE WHEN insee_code LIKE '97%' THEN substr(insee_code, 1, 3)
            ELSE substr(insee_code, 1, 2) END AS code,
       count(*)::BIGINT AS ads
FROM lbc.listings
WHERE removed_at IS NULL AND kind = ? AND insee_code IS NOT NULL
  AND lat IS NOT NULL AND lng IS NOT NULL
GROUP BY 1
"""

# Active ads per commune: the bubbles. Same box, same kind as the page. The
# town and the ads' barycentre place the bubble of a commune that has no sales
# cell in the box (see `communes`).
_ADS_SQL = """
SELECT insee_code AS code_commune, count(*)::BIGINT AS ads, any_value(city) AS city,
       avg(lat) AS lat, avg(lng) AS lng
FROM lbc.listings
WHERE removed_at IS NULL AND kind = ? AND insee_code IS NOT NULL
  AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
GROUP BY insee_code
"""


# The ads themselves, one pin each. The explorer's map pins every ad of its
# current search inside the box, at every zoom, and groups on screen the pins
# that overlap; the Carte page asks once zoomed in to the street. Every active
# ad with a position counts, INSEE code or not. The box may be as wide as
# metropolitan France on a wide screen: what is capped is the count. Newest
# first, the id breaking ties, so a capped box always shows the same ads.
LISTING_LIMIT = 1000
LISTING_MAX_SPAN_DEG = 20.0

_PIN_COLUMNS = "id, title, price, kind, property_type, surface, rooms, city, lat, lng"


def _box(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    w, s, e, n = bbox
    return s, n, w, e


def communes(bbox: tuple[float, float, float, float], kind: str = "for_sale") -> dict[str, Any]:
    """FeatureCollection of cells tagged with their commune's value, the
    commune list (for bubbles and the side panel) and the legend's breaks."""
    w, s, e, n = bbox
    if e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
        return overview(bbox, kind)
    rows = query(_COMMUNES_SQL, _box(bbox))
    ads = {r["code_commune"]: r for r in _ads(kind, bbox)}
    by_code = {r["code_commune"]: {**r, "ads": int(ads[r["code_commune"]]["ads"])
                                   if r["code_commune"] in ads else 0,
                                   "median_ppsqm": _round(r["median_ppsqm"])} for r in rows}
    features = []
    for cell in query(_CELLS_SQL, (*_box(bbox), CELL_LIMIT)):
        c = by_code.get(cell["code_commune"])
        if c is None:
            continue
        features.append({
            "type": "Feature", "id": cell["cell"],
            "geometry": {"type": "Polygon", "coordinates": [data._polygon(cell["wkt"])]},
            # `value` paints the commune; `cell_value` is the cell's own median,
            # which the page switches to once zoomed in to street level.
            "properties": {"code_commune": c["code_commune"], "commune": c["commune"],
                           "value": c["median_ppsqm"], "cell_value": _round(cell["median_ppsqm"]),
                           "cell_sales": int(cell["n"])},
        })
    # Ads the sales cells do not account for still get their bubble, at their
    # own barycentre: zoomed in, a box can hold ads but no cell centre, and an
    # ad's INSEE code is not always the one DVF files the sales under (Paris
    # 75056 against its arrondissements 751xx). Dropping them emptied the map
    # exactly when the user zoomed in to look at them.
    ads_only = [{"code_commune": code, "commune": a["city"], "sales": 0, "median_ppsqm": None,
                 "lat": a["lat"], "lng": a["lng"], "ads": int(a["ads"])}
                for code, a in ads.items() if code not in by_code]
    found = sorted(by_code.values(), key=lambda c: -c["sales"]) + sorted(
        ads_only, key=lambda c: (-c["ads"], c["code_commune"]))
    return {
        "type": "FeatureCollection", "features": features, "communes": found,
        "breaks": data.quantile_breaks([c["median_ppsqm"] for c in found]),
        "too_wide": False, "truncated": len(features) >= CELL_LIMIT,
        "value_kind": "weighted_cell_medians", "zone": _zone(found),
    }


def overview(bbox: tuple[float, float, float, float], kind: str) -> dict[str, Any]:
    """The box too wide for communes: the départements it touches, outlined,
    coloured by their €/m² and counting their active ads (`departments`)."""
    w, s, e, n = bbox
    outlines = departements.outlines()
    shown = sorted(code for code, d in outlines.items()
                   if d.bbox[0] <= e and d.bbox[2] >= w and d.bbox[1] <= n and d.bbox[3] >= s)
    prices = {r["code"]: r for r in query(_DEPARTMENT_PRICES_SQL)}
    ads = {r["code"]: int(r["ads"]) for r in _department_ads(kind)}
    found: list[dict[str, Any]] = [
        {"code": code, "nom": outlines[code].nom,
         "sales": int(prices[code]["sales"]) if code in prices else 0,
         "median_ppsqm": _round(prices[code]["median_ppsqm"]) if code in prices else None,
         "ads": ads.get(code, 0), "lng": outlines[code].label[0], "lat": outlines[code].label[1],
         "bbox": list(outlines[code].bbox)}
        for code in shown]
    features = [{
        "type": "Feature", "id": f["code"], "geometry": outlines[f["code"]].geometry,
        "properties": {"departement": f["code"], "nom": f["nom"], "value": f["median_ppsqm"],
                       "ads": f["ads"]},
    } for f in found]
    sales = sum(f["sales"] for f in found)
    ppsqm = sum(f["sales"] * f["median_ppsqm"] for f in found if f["sales"]) / sales if sales else None
    return {
        "type": "FeatureCollection", "features": features, "communes": [], "departments": found,
        "breaks": data.quantile_breaks([f["median_ppsqm"] for f in found]),
        "too_wide": True, "truncated": False, "value_kind": "weighted_cell_medians",
        "zone": {"communes": 0, "departments": sum(1 for f in found if f["sales"]), "sales": sales,
                 "ads": sum(f["ads"] for f in found), "median_ppsqm": _round(ppsqm)},
    }


def listings(bbox: tuple[float, float, float, float],
             filters: Optional[cache_search.CacheFilters] = None) -> dict[str, Any]:
    """The active ads of the box that match `filters` (the explorer's search;
    every sale when absent), for the map's pins. `total` counts them all,
    `truncated` says the pins stop at `LISTING_LIMIT`."""
    w, s, e, n = bbox
    out: dict[str, Any] = {"listings": [], "total": 0, "truncated": False, "too_wide": False}
    if e - w > LISTING_MAX_SPAN_DEG or n - s > LISTING_MAX_SPAN_DEG:
        return {**out, "too_wide": True}
    where, params = cache_search.where_clause(filters or cache_search.CacheFilters.model_validate({}))
    # B608: `where` is cache_search's fixed fragments, every value goes through a binding.
    sql = (f"SELECT {_PIN_COLUMNS}, count(*) OVER () AS total FROM lbc.listings "  # nosec B608
           f"WHERE {where} AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ? "
           "ORDER BY first_seen_at DESC, id LIMIT ?")
    try:
        rows = query(sql, (*params, *_box(bbox), LISTING_LIMIT))
    except Exception:  # noqa: BLE001 — no listings cache: an empty street, as for the bubbles
        return out
    total = int(rows[0]["total"]) if rows else 0
    return {"listings": [{k: v for k, v in r.items() if k != "total"} for r in rows],
            "total": total, "truncated": total > len(rows), "too_wide": False}


_PLACE_SQL = """
SELECT any_value(commune) AS commune, min(lng) AS w, min(lat) AS s, max(lng) AS e, max(lat) AS n,
       sum(n * lat) / sum(n) AS lat, sum(n * lng) / sum(n) AS lng
FROM dvf_h3
WHERE res = 8 AND (lower(strip_accents(commune)) = lower(strip_accents(?))
                   OR lower(strip_accents(commune)) LIKE lower(strip_accents(?)) || ' %arrondissement')
"""


def place(name: str) -> Optional[dict[str, Any]]:
    """Where to centre the map for a commune the search bar recognised: the
    extent of its sales cells (all arrondissements for Paris, Lyon, Marseille)."""
    rows = query(_PLACE_SQL, (name, name))
    row = rows[0] if rows else None
    if not row or row["lat"] is None:
        return None
    return {"name": name, "bbox": [row["w"], row["s"], row["e"], row["n"]],
            "lat": row["lat"], "lng": row["lng"]}


def _ads(kind: str, bbox: tuple[float, float, float, float]) -> list[dict]:
    try:
        return query(_ADS_SQL, (kind, *_box(bbox)))
    except Exception:  # noqa: BLE001 — no listings cache: prices still draw, bubbles do not
        return []


def _department_ads(kind: str) -> list[dict]:
    try:
        return query(_DEPARTMENT_ADS_SQL, (kind,))
    except Exception:  # noqa: BLE001 — no listings cache: the overview's prices still draw
        return []


def _zone(found: list[dict]) -> dict[str, Any]:
    """The « zone affichée » header: totals over what is on screen."""
    sales = sum(c["sales"] for c in found)
    priced = [c for c in found if c["median_ppsqm"] is not None]
    weight = sum(c["sales"] for c in priced)
    ppsqm = sum(c["sales"] * c["median_ppsqm"] for c in priced) / weight if weight else None
    # `communes` counts the communes with sales (the legend's « N communes »);
    # `ads` counts every bubble, those of communes without sales included.
    return {"communes": sum(1 for c in found if c["sales"]), "sales": sales, "ads": sum(c["ads"] for c in found),
            "median_ppsqm": _round(ppsqm)}


def _round(v: Optional[float]) -> Optional[float]:
    return round(v) if v is not None else None
