"""Reads behind the map: H3 cells of DVF sales, cached listings, one dossier.

Everything here is read-only and offline. The map must never trigger a scrape
— BrightData credits are metered per request (see budget.py), and a user
panning a map would burn them in seconds.

The connection lives in `arpent.duck`, which holds both datasets at once
(DVF plus the listings SQLite `ATTACH`ed) — this module is the map's set of
questions, not its plumbing.
"""
from __future__ import annotations

import logging
import math
import statistics
import time
from collections.abc import Callable
from typing import Any, Optional

from .. import cars, market, rent_market, scoring, yields
from ..commune_names import GRID_NAME, usual
from ..duck import (
    as_bool,
    car_key,
    commune_key,
    commune_sql,
    furnished_sql,
    has_listing_column,
    query,
    spelled,
    spellings,
    town_match,
)
from ..filters import gearbox_asked
from ..store import market_window_sql
from .ranking import (  # Re-export for existing callers; map ranking now has one home.
    CAR_COHORT_K as CAR_COHORT_K,
    CAR_COHORT_MIN as CAR_COHORT_MIN,
    _car_distance as _car_distance,
    car_pool as car_pool,
    comparable_cars as comparable_cars,
    score_batch as score_batch,
    score_cars_batch as score_cars_batch,
    score_one as score_one,
    score_one_car as score_one_car,
    score_rows as score_rows,
)

log = logging.getLogger(__name__)

# Zoom → H3 resolution. Each step keeps roughly the same number of cells on
# screen; H3 nests 1:7, so a coarse cell is exactly the union of its children
# and the median it shows means the same thing at every level.
#
#   res 5  9.9 km  region        res 8  531 m  neighbourhood
#   res 6  3.7 km  agglomeration res 9  201 m  street block
#   res 7  1.4 km  town          res 10  76 m  building cluster
ZOOM_RES = ((8, 5), (10, 6), (12, 7), (14, 8), (16, 9))
MAX_RES = 10

# Never send more than this many cells in one response — a whole-country view
# at res 10 would be 632k polygons.
CELL_LIMIT = 4000
LISTING_LIMIT = 3000

# Metric name → column in dvf_h3. A whitelist, because the value arrives in a
# query string and is interpolated into SQL (DuckDB has no parameter slot for
# an identifier).
CELL_METRICS = {
    "median_ppsqm": "median_ppsqm",
    "n": "n",
    "median_price": "median_price",
    "median_surface": "median_surface",
    "last_year": "last_year",
    "median_ppsqm_maison": "median_ppsqm_maison",
    "median_ppsqm_appart": "median_ppsqm_appart",
}

_CELL_COLUMNS = """
    cell::VARCHAR AS cell, h3_cell_to_boundary_wkt(cell) AS wkt,
    lat, lng, n, median_ppsqm, p25_ppsqm, p75_ppsqm, median_price,
    median_surface, n_maison, n_appart, median_ppsqm_maison,
    median_ppsqm_appart, last_year, commune, code_commune
"""

_LISTING_COLUMNS = """
    id, site, kind, title, url, price, surface, rooms, bedrooms,
    property_type, dpe, ges, seller_kind, city, zipcode, insee_code,
    brand, model, year, mileage_km, fuel, gearbox, vehicle_type,
    lat, lng, description, first_seen_at, last_seen_at
"""


def listing_columns() -> str:
    """The columns of a listing row, `furnished` included as 1, 0 or NULL.

    With them `sale_read`, what the store read in the words of a sale: it spares
    `scoring.sale_warning` reading them again for every ad of every answer. It is the
    store's own note, to take out of the row before it leaves in an answer, and it is
    missing from a file not migrated to v10 yet, which the site cannot migrate: the
    words of such a file are read as before."""
    # equivalent mutant: SQL names are case-insensitive, and a column read keeps its stored name
    read = ", sale_read" if has_listing_column("sale_read") else ""
    return f"{_LISTING_COLUMNS}, {furnished_sql()} AS furnished{read}"


def res_for_zoom(zoom: float) -> int:
    """H3 resolution to draw at this zoom level."""
    for max_zoom, res in ZOOM_RES:
        if zoom < max_zoom:
            return res
    return MAX_RES


def _polygon(wkt: str) -> list[list[float]]:
    """WKT ring → GeoJSON ring. h3 emits `POLYGON ((lng lat, ...))`, which is
    already GeoJSON's axis order, so this is a split rather than a transform."""
    body = wkt[wkt.index("((") + 2: wkt.index("))")]
    return [[float(x) for x in pair.split()] for pair in body.split(",")]


def quantile_breaks(values: list[float], classes: int = 6) -> list[float]:
    """Class boundaries at equal counts.

    Quantiles, not equal intervals: French €/m² is heavily right-skewed
    (a handful of Paris cells would otherwise own five of six classes and
    the whole countryside would render as one flat colour).
    """
    xs = sorted(v for v in values if v is not None)
    if len(xs) < classes:
        return xs[1:] if len(xs) > 1 else []
    qs = statistics.quantiles(xs, n=classes, method="inclusive")
    # Collapse duplicate cut points (a metric with few distinct values).
    return sorted({round(q, 2) for q in qs})


# Enough rows to disambiguate two towns of the same name without turning the
# search box into a directory listing.
COMMUNE_LIMIT = 8


