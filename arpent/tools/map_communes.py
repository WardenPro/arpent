"""The map page's choropleth (capture 4): sale prices or monthly asking rents
by commune, plus the number of active ads for the orange bubbles.

Rents are coloured by the estimated rent of each commune (`map_reference`),
else by the median of our active ads, which is given beside it: a commune is
drawn as its sales cells and the cells of its ads, so it has a colour without
a single ad. Without the reference table, the ads alone are drawn. An ad
outside the same €/m² band as the yield calculation still has a pin but no
market weight.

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

import logging
from typing import Any, Optional

import duckdb

from .. import departements, yields
from ..commune_names import GRID_NAME
from ..duck import as_bool, commune_key, commune_match, furnished_sql, query, town_match
from ..web import data
from . import cache_search, map_reference

log = logging.getLogger(__name__)

CELL_LIMIT = 4000
MAX_SPAN_DEG = 3.0  # wider than ~ a region: too many cells to draw usefully

_COMMUNES_SQL = f"""
SELECT code_commune, {GRID_NAME} AS commune,
       sum(n)::BIGINT AS sales,
       sum(n * median_ppsqm) / nullif(sum(n) FILTER (WHERE median_ppsqm IS NOT NULL), 0)
           AS median_ppsqm,
       sum(n * lat) / sum(n) AS lat, sum(n * lng) / sum(n) AS lng
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
GROUP BY code_commune
"""  # nosec B608 — a fixed column

# Cells with as many sales in the order of their ids, as `data._sales_cells`:
# which of them a truncated view keeps does not depend on how the rows are stored.
_CELLS_SQL = """
SELECT cell::VARCHAR AS cell, h3_cell_to_boundary_wkt(cell) AS wkt, code_commune,
       median_ppsqm, n
FROM dvf_h3
WHERE res = 8 AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
ORDER BY n DESC, dvf_h3.cell LIMIT ?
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
# cell in the box (see `communes`). The town is `commune_names.usual("city")`,
# picked among the counted spellings: sorting the town of every ad to count them
# was a sixth of the time of the map.
_ADS_SQL = """
SELECT code_commune, sum(n)::BIGINT AS ads,
       first(city ORDER BY n DESC, city) FILTER (WHERE city IS NOT NULL) AS city,
       sum(lat) / sum(n) AS lat, sum(lng) / sum(n) AS lng
FROM (
    SELECT insee_code AS code_commune, city, count(*) AS n, sum(lat) AS lat, sum(lng) AS lng
    FROM lbc.listings
    WHERE removed_at IS NULL AND kind = ? AND insee_code IS NOT NULL
      AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
    GROUP BY insee_code, city
)
GROUP BY code_commune
"""


# A cell, a commune and the whole visible area each have their own median.
# Use the underlying rents at every scale, never a median of medians.
_RENT_BOUNDS = (yields.RENT_PPSQM_MIN, yields.RENT_PPSQM_MAX)
_RENTS = """
SELECT insee_code, city, lat, lng, price, property_type, {state} AS state,
       CASE WHEN surface > 0 AND price / surface BETWEEN ? AND ?
            THEN price / surface END AS rent
FROM lbc.listings
WHERE removed_at IS NULL AND kind = 'for_rent' AND insee_code IS NOT NULL
  AND lat IS NOT NULL AND lng IS NOT NULL {only}
"""

