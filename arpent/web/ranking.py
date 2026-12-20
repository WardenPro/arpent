"""Map ranking for property listings and cars.

The statistical models live in :mod:`arpent.scoring` and
:mod:`arpent.hedonic`. This module fetches comparable listings and
adapts those models to the map's JSON fields.
"""
from __future__ import annotations

import logging
import statistics
import time
from collections import defaultdict
from collections.abc import Iterator
from typing import Any, Optional

from .. import hedonic, market, scoring
from ..duck import query

log = logging.getLogger(__name__)


def score_rows(rows: list[dict]) -> dict[str, dict]:
    """Ranking fields per listing id, each row against the right market.

    Rentals are deliberately absent: their reference would be a rent, and DVF
    holds sale prices. Scoring them against DVF is not a rough answer, it is a
    100 % "discount" on every single one.
    """
    out: dict[str, dict] = {}
    immo = [r for r in rows if r.get("kind") == "for_sale"]
    cars = [r for r in rows if r.get("kind") == "car"]
    if immo:
        out.update(score_batch(immo))
    if cars:
        out.update(score_cars_batch(cars))
    return out


def score_batch(rows: list[dict]) -> dict[str, dict]:
    """Listing id → ranking fields, for the rows that have a local reference."""
    return {r["id"]: score_one(r, lm) for r, lm in _property_markets(rows)}


def property_discounts(rows: list[dict]) -> tuple[dict[str, dict], dict[str, market.LocalMarket]]:
    """Rank by the displayed discount and keep the same DVF references for the page."""
    discounts = {}
    markets = {}
    for r, lm in _property_markets(rows):
        value = scoring.property_value(r["price"], r.get("surface"), lm.basis)
        pct = scoring.property_discount_pct(value, lm.median_ppsqm)
        discounts[r["id"]] = {"decote_pct": round(pct, 1)}
        markets[r["id"]] = lm
    return discounts, markets


def _property_markets(
    rows: list[dict], only_keys: Optional[set[str]] = None,
) -> Iterator[tuple[dict, market.LocalMarket]]:
    """Pair each property with its local reference, when available.

    Grouped by property_type because the DVF cohort is filtered on
    `type_local`: pricing a house against flats is the geography bug this
    project already fixed once, one level up. The type also picks the pricing
    *basis* — a plot is compared per m² of terrain, a garage per unit — so a
    parking with no surface is still gradeable while a flat without one is not.
    """
    by_type: dict[Optional[str], list[dict]] = defaultdict(list)
    for r in rows:
        if not (r.get("price") and r.get("lat") and r.get("lng")) or scoring.sale_warning(r):
            continue
        needs_surface = market.basis_for(r.get("property_type")) != market.UNIT
        if needs_surface and not (r.get("surface") or 0) > 0:
            continue
        by_type[r.get("property_type")].append(r)

    for ptype, group in by_type.items():
        candidates = [
            market.Candidate(key=r["id"], lat=r["lat"], lng=r["lng"],
                             surface=r.get("surface") or 0.0)
            for r in group
        ]
        try:
            local = market.local_markets_sync(candidates, property_type=ptype, only_keys=only_keys)
        except Exception as e:  # a missing DVF file must not blank the map
            log.warning("local market lookup failed (%s: %s)", type(e).__name__, e)
            continue
        for r in group:
            lm = local.get(r["id"])
            if lm:
                yield r, lm


def property_estimates(
    rows: list[dict], only_keys: Optional[set[str]],
) -> dict[str, tuple[market.LocalMarket, scoring.Grade]]:
    """The score before text penalties is an upper bound on the final score."""
    return {r["id"]: (lm, _property_grade(r, lm)) for r, lm in _property_markets(rows, only_keys)}


def _property_grade(row: dict, lm: market.LocalMarket) -> scoring.Grade:
    return scoring.grade_property(
        price=row["price"],
        surface=row.get("surface") or 0.0,
        basis=lm.basis,
        cohort_values=lm.sample,
        cohort_surfaces=lm.surfaces,
        radius_m=lm.radius_m,
        cohort_median=lm.median_ppsqm,
        dpe=row.get("dpe"),
    )


def score_one(row: dict, lm: market.LocalMarket, estimate: Optional[scoring.Grade] = None) -> dict:
    """Finish the same property grade as detect.immo and format it for the map."""
    text = f"{row.get('title') or ''} {row.get('description') or ''}"
    g = scoring.with_property_text(estimate or _property_grade(row, lm), lm.basis, text)
    return {"price_per_sqm": round(g.value, 2), **_grade_fields(g), "market": lm.as_dict()}