def communes(q: str, limit: int = COMMUNE_LIMIT) -> list[dict]:
    """Communes whose name matches `q`, busiest first, with a box to fly to.

    Searched against the DVF grid rather than the listings table on purpose:
    the grid covers every commune in France that has recorded a sale, so the
    box still works outside the departments we have scraped — and it is the
    same data the mesh draws, so a hit always lands on something visible.

    res 8 is the compromise. Coarser and a cell straddles several communes, so
    the centroid drifts out of town; finer and this groups half a million rows
    to answer a keystroke.
    """
    # Under the key of every commune lookup (duck.commune_key): nobody types
    # "Megève" with the grave, "Vandœuvre" with the ligature or "Saint-Étienne"
    # with the hyphen, and without it that search returns nothing at all while
    # the town sits right there in the data.
    key = commune_key(q)
    # One letter matches thousands of communes and none of them usefully.
    if len(key) < 2:
        return []
    name = commune_sql("commune")  # equivalent mutant: DuckDB ignores identifier case
    # B608: `name` is a fixed fragment, every value is bound.
    return query(
        f"""WITH named AS MATERIALIZED (
               -- One row per name of a commune: the key is computed on those,
               -- not on every cell of the grid. `top` ranks its busiest cell
               -- as commune_names.GRID_NAME does.
               SELECT code_commune, commune, sum(n) AS n_sales,
                      max(n::HUGEINT * 18446744073709551616 + cell) AS top,
                      sum(n * lat) AS lat_n, sum(n * lng) AS lng_n,
                      min(lat) AS south, max(lat) AS north,
                      min(lng) AS west, max(lng) AS east
               FROM dvf_h3 WHERE res = 8 GROUP BY code_commune, commune
           ), keyed AS (SELECT *, {name} AS name FROM named)
           SELECT arg_max(commune, top) AS commune, code_commune,
                  sum(n_sales)::BIGINT AS sales,
                  sum(lat_n) / sum(n_sales) AS lat, sum(lng_n) / sum(n_sales) AS lng,
                  min(south) AS south, max(north) AS north,
                  min(west) AS west, max(east) AS east
           FROM keyed
           -- contains, not LIKE: a % or a _ typed in the box is a character.
           WHERE contains(name, ?)
           GROUP BY code_commune
           -- Volume decides, with a bonus for a name that *starts* with what
           -- was typed. Sorting on the prefix first instead lets a hamlet win
           -- outright: "genev" then opens with Genevrières and its 3 sales,
           -- ahead of Saint-Julien-en-Genevois and its 418. A multiplier keeps
           -- the prefix meaningful without making it decisive.
           -- Then the INSEE code: communes with as many sales keep one order,
           -- and one cut at the limit, however the rows are stored.
           ORDER BY sales * CASE WHEN starts_with(arg_max(name, top), ?) THEN 5
                                 ELSE 1 END DESC, code_commune
           LIMIT ?""",  # nosec B608
        (key, key, limit),
    )


def cells(
    bbox: tuple[float, float, float, float],
    res: int,
    metric: str = "median_ppsqm",
) -> dict:
    """H3 cells of DVF sales inside `bbox`, as a GeoJSON FeatureCollection."""
    col = CELL_METRICS.get(metric, "median_ppsqm")
    return _collection(_sales_cells(bbox, res), res, metric, col, source="dvf")


def _sales_cells(bbox: tuple[float, float, float, float], res: int) -> list[dict]:
    """The cells of `cells`, busiest first. Cells with as many sales come in
    the order of their ids: without that, which of them a truncated view keeps
    was left to the order of the rows in the file, and writing the table in
    another order (docker/dvf/build_h3.py) changed the map."""
    w, s, e, n = bbox
    return query(
        f"""SELECT {_CELL_COLUMNS} FROM dvf_h3
            WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
            ORDER BY n DESC, dvf_h3.cell LIMIT {CELL_LIMIT}""",
        (res, s, n, w, e),
    )


def _collection(
    rows: list[dict], res: int, metric: str, col: str, *, source: str,
) -> dict:
    """Aggregate rows → the FeatureCollection the map draws.

    `value` is the metric the client colours and labels by, copied out of the
    named column so the browser never has to know which one was asked for.
    """
    features = []
    for r in rows:
        wkt = r.pop("wkt")
        r["value"] = r.get(col)
        features.append({
            "type": "Feature",
            "id": r["cell"],
            "geometry": {"type": "Polygon", "coordinates": [_polygon(wkt)]},
            "properties": r,
        })
    return {
        "type": "FeatureCollection",
        "features": features,
        "res": res,
        "metric": metric,
        "source": source,
        "truncated": len(rows) >= CELL_LIMIT,
        "breaks": quantile_breaks([r["properties"]["value"] for r in features]),
    }


# Metric name → column of the listings aggregate below. Same whitelist
# discipline as CELL_METRICS, and the reason the two are separate: a car mesh
# has no €/m² and a DVF mesh has no mileage.
LISTING_CELL_METRICS = {
    "n": "n",
    "median_price": "median_price",
    "median_ppsqm": "median_ppsqm",
    "median_surface": "median_surface",
    "median_mileage": "median_mileage",
    "median_year": "median_year",
}