# The cells of the ads, joined to the sales cells of the communes that have an
# estimated rent. The cap keeps the cells with ads, then one cell of every
# commune before the second of any: a big town's cells alone would fill it.
_RENT_CELLS = """
WITH points AS ({rents} AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?),
bins AS (
    SELECT h3_latlng_to_cell(lat, lng, 8) AS cell, insee_code, rent, price, property_type, state
    FROM points WHERE rent IS NOT NULL
),
ads AS (
    SELECT cell, mode(insee_code ORDER BY insee_code) AS code,
           round(median(rent), 2) AS median_ppsqm, count(*) AS n, {split}
    FROM bins GROUP BY cell
),
sold AS ({sold}),
drawn AS (
    SELECT coalesce(ads.cell, sold.cell) AS cell,
           CASE WHEN ads.code IS NULL OR {arrondissement} THEN sold.code ELSE ads.code END
               AS code_commune,
           ads.* EXCLUDE (cell, code, n), coalesce(ads.n, 0) AS n, coalesce(sold.n, 0) AS sales
    FROM ads FULL JOIN sold ON sold.cell = ads.cell
),
kept AS (
    SELECT * FROM drawn
    ORDER BY n DESC, row_number() OVER (PARTITION BY code_commune ORDER BY sales DESC, cell),
             sales DESC, cell
    LIMIT ?
)
SELECT * REPLACE (cell::VARCHAR AS cell), h3_cell_to_boundary_wkt(cell) AS wkt
FROM kept ORDER BY n DESC, sales DESC, cell
"""


def _rents_sql(furnished: Optional[bool]) -> str:
    return _RENTS.format(state=furnished_sql(), only=yields.furnished_where(furnished))


def _rent_cells(bbox: tuple[float, float, float, float], furnished: Optional[bool]) -> list[dict]:
    # Only fixed fragments are formatted in, every value is bound.
    sold, sold_params = map_reference.sold_cells(_box(bbox))
    # equivalent mutant: DuckDB ignores identifier case
    split = yields.split_columns("rent", "state")
    sql = _RENT_CELLS.format(rents=_rents_sql(furnished), split=split, sold=sold,
                             arrondissement=map_reference.ARRONDISSEMENT_OF_CITY)
    rows = query(sql, (*_RENT_BOUNDS, *_box(bbox), *sold_params, CELL_LIMIT))
    for r in rows:
        split_of = yields.by_furnishing(r, keep=furnished is None)
        r["by_furnishing"] = split_of if r["n"] else None
    return rows


def _rent_stats(bbox: tuple[float, float, float, float],
                departments: Optional[list[str]] = None,
                furnished: Optional[bool] = None) -> tuple[dict, dict]:
    if departments is None:
        code = "insee_code"  # equivalent mutant: DuckDB ignores identifier case
        # equivalent mutant: SQL keywords and column names are case-insensitive
        where = "lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?"
        params: tuple[Any, ...] = _box(bbox)
    else:
        code = """CASE WHEN insee_code LIKE '97%' THEN substr(insee_code, 1, 3)
                       ELSE substr(insee_code, 1, 2) END"""
        # equivalent mutant: DuckDB ignores the case of SQL keywords, columns and function names
        where = "code_commune IN (SELECT unnest(?))"
        params = (departments,)
    # equivalent mutant: DuckDB ignores identifier case
    split = yields.split_columns("rent", "state")
    rows = query(f"""
        WITH points AS (SELECT *, {code} AS code_commune FROM ({_rents_sql(furnished)}))
        SELECT code_commune, mode(city ORDER BY city) AS commune, avg(lat) AS lat,
               avg(lng) AS lng, count(*) AS ads, count(rent) AS rents, 0 AS sales,
               round(median(rent), 2) AS median_ppsqm,
               {split}
        FROM points WHERE {where}
        GROUP BY GROUPING SETS ((code_commune), ())
        """, _RENT_BOUNDS + params)  # nosec B608 — only fixed fragments, all values bound
    for r in rows:
        r["by_furnishing"] = yields.by_furnishing(r, keep=furnished is None)
    areas = {r["code_commune"]: r for r in rows}
    total = areas.pop(None)
    zone = {k: total[k] for k in ("ads", "rents", "sales", "median_ppsqm", "by_furnishing")}
    return areas, zone