def _grade_fields(g: scoring.Grade) -> dict:
    """Keep the map's rounding separate from the MCP tool's."""
    return {
        "score": round(g.score, 4),
        "robust_z": round(g.z, 2) if g.z is not None else None,
        "decote_pct": round(g.decote_pct, 1),
        "confidence": g.confidence,
        "confidence_raw": round(g.confidence_raw, 3),
        "comparability": round(g.comparability, 3),
        "penalties": scoring.explain(g.penalties),
    }


# ------------------------------------------------------------------- cars
#
# Cars have no DVF. The map uses asking prices nationwide: a Clio's price
# barely moves across France, while a flat's doubles across one city.

CAR_COHORT_K = 20            # cohort size per listing, as in the MCP tool
CAR_COHORT_MIN = 5           # below this the median means nothing
CAR_POOL_LIMIT = 20_000      # ceiling on the pool query
CAR_POOL_DAYS = 90           # a two-year-old asking price is not a reference


def car_pool(brands: list[str]) -> list[dict]:
    """Every gradeable car ad of these folded brands, in one query.

    The SQL fold is a prefilter, not the grouping key: it narrows 200 000 rows
    to the handful of brands on screen, and `hedonic.model_key` decides what is
    comparable to what.
    """
    if not brands:
        return []
    since = int(time.time()) - CAR_POOL_DAYS * 86400
    holes = ",".join("?" * len(brands))
    return query(
        f"""SELECT id, brand, model, price, year, mileage_km
            FROM lbc.listings
            WHERE kind = 'car' AND removed_at IS NULL
              AND price > 0 AND year IS NOT NULL AND mileage_km IS NOT NULL
              AND last_seen_at >= ?
              AND strip_accents(lower(coalesce(brand, ''))) IN ({holes})
            ORDER BY last_seen_at DESC LIMIT {CAR_POOL_LIMIT}""",
        (since, *brands),
    )


def _cohort_of(row: dict, by_model: dict, by_brand: dict) -> tuple[list[dict], str]:
    """The pool this car is priced against, and how wide it had to go.

    Model first — a 208 is not a 3008 — and brand only when the model cohort is
    too thin to hold a median.
    """
    bkey, mkey = hedonic.model_key(row)
    same_model = [c for c in by_model.get((bkey, mkey), []) if c["id"] != row["id"]]
    if mkey and len(same_model) >= CAR_COHORT_MIN:
        return same_model, "model"
    return [c for c in by_brand.get(bkey, []) if c["id"] != row["id"]], "brand"


def score_cars_batch(rows: list[dict]) -> dict[str, dict]:
    """Listing id → ranking fields, for the cars that have a usable cohort."""
    gradeable = [
        r for r in rows
        if r.get("price") and r.get("year") and r.get("mileage_km")
    ]
    if not gradeable:
        return {}
    try:
        wanted = {hedonic.model_key(r) for r in gradeable}
        pool = car_pool(sorted({brand for brand, _ in wanted if brand}))
    except Exception as e:  # a locked or missing cache must not blank the map
        log.warning("car cohort lookup failed (%s: %s)", type(e).__name__, e)
        return {}

    by_model: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_brand: dict[str, list[dict]] = defaultdict(list)
    for car in pool:
        key = hedonic.model_key(car)
        if key in wanted:
            by_model[key].append(car)
        # A rare model still needs every car of the brand as a fallback.
        by_brand[key[0]].append(car)
    fits = hedonic.fit_groups(by_model)

    out: dict[str, dict] = {}
    for row in gradeable:
        fit = fits.get(hedonic.model_key(row))
        if fit:
            out[row["id"]] = score_one_car_fit(row, fit)
            continue
        cohort_pool, scope = _cohort_of(row, by_model, by_brand)
        if len(cohort_pool) < CAR_COHORT_MIN:
            continue
        spans = _spans(cohort_pool)
        cohort = sorted(
            cohort_pool, key=lambda c: _car_distance(row, c, cohort_pool, spans),
        )[:CAR_COHORT_K]
        out[row["id"]] = score_one_car(row, cohort, scope)
    return out