# Aggregated on the fly rather than precomputed like dvf_h3: the listings table
# changes on every scrape, and the population is whatever the current filters
# select — a grid built at index time could answer neither.
_LISTING_CELL_SQL = """
WITH pts AS (
    SELECT lat, lng, price, surface, mileage_km, year, city, insee_code,
           property_type, {state} AS state,
           CASE WHEN surface > 0 THEN price / surface END AS ppsqm
    FROM lbc.listings
    WHERE removed_at IS NULL AND price IS NOT NULL
      AND lat IS NOT NULL AND lng IS NOT NULL
      {where}
), binned AS (
    SELECT h3_latlng_to_cell(lat, lng, {res}) AS cell, * FROM pts
)
SELECT cell::VARCHAR AS cell, h3_cell_to_boundary_wkt(cell) AS wkt,
       h3_cell_to_lat(cell) AS lat, h3_cell_to_lng(cell) AS lng,
       count(*)                           AS n,
       median(price)                      AS median_price,
       quantile_cont(price, 0.25)         AS p25_price,
       quantile_cont(price, 0.75)         AS p75_price,
       median(ppsqm)                      AS median_ppsqm,
       quantile_cont(ppsqm, 0.25)         AS p25_ppsqm,
       quantile_cont(ppsqm, 0.75)         AS p75_ppsqm,
       median(surface)                    AS median_surface,
       median(mileage_km)                 AS median_mileage,
       median(year)                       AS median_year,
       {town}                             AS commune,
       {code}                             AS code_commune,
       {split}
FROM binned
GROUP BY cell
"""


def _listing_cell_sql(where: str, res: int) -> str:
    return _LISTING_CELL_SQL.format(
        where=where, res=int(res), state=furnished_sql(),
        # equivalent mutant: DuckDB ignores identifier case
        town=usual("city"), code=usual("insee_code"),
        # equivalent mutant: DuckDB ignores identifier case
        split=yields.split_columns("ppsqm", "state"))


def _mesh_caveats(rows: list[dict], count: str, furnished: Optional[bool]) -> list[str]:
    """One line for the whole mesh: the side asked for, or that its cells mix both."""
    said = [c for r in rows
            if (c := yields.furnishing_caveat(r[count], r["by_furnishing"], furnished))]
    return [] if not said else [said[0] if furnished is not None else MESH_MIX_CAVEAT]


def _split_rents(rows: list[dict], kind: Optional[str], filters: Optional[dict]) -> Optional[bool]:
    """Give each cell of a rental mesh its `by_furnishing`; returns the side asked for."""
    furnished = furnished_filter((filters or {}).get("furnished"))
    for r in rows:
        split = yields.by_furnishing(r, keep=kind == "for_rent" and furnished is None)
        if kind == "for_rent":
            r["by_furnishing"] = split
    return furnished


def _listing_cell_where(
    bbox: tuple[float, float, float, float],
    kind: Optional[str],
    filters: Optional[dict],
) -> tuple[str, list]:
    where, params = _bbox_where(bbox)
    where = " AND " + where
    if kind:
        where += " AND kind = ?"
        params.append(kind)
    fsql, fparams = filter_sql(filters, kind=kind)
    return where + fsql, params + fparams


def listing_cells(
    bbox: tuple[float, float, float, float],
    res: int,
    metric: str = "median_price",
    *,
    kind: Optional[str] = None,
    filters: Optional[dict] = None,
) -> dict:
    """H3 cells of *listings* inside `bbox` — the mesh for rents and for cars.

    Cars have no DVF equivalent (nobody publishes what a used car sold for), so
    the only mesh a car map can draw is the one its own asking prices make.
    """
    col = LISTING_CELL_METRICS.get(metric, "median_price")
    where, params = _listing_cell_where(bbox, kind, filters)
    rows = query(
        _listing_cell_sql(where, res) + f" ORDER BY n DESC LIMIT {CELL_LIMIT}",
        tuple(params),
    )
    furnished = _split_rents(rows, kind, filters)
    out = _collection(rows, res, metric, col, source="listings")
    if kind == "for_rent":
        out.update(furnished=furnished, caveats=_mesh_caveats(rows, "n", furnished))
    return out


# The yield mesh joins the two sides, so its metrics name both.
YIELD_CELL_METRICS = {
    "yield_pct": "yield_pct",
    "rent_ppsqm": "rent_ppsqm",
    "sale_ppsqm": "sale_ppsqm",
    "n_rent": "n_rent",
    "rent_median": "rent_median",
}


MESH_MIX_CAVEAT = ("loyers toutes locations confondues : meublées, non meublées et annonces "
                   "sans indication ; un meublé se loue en général plus cher")


def yield_cells(
    bbox: tuple[float, float, float, float],
    res: int,
    metric: str = "yield_pct",
    *,
    filters: Optional[dict] = None,
) -> dict:
    """H3 cells with a gross rental yield — see `arpent.yields`.

    Filters apply to the rent side only: a `price_max` means "rents under
    that", which is the side the caller is looking at. Filtering DVF by the
    same numbers would compare a filtered rent against a filtered sale price
    and call the ratio a yield.
    """
    col = YIELD_CELL_METRICS.get(metric, "yield_pct")
    filters = dict(filters or {})
    furnished = furnished_filter(filters.pop("furnished", None))
    fsql, fparams = filter_sql(filters, kind="for_rent")
    rows = yields.cell_yields(
        bbox, res, filters_sql=fsql, filters_params=fparams, furnished=furnished,
        limit=CELL_LIMIT,
    )
    return {**_collection(rows, res, metric, col, source="yield"),
            "furnished": furnished, "caveats": _mesh_caveats(rows, "n_rent", furnished)}


def mesh(
    bbox: tuple[float, float, float, float],
    res: int,
    metric: str,
    *,
    source: str = "dvf",
    kind: Optional[str] = None,
    filters: Optional[dict] = None,
) -> dict:
    """The mesh for this view: notarial sales, the listings themselves, or the
    ratio of the two."""
    if source == "listings":
        return listing_cells(bbox, res, metric, kind=kind, filters=filters)
    if source == "yield":
        return yield_cells(bbox, res, metric, filters=filters)
    return cells(bbox, res, metric)


def _bbox_where(bbox: tuple[float, float, float, float]) -> tuple[str, list]:
    w, s, e, n = bbox
    return "lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?", [s, n, w, e]