def _with_reference(areas: dict[str, dict], found: dict[str, dict],
                    furnished: Optional[bool]) -> None:
    """Adds the estimated rent to every rental area, and those without an ad."""
    for code, r in found.items():
        if code not in areas:
            areas[code] = {"code_commune": code, "commune": r.get("name"), "lat": r.get("lat"),
                           "lng": r.get("lng"), "ads": 0, "rents": 0, "sales": 0,
                           "median_ppsqm": None, "by_furnishing": None}
    for code, area in areas.items():
        area["reference_ppsqm"] = (map_reference.asked(found[code]["ppsqm"], furnished)
                                   if code in found else None)


def _rent_value(area: dict) -> dict[str, Any]:
    """What a rental area is coloured by, and where it comes from."""
    if area.get("reference_ppsqm") is not None:
        return {"value": area["reference_ppsqm"], "value_source": "reference"}
    median = area.get("median_ppsqm")
    return {"value": median, "value_source": "ads" if median is not None else None}


# The ads themselves, one pin each. The explorer's map pins every ad of its
# current search inside the box, at every zoom, and groups on screen the pins
# that overlap; the Carte page asks once zoomed in to the street. Every active
# ad with a position counts, INSEE code or not. The box may be as wide as
# metropolitan France on a wide screen: what is capped is the count. Newest
# first, the id breaking ties, so a capped box always shows the same ads.
LISTING_LIMIT = 1000
LISTING_MAX_SPAN_DEG = 20.0

_PIN_COLUMNS = "id, title, price, kind, property_type, surface, rooms, city, lat, lng"  # and `furnished`