def score_one_car_fit(row: dict, fit: hedonic.Fit) -> dict:
    """Ranking fields for one car against a fitted price model.

    Same factors and same formula as the median path — only the reference
    changes, from "the median of 20 similar ads" to "what this model predicts
    for this year and this mileage". `market.model` says which one produced the
    numbers, because the two are not comparable across listings.
    """
    price = float(row["price"])
    expected = fit.expected(row["year"], row["mileage_km"], row.get("fuel"),
                            row.get("gearbox"))
    z = fit.residual_z(price, expected)
    grade = scoring.grade_car(
        price=price, year=row["year"], mileage_km=row["mileage_km"], reference=expected, z=z,
        cohort_size=fit.n, prices=fit.prices, years=fit.years, kms=fit.kms,
        text=f"{row.get('title') or ''} {row.get('description') or ''}",
    )
    low, high = fit.price_interval(expected)
    return {
        **_grade_fields(grade),
        "market": {
            "scope": "model",
            "n_sales": fit.n,
            "expected_price": round(expected),
            "expected_low": round(low),
            "expected_high": round(high),
            # Kept under the median_* names the median path uses, so a client
            # reading "the reference price" does not need to branch first.
            "median_price": round(expected),
            "p25_price": round(low),
            "p75_price": round(high),
            "median_year": round(_median_of(fit.years), 1),
            "median_mileage": round(_median_of(fit.kms)),
            **fit.as_dict(),
        },
    }


def _median_of(xs: list) -> float:
    return scoring.median([float(x) for x in xs]) if xs else 0.0


def _spans(pool: list[dict]) -> tuple[float, float]:
    """(year span, mileage span) of a pool — the normalisers of the distance."""
    years = [c["year"] for c in pool]
    kms = [c["mileage_km"] for c in pool]
    return (
        float(max(max(years) - min(years), 1)),
        float(max(max(kms) - min(kms), 1)),
    )


def _car_distance(
    row: dict, other: dict, pool: list[dict],
    spans: Optional[tuple[float, float]] = None,
) -> float:
    """Normalised (year, mileage) distance — the same metric as the MCP tool.

    Normalised over the pool rather than in absolute units: a year and a
    kilometre are not comparable numbers, and without the spans the mileage
    term drowns the year one by four orders of magnitude.
    """
    y_span, k_span = spans if spans is not None else _spans(pool)
    dy = (row["year"] - other["year"]) / y_span
    dk = (row["mileage_km"] - other["mileage_km"]) / k_span
    return (dy * dy + dk * dk) ** 0.5


def score_one_car(row: dict, cohort: list[dict], scope: str) -> dict:
    """Ranking fields for one car against its cohort — mirrors the car branch of
    `detect_underpriced_cars`, factor for factor."""
    prices = [c["price"] for c in cohort]
    years = [c["year"] for c in cohort]
    kms = [c["mileage_km"] for c in cohort]
    median = scoring.median(prices)
    grade = scoring.grade_car(
        price=row["price"], year=row["year"], mileage_km=row["mileage_km"],
        reference=median, z=scoring.robust_z(row["price"], prices),
        cohort_size=len(cohort), prices=prices, years=years, kms=kms,
        text=f"{row.get('title') or ''} {row.get('description') or ''}",
    )
    quartiles = statistics.quantiles(prices, n=4) if len(prices) > 3 else None
    return {
        **_grade_fields(grade),
        "market": {
            "model": "knn_median",
            "scope": scope,
            "n_sales": len(cohort),
            "median_price": round(median, 0),
            "p25_price": round(quartiles[0], 0) if quartiles else None,
            "p75_price": round(quartiles[2], 0) if quartiles else None,
            "median_year": round(scoring.median(years), 1),
            "median_mileage": round(scoring.median(kms)),
        },
    }


def comparable_cars(row: dict, limit: int = 40) -> list[dict]:
    """The ads this car was priced against, nearest first — the car equivalent
    of `nearby_sales`, and filtered the same way as the cohort so the list and
    the score come from one population."""
    bkey, mkey = hedonic.model_key(row)
    if not bkey:
        return []
    since = int(time.time()) - CAR_POOL_DAYS * 86400
    scope_sql = "AND strip_accents(lower(coalesce(model, ''))) = ?" if mkey else ""
    params: list[Any] = [since, bkey]
    if mkey:
        params.append(mkey)
    pool = query(
        f"""SELECT id, title, url, price, year, mileage_km, fuel, gearbox,
                   city, seller_kind
            FROM lbc.listings
            WHERE kind = 'car' AND removed_at IS NULL
              AND price > 0 AND year IS NOT NULL AND mileage_km IS NOT NULL
              AND last_seen_at >= ?
              AND strip_accents(lower(coalesce(brand, ''))) = ?
              {scope_sql}
            ORDER BY last_seen_at DESC LIMIT {CAR_POOL_LIMIT}""",
        tuple(params),
    )
    others = [c for c in pool if c["id"] != row["id"]]
    if not others or not (row.get("year") and row.get("mileage_km")):
        return others[:limit]
    spans = _spans(others)
    return sorted(others, key=lambda c: _car_distance(row, c, others, spans))[:limit]