# Query-string key → (SQL predicate, cast). A whitelist, like CELL_METRICS: the
# values reach here from a browser, and a cast that fails raises ValueError,
# which the app layer turns into a 400.
_NUM_FILTERS: dict[str, tuple[str, Any]] = {
    "price_min":   ("price >= ?", float),
    "price_max":   ("price <= ?", float),
    "surface_min": ("surface >= ?", float),
    "surface_max": ("surface <= ?", float),
    "rooms_min":   ("rooms >= ?", int),
    "year_min":    ("year >= ?", int),
    "year_max":    ("year <= ?", int),
    "mileage_min": ("mileage_km >= ?", int),
    "mileage_max": ("mileage_km <= ?", int),
    # Days → epoch cutoff on the last scrape that saw the ad.
    "seen_days":   ("last_seen_at >= ?", lambda d: int(time.time() - float(d) * 86400)),
}

# Substring match, accent- and case-insensitive: leboncoin writes "Citroën" and
# "Électrique" where the box gets "citroen" and "electrique", and a model is a
# prefix of its trim level ("208" in "208 1.2 PureTech Allure"). The car ones are
# folded in Python (`duck.spelled`), brand and model as the price model keys them.
_CAR_FILTERS = ("brand", "model", "fuel", "gearbox", "vehicle_type")
_LIKE_FILTERS = (*_CAR_FILTERS, "city")

# Values we normalise ourselves at scrape time, so an exact match is right and
# a substring one would let "A" (DPE) match every letter-A-containing label.
_EXACT_FILTERS = ("property_type", "dpe", "seller_kind", "zipcode")
FILTER_KEYS = {*_NUM_FILTERS, *_LIKE_FILTERS, *_EXACT_FILTERS, "furnished"}

# The same fixed patterns as sale_warning, before SQL pagination or aggregation.
_SPECIAL_TERMS = "|".join(pattern.pattern for pattern, _ in scoring.SPECIAL_SALES)
# RE2 has no lookbehind, so the denied mentions (« pas de viager ») are cut out
# before a second look, on the few rows that matched. The dot keeps the words on
# either side of a cut from joining into a new mention.
_DENIED_TERMS = (f"{scoring.NEGATION}(?:{_SPECIAL_TERMS})|(?:{_SPECIAL_TERMS}){scoring.ANSWERED_NO}|{scoring.OWNER_LEAVES}"
                 .replace("'", "''"))
_SALE_TEXT = "concat_ws(' ', title, description)"
_ORDINARY_TEXT = f"""(NOT regexp_matches(coalesce(title, ''), '{scoring.BUYER_TITLE.pattern}', 'i')
    AND NOT CASE WHEN regexp_matches({_SALE_TEXT}, '{_SPECIAL_TERMS}', 'i')
        THEN regexp_matches(regexp_replace({_SALE_TEXT}, '{_DENIED_TERMS}', '.', 'gi'), '{_SPECIAL_TERMS}', 'i')
        ELSE false END)"""
_COMPARABLE = f"(kind <> 'for_sale' OR (price > {scoring.SYMBOLIC_PRICE} AND {{text}}))"
# Reading the words of every ad was most of the time of a search: the store keeps what
# they say (`store._read_sales`). Right only where no ad is `UNREAD_SALE`.
STORED_COMPARABLE = _COMPARABLE.format(text=f"sale_read = '{scoring.SALE_RULES}:0'")
UNREAD_SALE = (f"kind = 'for_sale' AND (sale_read IS NULL OR "
               f"sale_read NOT IN ('{scoring.SALE_RULES}:0', '{scoring.SALE_RULES}:1'))")


def comparable_sql() -> str:
    """Whether an ad's price compares with others, as `sale_warning` says it, read in its
    words if the store has not. The column is missing from a file not migrated to v10
    yet: the site opens it read-only."""
    text = (f"CASE WHEN {UNREAD_SALE} THEN {_ORDINARY_TEXT} ELSE sale_read = '{scoring.SALE_RULES}:0' END"
            if has_listing_column("sale_read") else _ORDINARY_TEXT)
    return _COMPARABLE.format(text=text)


# {comparable}: filled by `sort_sql`.
_PPSQM = "CASE WHEN surface > 0 AND {comparable} THEN price / surface END"

# `sort` → ORDER BY. Server-side because the payload is capped at
# LISTING_LIMIT: sorting only in the browser would sort the wrong 3000 rows.
# `score` and `decote_pct` are computed in Python and so are absent here —
# the client sorts the loaded page on those.
SORTS = {
    "recent":       "last_seen_at DESC",
    "price_asc":    "price ASC NULLS LAST",
    "price_desc":   "price DESC NULLS LAST",
    "ppsqm_asc":    f"{_PPSQM} ASC NULLS LAST",
    "ppsqm_desc":   f"{_PPSQM} DESC NULLS LAST",
    "surface_desc": "surface DESC NULLS LAST",
    "mileage_asc":  "mileage_km ASC NULLS LAST",
    "year_desc":    "year DESC NULLS LAST",
}


def sort_sql(sort: Optional[str]) -> str:
    """The ORDER BY of `sort`, the most recent first when there is none or it is unknown."""
    order = SORTS[sort] if sort in SORTS else SORTS["recent"]
    return order.format(comparable=comparable_sql()) if "{comparable}" in order else order