def _box(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    w, s, e, n = bbox
    return s, n, w, e


def communes(bbox: tuple[float, float, float, float], kind: str = "for_sale",
             furnished: Optional[bool] = None) -> dict[str, Any]:
    """FeatureCollection of cells tagged with their commune's value, the
    commune list (for bubbles and the side panel) and the legend's breaks.

    `furnished` keeps one side of the rentals; sale prices know no such side
    and ignore it."""
    w, s, e, n = bbox
    if e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
        return overview(bbox, kind, furnished)
    rental = kind == "for_rent"
    if rental:
        by_code, zone = _rent_stats(bbox, furnished=furnished)
        estimated = map_reference.areas(_box(bbox), by_code)
        _with_reference(by_code, estimated, furnished)
        cells = _rent_cells(bbox, furnished)
        found = sorted(by_code.values(), key=lambda c: (-c["ads"], c["code_commune"]))
    else:
        by_code, found = _sale_communes(bbox, kind)
        cells = query(_CELLS_SQL, (*_box(bbox), CELL_LIMIT))
        zone = _zone(found)
    features = []
    for cell in cells:
        c = by_code.get(cell["code_commune"])
        if c is None:
            continue
        props = {"code_commune": c["code_commune"], "commune": c["commune"]}
        if rental:
            colour = _rent_value(c)
            # One measure per commune at every zoom: the legend has a single scale.
            estimated_here = colour["value_source"] == "reference"
            props |= {**colour,
                      "cell_value": colour["value"] if estimated_here else cell["median_ppsqm"],
                      "cell_sales": 0, "cell_rents": int(cell["n"]),
                      "by_furnishing": cell["by_furnishing"]}
        else:
            props |= {"value": c["median_ppsqm"], "cell_value": _round(cell["median_ppsqm"]),
                      "cell_sales": int(cell["n"])}
        features.append({
            "type": "Feature", "id": cell["cell"],
            "geometry": {"type": "Polygon", "coordinates": [data._polygon(cell["wkt"])]},
            "properties": props,
        })
    return {
        "type": "FeatureCollection", "features": features, "communes": found,
        "too_wide": False, "truncated": len(features) >= CELL_LIMIT, "zone": zone,
        **(_rent_figures(found, zone, "communes", estimated, furnished) if rental
           else _sale_figures(found)),
    }


def _sale_figures(found: list[dict]) -> dict[str, Any]:
    return {"breaks": data.quantile_breaks([a["median_ppsqm"] for a in found]),
            "value_kind": "weighted_cell_medians", "furnished": None, "caveats": []}


def _rent_figures(found: list[dict], zone: dict, unit: str, estimated: dict[str, dict],
                  furnished: Optional[bool]) -> dict[str, Any]:
    """The legend of the rents: its classes, what they are and what they mix.
    `zone` gets its estimated rent and its count of coloured areas (`unit`)."""
    values = [v for a in found if (v := _rent_value(a)["value"]) is not None]
    zone["communes"] = 0
    zone[unit] = len(values)
    zone["reference_ppsqm"] = map_reference.mean(estimated, furnished)
    reference = map_reference.describe(estimated, furnished)
    mixed = yields.furnishing_caveat(zone["rents"], zone["by_furnishing"], furnished)
    caveats = [mixed] if mixed else []
    if reference:
        caveats = map_reference.caveats(reference) + [f"nos annonces : {c}" for c in caveats]
    return {"breaks": data.quantile_breaks(values), "reference": reference,
            "value_kind": "reference_rent" if reference else "median_asking_rent",
            "furnished": furnished, "caveats": caveats}


def _sale_communes(bbox: tuple[float, float, float, float], kind: str) -> tuple[dict, list[dict]]:
    rows = query(_COMMUNES_SQL, _box(bbox))
    ads = {r["code_commune"]: r for r in _ads(kind, bbox)}
    by_code = {r["code_commune"]: {**r, "ads": int(ads[r["code_commune"]]["ads"])
                                   if r["code_commune"] in ads else 0,
                                   "median_ppsqm": _round(r["median_ppsqm"])} for r in rows}
    # Ads the sales cells do not account for still get their bubble, at their
    # own barycentre: zoomed in, a box can hold ads but no cell centre, and an
    # ad's INSEE code is not always the one DVF files the sales under (Paris
    # 75056 against its arrondissements 751xx). Dropping them emptied the map
    # exactly when the user zoomed in to look at them.
    ads_only = [{"code_commune": code, "commune": a["city"], "sales": 0, "median_ppsqm": None,
                 "lat": a["lat"], "lng": a["lng"], "ads": int(a["ads"])}
                for code, a in ads.items() if code not in by_code]
    # Then the INSEE code: a GROUP BY hands its rows over in no order, and
    # communes with as many sales would keep whichever it was.
    found = sorted(by_code.values(), key=lambda c: (-c["sales"], c["code_commune"])) + sorted(
        ads_only, key=lambda c: (-c["ads"], c["code_commune"]))
    return by_code, found


def overview(bbox: tuple[float, float, float, float], kind: str,
             furnished: Optional[bool] = None) -> dict[str, Any]:
    """The box too wide for communes: the départements it touches, outlined,
    coloured by their €/m² and counting their active ads (`departments`)."""
    w, s, e, n = bbox
    outlines = departements.outlines()
    shown = sorted(code for code, d in outlines.items()
                   if d.bbox[0] <= e and d.bbox[2] >= w and d.bbox[1] <= n and d.bbox[3] >= s)
    rental = kind == "for_rent"
    if rental:
        # equivalent mutant: for full departments _rent_stats filters by code alone and never reads bbox.
        prices, zone = _rent_stats(bbox, shown, furnished)
        every = map_reference.departments()
        estimated = {code: every[code] for code in shown if code in every}
        _with_reference(prices, estimated, furnished)
        ads = {code: r["ads"] for code, r in prices.items()}
    else:
        prices = {r["code"]: r for r in query(_DEPARTMENT_PRICES_SQL)}
        ads = {r["code"]: int(r["ads"]) for r in _department_ads(kind)}
    found: list[dict[str, Any]] = []
    for code in shown:
        area = outlines[code]
        stats = prices.get(code, {})
        value = stats.get("median_ppsqm")
        found.append({
            "code": code, "nom": area.nom, "bbox": list(area.bbox),
            "lng": area.label[0], "lat": area.label[1], "ads": ads.get(code, 0),
            "sales": int(stats.get("sales", 0)),
            "median_ppsqm": value if rental else _round(value),
            **({"rents": stats.get("rents", 0), "by_furnishing": stats.get("by_furnishing"),
                "reference_ppsqm": stats.get("reference_ppsqm")} if rental else {}),
        })
    features = [{
        "type": "Feature", "id": f["code"], "geometry": outlines[f["code"]].geometry,
        "properties": {"departement": f["code"], "nom": f["nom"], "ads": f["ads"],
                       **(_rent_value(f) if rental else {"value": f["median_ppsqm"]})},
    } for f in found]
    if not rental:
        zone = _zone(found)
        zone["departments"] = zone["communes"]
        zone["communes"] = 0
    return {
        "type": "FeatureCollection", "features": features, "communes": [], "departments": found,
        "too_wide": True, "truncated": False, "zone": zone,
        **(_rent_figures(found, zone, "departments", estimated, furnished) if rental
           else _sale_figures(found)),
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
    sql = (f"SELECT {_PIN_COLUMNS}, {furnished_sql()} AS furnished, count(*) OVER () AS total FROM lbc.listings "  # nosec B608
           f"WHERE {where} AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ? "
           "ORDER BY first_seen_at DESC, id LIMIT ?")
    rows = _read_ads(sql, (*params, *_box(bbox), LISTING_LIMIT))
    total = int(rows[0]["total"]) if rows else 0
    for r in rows:
        r["furnished"] = as_bool(r["furnished"])
    return {"listings": [{k: v for k, v in r.items() if k != "total"} for r in rows],
            "total": total, "truncated": total > len(rows), "too_wide": False}


_PLACE_SQL = f"""
SELECT min(lng) AS w, min(lat) AS s, max(lng) AS e, max(lat) AS n,
       sum(n * lat) / sum(n) AS lat, sum(n * lng) / sum(n) AS lng
FROM dvf_h3
WHERE res = 8 AND {commune_match("commune")}
"""  # nosec B608 — fixed column, bound name


def place(name: str) -> Optional[dict[str, Any]]:
    """Where to centre the map for a commune the search bar recognised: the
    extent of its sales cells (all arrondissements for Paris, Lyon, Marseille)."""
    rows = query(_PLACE_SQL, (commune_key(name),) * 2)
    if not rows or rows[0]["lat"] is None:
        # The ads file their town under the label of their site.
        named, labels = town_match(name)
        rows = query(
            f"""SELECT min(lng) AS w, min(lat) AS s, max(lng) AS e, max(lat) AS n,
                       avg(lat) AS lat, avg(lng) AS lng
                FROM lbc.listings WHERE removed_at IS NULL AND kind IN ('for_sale', 'for_rent')
                  AND lat IS NOT NULL AND lng IS NOT NULL AND {named}""",  # nosec B608
            tuple(labels),
        )
    row = rows[0] if rows else None
    if not row or row["lat"] is None:
        return None
    return {"name": name, "bbox": [row["w"], row["s"], row["e"], row["n"]],
            "lat": row["lat"], "lng": row["lng"]}


def _read_ads(sql: str, params: tuple) -> list[dict]:
    """Rows of the listings cache; none when it cannot be read, so that the
    prices still draw. A cache with no ads table yet is a fresh install.
    Anything else is logged: on the map, it looks like a town without an ad."""
    try:
        return query(sql, params)
    except duckdb.CatalogException:
        return []
    except Exception as e:  # noqa: BLE001 — the prices do not depend on the ads
        log.warning("map: ads not read: %s", type(e).__name__)
        return []


def _ads(kind: str, bbox: tuple[float, float, float, float]) -> list[dict]:
    return _read_ads(_ADS_SQL, (kind, *_box(bbox)))


def _department_ads(kind: str) -> list[dict]:
    return _read_ads(_DEPARTMENT_ADS_SQL, (kind,))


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
