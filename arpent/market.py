"""Local market reference: the k nearest comparable DVF sales, per candidate.

The detector used to price every listing against its *commune* median. In
Nancy that median is 2521 €/m², while 500 m-scale medians measured on the
same DuckDB file range from ~2400 to ~5700 €/m² — so a flat in an expensive
street looked like a bargain and one in a cheap street looked overpriced,
purely from geography.

This module replaces that with "median of the k nearest sales of the same
type and a comparable surface", computed for every candidate **in a single
DuckDB query**. Measured at 0.11 s for 40 candidates against 7.2M rows: the
range join plus a windowed rank is fast enough to run inline, so there is no
grid table to precompute or keep fresh.

No spatial extension is needed — at neighbourhood scale an equirectangular
approximation is accurate to well under a metre, and the bounding box on
(latitude, longitude) is what makes the join cheap.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)

# Metres per degree of latitude. Longitude is scaled by cos(lat) per row.
M_PER_DEG_LAT = 111_320.0

# Nominal cell of the grid the user asked for. Used as the *minimum* search
# box; the k-nearest ranking then adapts the effective radius on its own —
# dense city blocks resolve inside ~230 m, rural communes widen automatically.
GRID_M = 500.0

DEFAULT_K = 60
DEFAULT_MAX_RADIUS_M = 3_000.0
MIN_SALES = 8

# Half-width of the surface band, as a share of the target surface: a 90 m²
# dwelling is compared with 54-126 m². An assumption, not a measurement: it is
# the value the detector has always used, named once so that the dossier and the
# score bound the same population.
DEFAULT_SURFACE_BAND = 0.4

# Hard sanity bounds on €/m². Measured on this DVF file: p99 is 693 769 and
# the maximum 31 590 909 — figures that are data errors, not property. The
# band only removes the impossible; the widest real French market tops out
# around 25 000 €/m².
PPSQM_MIN = 200.0
PPSQM_MAX = 30_000.0

# geo-dvf repeats the mutation's FULL price on every lot it contains, so a
# building sold with 10 flats yields 10 rows each showing the whole price
# against a single lot's surface — €/m² inflated tenfold. 712 759 of the
# 2.13M usable rows in this file (33%) are such rows.
#
# The CSV carries `id_mutation` but the builder does not import it, so the
# mutation is reconstructed from (date, total price, commune, street, number).
# The address belongs in the key so two unrelated flats sold for the same
# round price on the same day in the same commune are not merged: including it
# recovers ~32k legitimate sales while the exclusion rate barely moves
# (30.4% → 28.8%), i.e. nearly every collision really is one building.
#
# All lots of a mutation share an address, hence a bounding box, which is what
# makes this window valid when evaluated on a spatially-filtered subset.
#
# Measured effect on the Nancy apartment median: 2519 → 2311 €/m².
_MUTATION_KEY = (
    "date_mutation, valeur_fonciere, code_commune, "
    "adresse_nom_voie, adresse_numero"
)

# ------------------------------------------------------------------ bases
#
# What a listing is priced against, and in what unit. Three, because French
# property is sold three ways and only one of them is a €/m² of floor area:
#
#   built  a dwelling, per m² of surface habitable — DVF's price_per_sqm
#   land   a plot, per m² of *terrain* — a different column, a different
#          population (no type_local, no bâti) and a 100x wider price range
#   unit   a garage or a parking space, priced whole. €/m² of a 12 m² box is
#          not a number anyone trades on, and DVF's surface for a dependency
#          is missing as often as not
#
# Before this, `land` and `parking` fell through to the built cohort: a 557 m²
# plot was compared to dwellings of 334-780 m² *habitables*, of which there are
# none, so the score came back null and the listing dropped out of the cockpit
# while its point stayed on the map. 612 of 7 498 cached ads (8 %) are land —
# and 13 of the 22 around Fessy, so in rural areas it is most of them.

BUILT, LAND, UNIT = "built", "land", "unit"

# Sanity bands per basis, same purpose as PPSQM_MIN/MAX: remove the impossible,
# keep everything real. Land is wide on purpose — farmland trades under 5 €/m²
# and a serviced plot in an Alpine resort over 1 000.
LAND_PPSQM_MIN, LAND_PPSQM_MAX = 0.5, 3_000.0
UNIT_PRICE_MIN, UNIT_PRICE_MAX = 1_000.0, 300_000.0

# A cohort this thin is one seller's opinion. Land and dependencies get a lower
# bar than dwellings: 8 comparable plot sales inside 3 km do not exist in most
# of rural France, and refusing to score there is what the old code already did
# by accident.
MIN_SALES_BY_BASIS = {BUILT: MIN_SALES, LAND: 5, UNIT: 5}

UNIT_LABEL = {BUILT: "€/m²", LAND: "€/m² de terrain", UNIT: "€"}

BASIS_BY_TYPE: dict[str, str] = {
    "apartment": BUILT,
    "house": BUILT,
    "immeuble": BUILT,
    "other": BUILT,
    "land": LAND,
    "parking": UNIT,
}


def basis_for(property_type: Optional[str]) -> str:
    """The pricing basis for one of our neutral property types."""
    return BASIS_BY_TYPE.get(property_type or "", BUILT)


def surface_bounds(surface: float, band: float = DEFAULT_SURFACE_BAND) -> tuple[float, float]:
    """The [lo, hi] m² range a sale must fall in to be comparable with a dwelling
    or plot of `surface`. Applied to the dimension the basis prices."""
    return surface * (1 - band), surface * (1 + band)


# DVF type_local values, keyed by our neutral property_type. None = compare
# against the unfiltered cohort.
DVF_TYPE_LOCAL: dict[str, Optional[str]] = {
    "apartment": "Appartement",
    "house": "Maison",
    # NOT "Appartement", tempting as it looks. A whole building sells 20-40 %
    # below the per-flat €/m² of the same street — the bulk discount — so
    # against an apartment cohort every sanely priced building reads as a
    # bargain, for a reason that has nothing to do with the deal. Until that
    # discount is measured on DVF's own multi-lot mutations (see TODO), these
    # keep the unfiltered cohort they already had while sitting in "other":
    # labelling them must not silently change what their score means.
    "immeuble": None,
    "other": None,
}


@dataclass
class LocalMarket:
    """Reference prices around one candidate, from the k nearest DVF sales.

    The `_ppsqm` field names are historical and now mean "the reference value,
    in `unit`" — €/m² habitable for a dwelling, €/m² of terrain for a plot, a
    whole price for a garage. Renaming them would touch every caller and every
    stored payload for no gain; `unit` and `basis` say which one it is, and
    every surface shown next to a value comes from the same basis.
    """
    n: int
    median_ppsqm: float
    p25_ppsqm: float
    p75_ppsqm: float
    radius_m: float
    sample: list[float] = field(default_factory=list)
    surfaces: list[float] = field(default_factory=list)
    basis: str = BUILT
    # For land: which population the cohort came from. "terrain à bâtir" when
    # DVF had enough of those nearby, "terrain nu" when it had to widen to
    # bare land of any use — a distinction worth 100x in price, so it is
    # reported rather than buried.
    scope: Optional[str] = None

    @property
    def unit(self) -> str:
        return UNIT_LABEL[self.basis]

    @property
    def usable(self) -> bool:
        return self.n >= MIN_SALES_BY_BASIS[self.basis] and self.median_ppsqm > 0

    def as_dict(self) -> dict:
        out = {
            "n_sales": self.n,
            "median_ppsqm": round(self.median_ppsqm, 2),
            "p25_ppsqm": round(self.p25_ppsqm, 2),
            "p75_ppsqm": round(self.p75_ppsqm, 2),
            "radius_m": round(self.radius_m),
            "basis": self.basis,
            "unit": self.unit,
        }
        if self.scope:
            out["scope"] = self.scope
        return out


@dataclass(frozen=True)
class Candidate:
    """One listing to price. `key` is echoed back to match up the results."""
    key: str
    lat: float
    lng: float
    surface: float


def bbox_degrees(lat: float, radius_m: float) -> tuple[float, float]:
    """Half-width of the search box in degrees, (lat, lng)."""
    dlat = radius_m / M_PER_DEG_LAT
    # Guard the pole singularity; irrelevant for France but free.
    dlng = radius_m / (M_PER_DEG_LAT * max(math.cos(math.radians(lat)), 0.01))
    return dlat, dlng


# Several sales can share one address. Ties at the cutoff must select the
# same values for a single listing, a page and the full ranking pool.
SALE_TIEBREAK = "d.date_mutation DESC, d.latitude, d.longitude, d.dim, d.value"


def distance_sql(lat_col: str | float, lng_col: str | float) -> str:
    """Equirectangular distance in metres between a DVF row and a candidate."""
    return (
        f"sqrt("
        f"  pow((d.latitude - {lat_col}) * {M_PER_DEG_LAT}, 2)"
        f"+ pow((d.longitude - {lng_col}) * {M_PER_DEG_LAT}"
        f"      * cos(radians({lat_col})), 2))"
    )


def _values_clause(candidates: Sequence[Candidate]) -> str:
    """Inline VALUES rows.

    Candidates come from a live scrape, so they are not in listings.db yet
    and cannot be joined from there. Every field is coerced to a Python
    float/int before formatting, so nothing user-controlled reaches the SQL
    text — the index, not the listing id, is what identifies a row.
    """
    rows = []
    for i, c in enumerate(candidates):
        rows.append(f"({int(i)}, {float(c.lat)}, {float(c.lng)}, {float(c.surface)})")
    return ", ".join(rows)


# Per basis: the value being compared, the dimension the surface band and the
# comparability fit run on, and which DVF rows are even in the population.
#
# `flag` splits the land population in two without a second query: rows DVF
# itself labels "terrain à bâtir" against every bare-land sale. Both aggregates
# come back and Python picks — see `local_markets_sync`.
_BASIS_SQL: dict[str, dict[str, str]] = {
    BUILT: {
        "value": "d.price_per_sqm",
        "dim": "d.surface_reelle_bati",
        "where": f"""AND d.price_per_sqm BETWEEN {PPSQM_MIN} AND {PPSQM_MAX}
                     AND d.surface_reelle_bati > 0""",
        "flag": "FALSE",
    },
    LAND: {
        "value": "d.valeur_fonciere / d.surface_terrain",
        "dim": "d.surface_terrain",
        # No bâti and no type_local: what DVF records for a plot sold bare. A
        # row carrying a dwelling would bring the building's value with it.
        "where": f"""AND d.surface_terrain > 0
                     AND coalesce(d.surface_reelle_bati, 0) = 0
                     AND d.type_local IS NULL
                     AND d.valeur_fonciere / d.surface_terrain
                         BETWEEN {LAND_PPSQM_MIN} AND {LAND_PPSQM_MAX}""",
        "flag": "d.nature_mutation ILIKE '%terrain à b%tir%'",
    },
    UNIT: {
        "value": "d.valeur_fonciere",
        # No dimension: a garage is priced whole, so there is no band to apply
        # and no surface fit to compute. Comparability rests on proximity.
        "dim": "NULL",
        "where": f"""AND d.type_local = 'Dépendance'
                     AND d.valeur_fonciere
                         BETWEEN {UNIT_PRICE_MIN} AND {UNIT_PRICE_MAX}""",
        "flag": "FALSE",
    },
}


# The cohorts one zone query aggregates in a single scan, as (column suffix,
# condition): the whole population, the banded one, the flagged one, and flagged
# ∩ banded. Which one answers is decided in Python by `_choose_cohort`, so the SQL
# never has to know the fallback rules. `in_band` is a column, not a WHERE clause:
# a band on the rows would change what the multi-lot window counts, and a building
# sold in lots would come back in.
_COHORTS: tuple[tuple[str, Optional[str]], ...] = (
    ("", None),
    ("_b", "in_band"),
    ("_f", "flagged"),
    ("_fb", "flagged AND in_band"),
)
_COHORT_AGG = {
    "n": "count(*)",
    "median": "median(value)",
    "p25": "quantile_cont(value, 0.25)",
    "p75": "quantile_cont(value, 0.75)",
    "dim": "median(dim)",
}
# Result columns, in the order the zone query emits them.
_ZONE_COLUMNS = ["last_year"] + [
    f"{stat}{suffix}" for suffix, _ in _COHORTS for stat in _COHORT_AGG
]


def _cohort_columns(suffix: str, cond: Optional[str]) -> str:
    """The aggregates of one cohort, each named `<stat><suffix>`."""
    filt = f" FILTER (WHERE {cond})" if cond else ""
    return ", ".join(
        f"{agg}{filt} AS {stat}{suffix}" for stat, agg in _COHORT_AGG.items()
    )


def _choose_cohort(r: dict, basis: str, banded: bool) -> tuple[str, Optional[str], bool]:
    """Which cohort answers a zone query, as (column suffix, scope, surface_filtered).

    The steps are tried best first and the first one holding enough sales wins.
    The last step is the answer of last resort, whatever its size: `usable` says
    whether it is enough. For land the order is fixed. A plot and a field differ
    by ~100x in €/m² and a surface by far less, so no surface band may outrank the
    building-plot split.
    """
    plots, fields = "terrain à bâtir", "terrain nu, tous usages"
    steps: list[tuple[str, Optional[str], bool]]
    if basis == LAND:
        steps = [("_fb", plots, True), ("_f", plots, False),
                 ("_b", fields, True), ("", fields, False)]
    elif basis == BUILT:
        steps = [("_b", None, True), ("", None, False)]
    else:
        steps = [("", None, False)]
    if not banded:
        steps = [s for s in steps if not s[2]]
    floor = MIN_SALES_BY_BASIS[basis]
    for suffix, scope, filtered in steps[:-1]:
        if int(r[f"n{suffix}"] or 0) >= floor:
            return suffix, scope, filtered
    return steps[-1]


def zone_prices(
    lat: float,
    lng: float,
    *,
    property_type: Optional[str] = None,
    radius_m: float = 1_000.0,
    surface: Optional[float] = None,
    surface_band: float = DEFAULT_SURFACE_BAND,
) -> dict:
    """What the DVF sales inside `radius_m` of a point actually went for.

    `local_markets_sync` answers "is *this* listing cheap"; this answers "what
    does a m² cost here", which is the question a dossier opens with and the
    only one available before there is any listing to price. Same populations,
    same multi-lot exclusion, same land split: a zone's plots and its fields are
    two markets. The detector bounds the k nearest sales while this reads every
    sale in the radius, so the two agree on who is comparable, not on the exact
    cohort.

    With `surface`, the sales are first bounded to ±`surface_band` of it, on the
    dimension the basis prices: habitable m² for a dwelling, terrain m² for a
    plot. A parking is priced whole and ignores it. The bound is a preference,
    not a filter: when the banded cohort is under the sale floor, the unbanded
    one answers instead, and `surface_filtered` says which happened. Without a
    surface the answer is the unbanded one, as it has always been.
    """
    from .opendata import _open_duckdb

    basis = basis_for(property_type)
    b = _BASIS_SQL[basis]
    dlat, dlng = bbox_degrees(lat, radius_m)
    dist = distance_sql(float(lat), float(lng))
    type_local = DVF_TYPE_LOCAL.get(property_type or "", None)
    type_filter = (
        f"AND d.type_local = '{type_local}'" if type_local and basis == BUILT else ""
    )
    # The bounds are the caller's number: they go in as `?` parameters, never into
    # the SQL text, and only a basis with a dimension can be bounded at all.
    target = float(surface) if surface and surface > 0 and basis != UNIT else None
    bounds = surface_bounds(target, surface_band) if target is not None else None
    in_band = f"({b['dim']} BETWEEN ? AND ?)" if bounds is not None else "TRUE"
    cols = ", ".join(_cohort_columns(suffix, cond) for suffix, cond in _COHORTS)
    sql = f"""
        WITH near AS (
            SELECT {b['value']} AS value, {b['dim']} AS dim, {b['flag']} AS flagged,
                   {in_band} AS in_band,
                   d.year,
                   count(*) OVER (PARTITION BY {_MUTATION_KEY}) AS lots
            FROM dvf d
            WHERE d.latitude BETWEEN ? AND ? AND d.longitude BETWEEN ? AND ?
              AND {dist} <= {float(radius_m)}
              {b['where']}
              {type_filter}
        ), clean AS (SELECT * FROM near WHERE lots = 1)
        SELECT max(year) AS last_year, {cols}
        FROM clean
    """
    # The band's `?` come first: they sit in the SELECT list, before the WHERE.
    params = [*(bounds or ()), lat - dlat, lat + dlat, lng - dlng, lng + dlng]
    with closing(_open_duckdb()) as con:
        row = con.execute(sql, params).fetchone()
    r = dict(zip(_ZONE_COLUMNS, row, strict=True))

    suffix, scope, filtered = _choose_cohort(r, basis, banded=bounds is not None)
    c = {stat: r[f"{stat}{suffix}"] for stat in _COHORT_AGG}
    # The same population before the band, so a caller can see what it removed.
    n_unbanded = r["n_f"] if suffix in ("_f", "_fb") else r["n"]
    return {
        "basis": basis,
        "unit": UNIT_LABEL[basis],
        "scope": scope,
        "n_sales": int(c["n"] or 0),
        "n_sales_unbanded": int(n_unbanded or 0),
        "radius_m": round(radius_m),
        "median": round(c["median"], 2) if c["median"] else None,
        "p25": round(c["p25"], 2) if c["p25"] else None,
        "p75": round(c["p75"], 2) if c["p75"] else None,
        "median_surface": round(c["dim"], 1) if c["dim"] else None,
        "last_year": int(r["last_year"]) if r["last_year"] else None,
        "usable": int(c["n"] or 0) >= MIN_SALES_BY_BASIS[basis],
        "surface_target": round(target, 1) if target is not None else None,
        "surface_band": (
            [round(bounds[0], 1), round(bounds[1], 1)]
            if filtered and bounds is not None else None
        ),
        "surface_filtered": filtered,
    }


# ------------------------------------------------------------------ trend
#
# The price around an address year by year: the listing page's « Tendance du
# quartier ». Same rules as the verdict on who is comparable (basis, DVF type,
# multi-lot exclusion, surface band), read over a disc instead of the k nearest
# sales: sixty sales spread over ten years are six a year, too few for a median.

# The discs tried, smallest first: the neighbourhood, then wider where sales are
# rare. Never past the reach of the verdict (`DEFAULT_MAX_RADIUS_M`): beyond it
# the curve would describe a market the listing is not judged against.
TREND_RADII_M = (1_000.0, 2_000.0, DEFAULT_MAX_RADIUS_M)

# Two years make a difference, not a trend: a curve needs three points.
TREND_MIN_YEARS = 3

BUILDING_PLOTS, BARE_LAND = "terrain à bâtir", "terrain nu, tous usages"


def yearly_prices(
    lat: float,
    lng: float,
    *,
    property_type: Optional[str] = None,
    bounds: Optional[tuple[float, float]] = None,
    radii: Sequence[float] = TREND_RADII_M,
) -> list[dict]:
    """The DVF sales around a point, counted and summed up per year and per disc.

    One row per (radius, year) holding at least one sale: `n` and `median` over
    the basis's population, `n_f` and `median_f` over its flagged subset (the
    building plots of a land basis, empty otherwise). `bounds` keeps the sales
    whose dimension (habitable m² for a dwelling, terrain m² for a plot) falls
    inside it; a parking has none, and must not be given any.
    """
    from .opendata import _open_duckdb

    basis = basis_for(property_type)
    b = _BASIS_SQL[basis]
    reach = max(radii)
    dlat, dlng = bbox_degrees(lat, reach)
    # equivalent mutant: no made-up key is in DVF_TYPE_LOCAL, "" no more than another
    type_local = DVF_TYPE_LOCAL.get(property_type or "")
    # equivalent mutant: SQL keywords and column names are case-insensitive
    type_filter = "AND d.type_local = ?" if type_local and basis == BUILT else ""
    band_filter = f"AND {b['dim']} BETWEEN ? AND ?" if bounds else ""
    discs = ", ".join(f"({float(r)})" for r in radii)
    sql = f"""
        WITH near AS (
            SELECT {b['value']} AS value, {b['flag']} AS flagged, d.year,
                   {distance_sql('?', '?')} AS dist_m,
                   count(*) OVER (PARTITION BY {_MUTATION_KEY}) AS lots
            FROM dvf d
            WHERE d.latitude BETWEEN ? AND ? AND d.longitude BETWEEN ? AND ?
              {b['where']}
              {type_filter}
              {band_filter}
        ), clean AS (SELECT * FROM near WHERE lots = 1)
        SELECT r.radius, c.year, count(*) AS n, median(c.value) AS median,
               count(*) FILTER (WHERE c.flagged) AS n_f,
               median(c.value) FILTER (WHERE c.flagged) AS median_f
        FROM clean c JOIN (VALUES {discs}) AS r(radius) ON c.dist_m <= r.radius
        WHERE c.year IS NOT NULL
        GROUP BY r.radius, c.year
        ORDER BY r.radius, c.year
    """
    # The distance's three `?` sit in the SELECT list, before the WHERE's.
    params: list = [lat, lng, lat, lat - dlat, lat + dlat, lng - dlng, lng + dlng]
    if type_filter:
        params.append(type_local)
    if bounds:
        params += bounds
    with closing(_open_duckdb()) as con:
        rows = con.execute(sql, params).fetchall()
    return [
        {"radius": radius, "year": year, "n": n, "median": median, "n_f": n_f, "median_f": median_f}
        for radius, year, n, median, n_f, median_f in rows
    ]


def _year_series(by_year: dict[int, tuple[int, Optional[float]]], floor: int) -> list[dict]:
    """Every year from the first sale to the last, in order. A year under `floor`
    sales keeps its count and loses its median: the median of three sales is
    three sellers' prices, not a market's."""
    if not by_year:
        return []
    out = []
    for year in range(min(by_year), max(by_year) + 1):
        n, median = by_year.get(year, (0, None))
        out.append({
            "year": year, "n": n,
            "median": round(median, 2) if median is not None and n >= floor else None,
        })
    return out


def price_trend(
    lat: float,
    lng: float,
    *,
    property_type: Optional[str] = None,
    surface: Optional[float] = None,
    surface_band: float = DEFAULT_SURFACE_BAND,
) -> Optional[dict]:
    """How the price around a point moved, year by year, or None without enough
    sales to say.

    The smallest disc of `TREND_RADII_M` whose years hold a median at least
    `TREND_MIN_YEARS` times answers; a year counts once it holds the sales the
    verdict itself asks of a cohort (`MIN_SALES_BY_BASIS`). For land the
    building plots are tried at every radius before bare land of any use, for
    the reason `_choose_cohort` gives: the two differ by ~100x in €/m², a wider
    disc by far less. `change_pct` runs from the first year with a median to
    the last.
    """
    basis = basis_for(property_type)
    floor = MIN_SALES_BY_BASIS[basis]
    # Bounded like the verdict's cohort: ±`surface_band` of the listing's own
    # dimension. A parking is priced whole, so it has nothing to bound.
    bounds = (
        surface_bounds(surface, surface_band)
        if surface is not None and surface > 0 and basis != UNIT else None
    )
    rows = yearly_prices(lat, lng, property_type=property_type, bounds=bounds)
    cohorts: list[tuple[str, Optional[str]]] = (
        [("_f", BUILDING_PLOTS), ("", BARE_LAND)] if basis == LAND else [("", None)]
    )
    for suffix, scope in cohorts:
        for radius in TREND_RADII_M:
            years = _year_series(
                {int(r["year"]): (int(r[f"n{suffix}"]), r[f"median{suffix}"])
                 for r in rows if r["radius"] == radius and r[f"n{suffix}"]},
                floor,
            )
            known = [y for y in years if y["median"] is not None]
            if len(known) < TREND_MIN_YEARS:
                continue
            first, last = known[0], known[-1]
            return {
                "basis": basis,
                "unit": UNIT_LABEL[basis],
                "scope": scope,
                "radius_m": round(radius),
                "min_sales": floor,
                "surface_band": [round(v, 1) for v in bounds] if bounds else None,
                "years": years,
                "from_year": first["year"],
                "to_year": last["year"],
                "change_pct": round((last["median"] / first["median"] - 1) * 100, 1),
            }
    return None


def population_sql(basis: str) -> dict[str, str]:
    """The value, dimension and population filter of a basis, for callers that
    need to list the same sales this module scores against.

    Shared rather than restated: a dossier that listed a different population
    from the one behind the score is the contradiction this project already fixed
    once at cell level. Every expression is written against the alias `d`.
    """
    return dict(_BASIS_SQL[basis])


# One group in _pick's column order, repeated for building plots on land.
_NEAREST_STATS = (
    "count(*)", "median(value)", "quantile_cont(value, 0.25)", "quantile_cont(value, 0.75)",
    "max(dist_m)", "list(value)", "list(dim)",
)


def _query(
    candidates: Sequence[Candidate],
    *,
    basis: str,
    type_local: Optional[str],
    k: int,
    near_m: float = GRID_M,
) -> str:
    """One statement: clean the DVF rows near the batch, then rank the k
    nearest per candidate and aggregate. `clean` is evaluated once for the
    whole batch rather than per candidate.

    In a town the k nearest are a few streets away, and pairing every candidate
    with every sale of its search box was most of the time of a ranked page. So
    the sales within `near_m` are paired first, through a grid of that step: a
    candidate with k of them has all its k nearest there. Only the others are
    paired with the whole box. The cohorts are the same either way.

    Only land needs a second ranking to find the nearest building plots
    even when they fall outside the k nearest plots overall.
    """
    b = _BASIS_SQL[basis]
    # equivalent mutant: DuckDB resolves C.LAT and c.lat to the same column
    dist = distance_sql("c.lat", "c.lng")
    type_filter = (
        f"AND d.type_local = '{type_local}'" if type_local and basis == BUILT else ""
    )
    # A garage has no comparable surface, so the band is dropped rather than
    # applied to a NULL — which would join nothing at all.
    # `d.dim` here, not the raw column: by this point `d` is the `clean` CTE,
    # which exposes the basis's dimension under that one name.
    band = "" if b["dim"] == "NULL" else (
        "AND d.dim BETWEEN c.dim * (1 - ?) AND c.dim * (1 + ?)"
    )
    # Grid steps in degrees, a hair over `near_m` for every candidate, so the
    # sales within `near_m` are all in its cell or one of the eight around it.
    step_lat, step_lng = bbox_degrees(
        # equivalent mutant: a wider step only pairs more sales before the radius cuts them
        max(abs(c.lat) for c in candidates), near_m * 1.001
    )
    enough = f"count(*) >= {int(k)}"
    order = f"d.dist_m, {SALE_TIEBREAK}"
    nearest = f"rn <= {int(k)}"
    plot_rank = ""
    agg = ", ".join(_NEAREST_STATS)
    if basis == LAND:
        enough += f" AND count(*) FILTER (WHERE flagged) >= {int(k)}"
        plot_rank = f", row_number() OVER (PARTITION BY d.cid, d.flagged ORDER BY {order}) AS rn_flag"
        building = f"flagged AND rn_flag <= {int(k)}"
        agg = ", ".join(f"{fn} FILTER (WHERE {cond})"
                        for cond in (nearest, building) for fn in _NEAREST_STATS)
        nearest = f"{nearest} OR ({building})"
    # DuckDB infers DECIMAL for the VALUES literals. Convert each candidate
    # once instead of repeating the casts for every nearby sale in the join.
    return f"""
        WITH cand AS MATERIALIZED (
            SELECT cid, lat::DOUBLE AS lat, lng::DOUBLE AS lng, dim::DOUBLE AS dim
            FROM (VALUES {_values_clause(candidates)}) AS v(cid, lat, lng, dim)
        ),
        near AS (
            SELECT d.latitude, d.longitude, d.date_mutation,
                   {b['value']} AS value,
                   {b['dim']}   AS dim,
                   {b['flag']}  AS flagged,
                   count(*) OVER (PARTITION BY {_MUTATION_KEY}) AS lots
            FROM dvf d
            WHERE d.latitude  BETWEEN ? AND ?
              AND d.longitude BETWEEN ? AND ?
              {b['where']}
              {type_filter}
        ),
        clean AS MATERIALIZED (SELECT * FROM near WHERE lots = 1),
        gridded AS (
            SELECT *, floor(latitude / {step_lat}) AS gy, floor(longitude / {step_lng}) AS gx
            FROM clean
        ),
        around AS (
            SELECT cid, lat, lng, dim,
                   floor(lat / {step_lat}) + y AS gy, floor(lng / {step_lng}) + x AS gx
            FROM cand, range(-1, 2) AS ys(y), range(-1, 2) AS xs(x)
        ),
        close_by AS MATERIALIZED (
            SELECT c.cid, d.*, {dist} AS dist_m
            FROM around c
            JOIN gridded d ON d.gy = c.gy AND d.gx = c.gx
            WHERE {dist} <= {float(near_m)}
              {band}
        ),
        served AS (SELECT cid FROM close_by GROUP BY cid HAVING {enough}),
        pairs AS (
            SELECT cid, latitude, longitude, date_mutation, value, dim, flagged, dist_m
            FROM close_by WHERE cid IN (SELECT cid FROM served)
            UNION ALL
            SELECT c.cid, d.latitude, d.longitude, d.date_mutation, d.value, d.dim,
                   d.flagged, {dist} AS dist_m
            FROM (SELECT * FROM cand WHERE cid NOT IN (SELECT cid FROM served)) c
            JOIN clean d
              ON d.latitude  BETWEEN c.lat - ? AND c.lat + ?
             AND d.longitude BETWEEN c.lng - ? AND c.lng + ?
             {band}
        ),
        ranked AS (
            SELECT d.cid, d.value, d.dim, d.flagged, d.dist_m,
                   row_number() OVER (PARTITION BY d.cid ORDER BY {order}) AS rn{plot_rank}
            FROM pairs d
        )
        SELECT cid, {agg}
        FROM ranked
        WHERE {nearest}
        GROUP BY cid
    """


def local_markets_sync(
    candidates: Sequence[Candidate],
    *,
    property_type: Optional[str] = None,
    only_keys: Optional[set[str]] = None,
    k: int = DEFAULT_K,
    radius_m: float = DEFAULT_MAX_RADIUS_M,
    surface_band: float = DEFAULT_SURFACE_BAND,
) -> dict[str, LocalMarket]:
    """Map candidate key → LocalMarket, for the candidates that have enough
    nearby sales. Keys missing from the result have no local reference and
    the caller should fall back to the commune cohort.

    One query for the whole batch — per-candidate queries would re-scan the
    DVF table once per listing.
    """
    from .opendata import _open_duckdb

    basis = basis_for(property_type)
    # A dwelling and a plot are unusable without their dimension; a garage is
    # priced whole, so demanding one would throw every parking away.
    usable = [
        c for c in candidates
        if c.lat and c.lng and (basis == UNIT or (c.surface and c.surface > 0))
    ]
    # Keep the original batch latitude and bounds even when only some scores are needed.
    selected = usable if only_keys is None else [c for c in usable if c.key in only_keys]
    if not selected:
        return {}

    type_local = DVF_TYPE_LOCAL.get(property_type or "", None)
    reach = max(radius_m, GRID_M)
    dlat, dlng = bbox_degrees(
        sum(c.lat for c in usable) / len(usable), reach
    )
    # Half the reach at most: the disc searched first stays inside the box.
    sql = _query(selected, basis=basis, type_local=type_local, k=k,
                 # equivalent mutant: a smaller disc is inside the box too, and finds the same cohorts
                 near_m=min(GRID_M, reach / 2))
    # Outer box covering the whole batch (cheap pre-filter for the mutation
    # window), then the per-candidate box inside the join.
    band = [] if basis == UNIT else [surface_band, surface_band]
    params = [
        min(c.lat for c in usable) - dlat, max(c.lat for c in usable) + dlat,
        min(c.lng for c in usable) - dlng, max(c.lng for c in usable) + dlng,
        *band,
        dlat, dlat, dlng, dlng,
        *band,
    ]

    with closing(_open_duckdb()) as con:
        rows = con.execute(sql, params).fetchall()

    out: dict[str, LocalMarket] = {}
    for row in rows:
        lm = _pick(row, basis)
        if lm and lm.usable:
            out[selected[int(row[0])].key] = lm
    return out


def _pick(row: tuple, basis: str) -> Optional[LocalMarket]:
    """One result row → the LocalMarket to score against.

    For land the query returns two cohorts: every bare-land sale nearby, and
    the subset DVF calls "terrain à bâtir". The narrow one wins whenever it is
    big enough, because farmland and a serviced plot differ by two orders of
    magnitude and their median together means nothing. When it is not, the wide
    cohort is used and `scope` says so — a caller can then decide whether to
    trust it.
    """
    _, n, med, p25, p75, rmax, sample, dims, *plots = row
    scope = None
    if basis == LAND:
        if plots[0] >= MIN_SALES_BY_BASIS[LAND]:
            n, med, p25, p75, rmax, sample, dims = plots
            scope = "terrain à bâtir"
        else:
            scope = "terrain nu, tous usages"
    if not n:
        return None
    return LocalMarket(
        n=int(n),
        median_ppsqm=float(med or 0.0),
        p25_ppsqm=float(p25 or 0.0),
        p75_ppsqm=float(p75 or 0.0),
        radius_m=float(rmax or 0.0),
        sample=[float(x) for x in (sample or [])],
        surfaces=[float(x) for x in (dims or []) if x is not None],
        basis=basis,
        scope=scope,
    )


async def local_markets(
    candidates: Sequence[Candidate],
    *,
    property_type: Optional[str] = None,
    k: int = DEFAULT_K,
    radius_m: float = DEFAULT_MAX_RADIUS_M,
    surface_band: float = DEFAULT_SURFACE_BAND,
) -> dict[str, LocalMarket]:
    """Async wrapper — DuckDB is synchronous: inline, a scan would stall the event loop."""
    try:
        return await asyncio.to_thread(
            local_markets_sync, candidates,
            property_type=property_type, k=k,
            radius_m=radius_m, surface_band=surface_band,
        )
    except Exception as e:
        # No local DVF file, unreadable DB, schema drift — the detector still
        # works off the commune cohort, so this must never be fatal.
        log.warning("local market lookup failed (%s: %s) — falling back to commune",
                    type(e).__name__, e)
        return {}