def furnished_filter(raw: Any) -> Optional[bool]:
    """`true` / `false` from a filter dict or a query string, None when absent."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    value = {"true": True, "1": True, "false": False, "0": False}.get(str(raw).strip().lower())
    if value is None:
        raise ValueError("furnished must be true or false")
    return value


def _holds(wanted: str) -> Callable[[str], bool]:
    """The search's test of a car's label (`filters.py`), once folded."""
    return lambda stored: wanted in stored


def filter_sql(filters: Optional[dict], *, kind: Optional[str] = None) -> tuple[str, list]:
    """`{key: value}` → (` AND …` fragment, params), unknown keys ignored.

    Every filtered read of the ads goes through here, so this is also where the
    cars leave the site when they are switched off (`arpent.cars`)."""
    params: list[Any] = []
    # equivalent mutant: the callers that name a kind select it themselves, so this repeats it
    sql = cars.sql(kind)
    if not filters:
        return sql, params
    for key, (frag, cast) in _NUM_FILTERS.items():
        raw = filters.get(key)
        if raw not in (None, ""):
            value = cast(raw)
            if not math.isfinite(value):
                raise ValueError(f"{key} must be finite")
            sql += f" AND {frag}"
            params.append(value)
    for key in _LIKE_FILTERS:
        raw = filters.get(key)
        if raw and key == "city" and kind in ("for_sale", "for_rent"):
            # The whole name of the town, against the label of the ad's site
            # (« Nantes 44000 Centre-ville »): both under duck.town_key.
            named, labels = town_match(str(raw))
            # equivalent mutant: SQL keywords and column names are case-insensitive
            sql += " AND " + named
            params.extend(labels)
        elif raw and key == "city":
            # A car has no commune of its own: its town is the label of its site
            # (« Vandœuvre-lès-Nancy 54500 »), and the town asked is read inside it,
            # both under the key of a commune. NULLIF: a name with no key (« - »)
            # is inside every label, and asks for none.
            town = commune_sql("city")  # equivalent mutant: DuckDB ignores identifier case
            sql += f" AND contains({town}, nullif(?, ''))"
            params.append(commune_key(str(raw)))
        elif raw and key in _CAR_FILTERS:
            continue  # folded in Python, all at once: below
        elif raw:
            # strpos treats % and _ as literal characters; ILIKE would allow
            # a user-supplied wildcard to silently broaden the result set.
            sql += f" AND strpos(lower(strip_accents({key})), lower(strip_accents(?))) > 0"
            params.append(str(raw))
    # A gearbox is looked for by its stem, as the search does (`gearbox_asked`).
    cars_wanted = {key: _holds(gearbox_asked(str(filters[key])) if key == "gearbox"
                               else car_key(key)(str(filters[key])))
                   for key in _CAR_FILTERS if filters.get(key)}
    if cars_wanted:
        condition, values = spelled(**cars_wanted)
        sql += f" AND {condition}"
        params.extend(values)
    for key in _EXACT_FILTERS:
        raw = filters.get(key)
        if raw:
            sql += f" AND lower(strip_accents({key})) = lower(strip_accents(?))"
            params.append(str(raw))
    furnished = furnished_filter(filters.get("furnished"))
    if furnished is not None:
        # NULL equals neither value: an ad that does not say never passes.
        sql += f" AND {furnished_sql()} = {int(furnished)}"
    return sql, params


def listings(
    bbox: tuple[float, float, float, float],
    kind: Optional[str] = "for_sale",
    *,
    scored: bool = True,
    filters: Optional[dict] = None,
    sort: Optional[str] = None,
    cell: Optional[tuple[int, str]] = None,
    limit: int = LISTING_LIMIT,
    keep_description: bool = False,
) -> dict:
    """Cached listings inside `bbox`, each with its local-market score.

    The score is recomputed here rather than stored: it depends on the cohort
    around the listing — DVF sales for a flat, comparable ads for a car — so a
    column would go stale on every DVF rebuild or scrape with nothing to
    invalidate it. Both paths resolve a whole batch in one query, which is what
    makes that affordable.
    """
    # No upper bound: the HTTP API never forwards a limit (it always gets
    # LISTING_LIMIT), and scripts/export_atlas.py needs the whole cache.
    if limit < 1:
        raise ValueError("limit must be >= 1")
    where, params = _bbox_where(bbox)
    if kind:
        where += " AND kind = ?"
        params.append(kind)
    fsql, fparams = filter_sql(filters, kind=kind)
    where += fsql
    params += fparams
    if cell:
        # Exact cell membership, not its bounding box: a hexagon's box overlaps
        # its six neighbours, which is how a dossier ends up listing ads that
        # the mesh counted somewhere else.
        where += " AND h3_latlng_to_cell(lat, lng, ?) = ?::UBIGINT"
        params += [int(cell[0]), str(cell[1])]
    rows = query(
        f"""SELECT {listing_columns()} FROM lbc.listings
            WHERE removed_at IS NULL AND {where}
            ORDER BY {sort_sql(sort)}
            LIMIT {int(limit)}""",
        tuple(params),
    )
    scores = score_rows(rows) if scored else {}
    out = []
    for r in rows:
        r["furnished"] = as_bool(r["furnished"])
        if warning := scoring.sale_warning(r):
            r["price_warning"] = warning
        r.pop("sale_read", None)
        # The body is the bulk of the payload and the map points do not use it;
        # the atlas export does, hence the switch.
        if not keep_description:
            r.pop("description", None)
        out.append({**r, **scores.get(r["id"], {})})
    return {"listings": out, "truncated": len(rows) >= limit}


def nearby_sales(
    lat: float,
    lng: float,
    *,
    surface: Optional[float] = None,
    property_type: Optional[str] = None,
    radius_m: float = 800.0,
    limit: int = 40,
) -> list[dict]:
    """The individual DVF sales around a point, nearest first.

    The reference UI lists the sales attached to a building; without a
    building referential the honest equivalent is "the sales this listing was
    actually priced against", filtered exactly like market.py so the list and
    the score come from the same population.
    """
    dlat, dlng = market.bbox_degrees(lat, radius_m)
    basis = market.basis_for(property_type)
    pop = market.population_sql(basis)
    type_local = market.DVF_TYPE_LOCAL.get(property_type or "", None)
    type_filter = (
        "AND d.type_local = ?" if type_local and basis == market.BUILT else ""
    )
    params: list[Any] = [lat - dlat, lat + dlat, lng - dlng, lng + dlng]
    if type_filter:
        params.append(type_local)
    surface_filter = ""
    if surface and basis != market.UNIT:
        # A plot is bounded by the land area, a dwelling by the floor area.
        surface_filter = f"AND {pop['dim']} BETWEEN ? AND ?"
        params.extend(market.surface_bounds(surface))
    return query(
        f"""
        WITH near AS (
            SELECT d.date_mutation, d.valeur_fonciere, d.surface_reelle_bati,
                   d.surface_terrain, d.nature_mutation,
                   {pop['value']} AS value, {pop['dim']} AS dim,
                   d.type_local, d.nom_commune, d.latitude, d.longitude,
                   count(*) OVER (PARTITION BY d.date_mutation, d.valeur_fonciere,
                        d.code_commune, d.adresse_nom_voie, d.adresse_numero) AS lots
            FROM dvf d
            WHERE d.latitude BETWEEN ? AND ? AND d.longitude BETWEEN ? AND ?
              {pop['where']}
              {type_filter} {surface_filter}
        )
        SELECT date_mutation::VARCHAR AS date, valeur_fonciere AS price,
               dim AS surface, value AS ppsqm,
               coalesce(type_local, nature_mutation) AS type_local,
               nom_commune AS commune,
               {market.distance_sql(float(lat), float(lng))} AS dist_m
        FROM near d WHERE lots = 1
        ORDER BY dist_m, {market.SALE_TIEBREAK} LIMIT {int(limit)}
        """,
        tuple(params),
    )


def listing(listing_id: str) -> Optional[dict]:
    """One listing with its body, score breakdown and the market behind it.

    Which market depends on the kind: DVF sales and the H3 price stack for a
    flat on sale, the rents asked around for a rental, the comparable ads for
    a car.
    """
    rows = query(
        f"SELECT {listing_columns()} FROM lbc.listings WHERE id = ?{cars.sql()}", (listing_id,)
    )
    if not rows:
        return None
    row = rows[0]
    row["furnished"] = as_bool(row["furnished"])
    detail: dict[str, Any] = {"listing": row}
    if row.get("kind") == "for_sale":
        if warning := scoring.sale_warning(row):
            row["price_warning"] = warning
        scored = score_batch([row]).get(listing_id)
        if scored:
            detail["scoring"] = scored
    # Read by the two lines above that ask whether the price is one of a sale.
    row.pop("sale_read", None)
    if row.get("kind") == "car":
        scored = score_cars_batch([row]).get(listing_id)
        if scored:
            detail["scoring"] = scored
        detail["comparables"] = comparable_cars(row)
        return detail
    # A rental is not scored, for the reason `score_rows` gives: its page shows
    # rents, and keeps the DVF sales below one click away.
    if row.get("kind") == "for_rent":
        detail["rents"] = rent_market.around(row)
    if row.get("lat") and row.get("lng"):
        detail["sales"] = nearby_sales(
            row["lat"], row["lng"],
            surface=row.get("surface"), property_type=row.get("property_type"),
        )
        detail["cells"] = cell_stack(row["lat"], row["lng"])
        # DVF records sales: the curve of a rental's neighbourhood would be read
        # as the trend of rents, which nothing here measures.
        if row.get("kind") == "for_sale" and not row.get("price_warning"):
            trend = neighbourhood_trend(row)
            if trend:
                detail["trend"] = trend
    return detail


def neighbourhood_trend(row: dict) -> Optional[dict]:
    """The yearly price of sales like this listing around it (`market.price_trend`),
    with the listing's own value on the same basis: its €/m² of floor or of
    terrain, or its whole price for a parking."""
    ptype = row.get("property_type")
    trend = market.price_trend(row["lat"], row["lng"], property_type=ptype,
                               surface=row.get("surface"))
    if trend is None:
        return None
    price, surface = row.get("price"), row.get("surface")
    if trend["basis"] == market.UNIT:
        own = price
    else:
        own = price / surface if price and surface else None
    return {**trend, "property_type": ptype,
            "listing_value": round(own, 2) if own else None}


def cell_stack(lat: float, lng: float) -> list[dict]:
    """The H3 cells containing a point, coarse to fine — the local price at
    every scale, which is how you see whether a street is cheap or its whole
    region is."""
    return query(
        """SELECT res, cell::VARCHAR AS cell, n, median_ppsqm, p25_ppsqm,
                  p75_ppsqm, median_surface, commune, code_commune
           FROM dvf_h3
           WHERE cell IN (SELECT h3_latlng_to_cell(?, ?, r.res)
                          FROM (VALUES (5),(6),(7),(8),(9),(10)) AS r(res))
           ORDER BY res""",
        (lat, lng),
    )


# The sales of one cell, same population as the aggregate: dwellings,
# single-lot, inside the €/m² band. Listing raw DVF rows instead showed 37
# sales in a cell whose own header said 6 — the panel contradicting itself in
# two lines.
#
# bbox first, exact cell second: the bbox predicate is what keeps this off a
# 7.2M-row hash of H3 indexes.
_CELL_INSIDE_SQL = f"""
WITH inside AS (
    SELECT date_mutation, year, valeur_fonciere, surface_reelle_bati,
           price_per_sqm, type_local, nom_commune,
           count(*) OVER (PARTITION BY date_mutation, valeur_fonciere,
                code_commune, adresse_nom_voie, adresse_numero) AS lots
    FROM dvf
    WHERE latitude BETWEEN ? AND ? AND longitude BETWEEN ? AND ?
      AND price_per_sqm BETWEEN {market.PPSQM_MIN} AND {market.PPSQM_MAX}
      AND type_local IN ('Appartement', 'Maison')
      AND surface_reelle_bati > 0
      AND h3_latlng_to_cell(latitude, longitude, ?) = ?::UBIGINT
)
"""


def cell(res: int, cell_id: str, *, furnished: Optional[bool] = None) -> Optional[dict]:
    """Dossier for one mesh: its stats, the sales inside it, the listings on it.

    `furnished` narrows its rent only, as it narrows the yield mesh."""
    rows = query(
        f"SELECT {_CELL_COLUMNS} FROM dvf_h3 WHERE res = ? AND cell = ?::UBIGINT",
        (res, cell_id),
    )
    if not rows:
        return None
    stats = rows[0]
    ring = _polygon(stats.pop("wkt"))
    bbox = _ring_bbox(ring)
    params = (bbox[1], bbox[3], bbox[0], bbox[2], res, cell_id)
    sales = query(
        _CELL_INSIDE_SQL + """
        SELECT date_mutation::VARCHAR AS date, valeur_fonciere AS price,
               surface_reelle_bati AS surface, price_per_sqm AS ppsqm,
               type_local, nom_commune AS commune
        FROM inside WHERE lots = 1
        -- Every column shown is in the order: sales of the same day come out
        -- the same, and the same 500, however the rows are stored.
        ORDER BY date_mutation DESC, valeur_fonciere, surface_reelle_bati,
                 type_local, nom_commune LIMIT 500""",
        params,
    )
    # The per-year medians of this cell — what makes "Évolution" in the compare
    # panel an actual measurement instead of a guess. Cheap enough to always
    # send: it is the same scan the sales list already pays for.
    series = query(
        _CELL_INSIDE_SQL + """
        SELECT year, count(*) AS n, median(price_per_sqm) AS median_ppsqm,
               median(valeur_fonciere) AS median_price
        FROM inside WHERE lots = 1
        GROUP BY year ORDER BY year""",
        params,
    )
    inside = listings(bbox, kind=None, cell=(res, cell_id))["listings"]
    return {
        "cell": stats, "geometry": {"type": "Polygon", "coordinates": [ring]},
        "source": "dvf", "res": res,
        "sales": sales, "series": series, "listings": inside,
        "rent": cell_rent(res, cell_id, stats, furnished=furnished),
    }


def cell_rent(res: int, cell_id: str, stats: dict, *,
              furnished: Optional[bool] = None) -> Optional[dict]:
    """The rent side of one DVF cell, and the gross yield it implies.

    Here rather than in `yields.cell_yields` because a dossier is one cell: the
    mesh query joins thousands and would pay for a scan we do not need. Same
    band, same minimum, same choice of sale basis, so the panel and the mesh
    cannot disagree about the same hexagon.
    """
    rows = query(
        f"""SELECT count(*) AS n, median(price / surface) AS rent_ppsqm,
                   median(price) AS rent_median, median(surface) AS rent_surface,
                   mode(property_type ORDER BY property_type) AS rent_type,
                   {yields.split_columns()}
            FROM lbc.listings
            WHERE kind IN {yields.RENTAL_KINDS} AND {market_window_sql()}
              AND price > 0 AND surface > 0
              AND price / surface BETWEEN {yields.RENT_PPSQM_MIN}
                                     AND {yields.RENT_PPSQM_MAX}
              AND h3_latlng_to_cell(lat, lng, ?) = ?::UBIGINT
              {yields.furnished_where(furnished)}""",
        (int(res), str(cell_id)),
    )
    rent = rows[0] if rows else None
    if not rent or not rent["n"]:
        return None
    sale, basis = yields.cell_sale(stats, rent["rent_type"])
    # equivalent mutant: 1 sale is as short of MIN_SALES as 0
    enough_sales = (stats.get("n") or 0) >= yields.MIN_SALES
    split = yields.by_furnishing(
        # equivalent mutant: by_furnishing drops the label of a side without a price
        rent, lambda kind: yields.cell_sale(stats, kind) if enough_sales else (None, ""),
        keep=furnished is None)
    yield_pct = None
    if rent["n"] >= yields.MIN_RENTS and enough_sales and sale:
        yield_pct = round(rent["rent_ppsqm"] * 12 * 100.0 / sale, 2)
    caveat = yields.furnishing_caveat(int(rent["n"]), split, furnished)
    return {
        "n": int(rent["n"]),
        "rent_ppsqm": round(rent["rent_ppsqm"], 2),
        "rent_median": round(rent["rent_median"]),
        "rent_surface": round(rent["rent_surface"], 1),
        "rent_type": rent["rent_type"],
        "sale_ppsqm": round(sale, 2) if sale else None,
        "sale_basis": basis,
        "yield_pct": yield_pct,
        "furnished": furnished,
        "by_furnishing": split,
        "caveats": [caveat] if caveat else [],
    }


def _ring_bbox(ring: list[list[float]]) -> tuple[float, float, float, float]:
    lngs = [p[0] for p in ring]
    lats = [p[1] for p in ring]
    return (min(lngs), min(lats), max(lngs), max(lats))


def listing_cell(
    res: int,
    cell_id: str,
    *,
    kind: Optional[str] = None,
    filters: Optional[dict] = None,
) -> Optional[dict]:
    """Dossier for one cell of the *listings* mesh — the car and rent version.

    Its stats come from the same aggregate the mesh drew, so the header and the
    list below it can never disagree about how many ads the cell holds.
    """
    # The cell id carries its own geometry, so the box to scan comes from the
    # id rather than from the client: without that prefilter this aggregate
    # would hash every listing in the table to find one hexagon's worth.
    try:
        wkt = query(
            "SELECT h3_cell_to_boundary_wkt(?::UBIGINT) AS wkt", (str(cell_id),)
        )[0]["wkt"]
    except Exception as e:                      # not a cell id at all
        log.info("bad cell id %r (%s)", cell_id, type(e).__name__)
        return None
    if not wkt:
        return None
    ring = _polygon(wkt)
    bbox = _ring_bbox(ring)
    where, params = _listing_cell_where(bbox, kind, filters)
    rows = query(
        _listing_cell_sql(where, res)
        + " HAVING cell = ?::UBIGINT",
        (*params, str(cell_id)),
    )
    if not rows:
        return None
    stats = rows[0]
    stats.pop("wkt", None)
    furnished = _split_rents(rows, kind, filters)
    if kind == "for_rent":
        caveat = yields.furnishing_caveat(stats["n"], stats["by_furnishing"], furnished)
        stats["caveats"] = [caveat] if caveat else []
    inside = listings(
        bbox, kind=kind, filters=filters, cell=(res, cell_id),
    )["listings"]
    return {
        "cell": stats, "geometry": {"type": "Polygon", "coordinates": [ring]},
        "source": "listings", "res": res, "kind": kind,
        "sales": [], "series": [], "listings": inside,
    }


def summary(
    bbox: tuple[float, float, float, float],
    res: int,
    *,
    kind: Optional[str] = None,
    filters: Optional[dict] = None,
) -> dict:
    """Cockpit figures for the current view: what the map is showing, in numbers.

    The DVF block always ships — it is the geography of the view, useful under
    any layer. `cars` and `models` come on top when the map is on cars, because
    "median €/m² of the mesh" says nothing about a Clio.
    """
    out = _dvf_summary(bbox, res)
    if kind == "car":
        out.update(car_summary(bbox, filters=filters))
    return out


def car_summary(
    bbox: tuple[float, float, float, float], *, filters: Optional[dict] = None,
) -> dict:
    """The car cockpit: the fleet in view, and the models that make it up.

    `models` is what the brand box and the "Modèles" tab are built from — a
    facet list computed from the view rather than a hardcoded catalogue, so it
    can only ever offer brands the map actually holds.
    """
    where, params = _bbox_where(bbox)
    fsql, fparams = filter_sql(filters)
    where += " AND kind = 'car'" + fsql
    params += fparams
    # `hedonic.model_key` of each row, for SQL to group on: see `duck.spellings`.
    brand_keys, model_keys = spellings("brand", "model")
    params = [list(brand_keys), list(brand_keys.values()),
              list(model_keys), list(model_keys.values()), *params]
    common = f"""FROM lbc.listings
        LEFT JOIN (SELECT unnest(?::VARCHAR[]) AS brand_raw,
                          unnest(?::VARCHAR[]) AS brand_key) ON brand = brand_raw
        LEFT JOIN (SELECT unnest(?::VARCHAR[]) AS model_raw,
                          unnest(?::VARCHAR[]) AS model_key) ON model = model_raw
        WHERE removed_at IS NULL AND {where}"""
    agg = query(
        f"""SELECT count(*) AS cars, median(price) AS median_price,
                   quantile_cont(price, 0.25) AS p25_price,
                   quantile_cont(price, 0.75) AS p75_price,
                   median(mileage_km) AS median_mileage,
                   median(year) AS median_year,
                   count(DISTINCT brand_key) AS brands
            {common}""",
        tuple(params),
    )[0]
    # equivalent mutant: DuckDB identifiers are case-insensitive, and the alias names the column
    brand, model = usual("brand"), usual("model")
    models = query(
        f"""SELECT {brand} AS brand, {model} AS model,
                   count(*) AS n, median(price) AS median_price,
                   median(mileage_km) AS median_mileage, median(year) AS median_year
            {common} AND brand IS NOT NULL
            GROUP BY brand_key, coalesce(model_key, '')
            ORDER BY n DESC LIMIT 40""",
        tuple(params),
    )
    return {"cars": agg, "models": models}


def _dvf_summary(bbox: tuple[float, float, float, float], res: int) -> dict:
    agg = query(
        """SELECT count(*) AS cells, sum(n) AS sales,
                  median(median_ppsqm) AS median_ppsqm,
                  min(median_ppsqm) AS min_ppsqm, max(median_ppsqm) AS max_ppsqm,
                  sum(n_maison) AS n_maison, sum(n_appart) AS n_appart
           FROM dvf_h3
           WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?""",
        (res, bbox[1], bbox[3], bbox[0], bbox[2]),
    )[0]
    communes = query(
        f"""SELECT {GRID_NAME} AS commune, code_commune,
                  sum(n) AS sales, median(median_ppsqm) AS median_ppsqm
           FROM dvf_h3
           WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
           GROUP BY code_commune ORDER BY sales DESC, code_commune LIMIT 40""",  # nosec B608
        (res, bbox[1], bbox[3], bbox[0], bbox[2]),
    )
    return {"dvf": agg, "communes": communes}
