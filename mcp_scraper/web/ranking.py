"""Map ranking for property listings and cars.

The statistical models live in :mod:`mcp_scraper.scoring` and
:mod:`mcp_scraper.hedonic`. This module fetches comparable listings and
adapts those models to the map's JSON fields.
"""
from __future__ import annotations

import logging
import statistics
import time
from collections import defaultdict
from typing import Any, Optional

from .. import hedonic, market, scoring
from ..duck import query
from ..text import fold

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
    """Listing id → ranking fields, for the rows that have a local reference.

    Grouped by property_type because the DVF cohort is filtered on
    `type_local`: pricing a house against flats is the geography bug this
    project already fixed once, one level up. The type also picks the pricing
    *basis* — a plot is compared per m² of terrain, a garage per unit — so a
    parking with no surface is still gradeable while a flat without one is not.
    """
    by_type: dict[Optional[str], list[dict]] = defaultdict(list)
    for r in rows:
        if not (r.get("price") and r.get("lat") and r.get("lng")):
            continue
        needs_surface = market.basis_for(r.get("property_type")) != market.UNIT
        if needs_surface and not (r.get("surface") or 0) > 0:
            continue
        by_type[r.get("property_type")].append(r)

    out: dict[str, dict] = {}
    for ptype, group in by_type.items():
        candidates = [
            market.Candidate(key=r["id"], lat=r["lat"], lng=r["lng"],
                             surface=r.get("surface") or 0.0)
            for r in group
        ]
        try:
            local = market.local_markets_sync(candidates, property_type=ptype)
        except Exception as e:  # a missing DVF file must not blank the map
            log.warning("local market lookup failed (%s: %s)", type(e).__name__, e)
            continue
        for r in group:
            lm = local.get(r["id"])
            if lm:
                out[r["id"]] = score_one(r, lm)
    return out


def score_one(row: dict, lm: market.LocalMarket) -> dict:
    """Map payload for one listing graded against its cohort.

    The model itself is `scoring.grade_property` — shared with
    `detect.immo`, which is the only way the map and the MCP tool actually
    cannot disagree. Everything here is presentation.
    """
    g = scoring.grade_property(
        price=row["price"],
        surface=row.get("surface") or 0.0,
        basis=lm.basis,
        cohort_values=lm.sample,
        cohort_surfaces=lm.surfaces,
        radius_m=lm.radius_m,
        cohort_median=lm.median_ppsqm,
        text=f"{row.get('title') or ''} {row.get('description') or ''}",
        dpe=row.get("dpe"),
    )
    return {
        "price_per_sqm": round(g.value, 2),
        "score": round(g.score, 4),
        "robust_z": round(g.z, 2) if g.z is not None else None,
        "decote_pct": round(g.decote_pct, 1),
        "confidence": g.confidence,
        "confidence_raw": round(g.confidence_raw, 3),
        "comparability": round(g.comparability, 3),
        "penalties": scoring.explain(g.penalties),
        "market": lm.as_dict(),
    }


# ------------------------------------------------------------------- cars
#
# A car has no DVF: there is no notarial record of what one actually sold for,
# only what sellers ask. So the reference is the median of the k most similar
# ads — same model, nearest in (year, mileage) — exactly the cohort
# `detect_underpriced_cars` builds, so the map and the MCP tool cannot
# disagree about the same car.
#
# The cohort is national, not local: a Clio's price barely moves across
# France, while a flat's doubles across one city. Nothing here filters on
# distance for that reason.

CAR_COHORT_K = 20            # cohort size per listing, as in the MCP tool
CAR_COHORT_MIN = 5           # below this the median means nothing
CAR_POOL_LIMIT = 20_000      # ceiling on the pool query
CAR_POOL_DAYS = 90           # a two-year-old asking price is not a reference


def _car_key(row: dict) -> tuple[str, str]:
    """Folded (brand, model) — "Citroën C3" and "citroen c3" are one car.

    `text.fold` on both sides of the grouping, never SQL's `strip_accents`: the
    two agree on every real brand name, but only one of them can be the
    authority on what counts as the same model.
    """
    return fold(row.get("brand")), fold(row.get("model"))


def car_pool(brands: list[str]) -> list[dict]:
    """Every gradeable car ad of these folded brands, in one query.

    The SQL fold is a prefilter, not the grouping key: it narrows 200 000 rows
    to the handful of brands on screen, and `_car_key` decides what is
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
    bkey, mkey = _car_key(row)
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
        pool = car_pool(sorted({_car_key(r)[0] for r in gradeable if _car_key(r)[0]}))
    except Exception as e:  # a locked or missing cache must not blank the map
        log.warning("car cohort lookup failed (%s: %s)", type(e).__name__, e)
        return {}

    by_model: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_brand: dict[str, list[dict]] = defaultdict(list)
    for c in pool:
        bkey, mkey = _car_key(c)
        by_model[(bkey, mkey)].append(c)
        by_brand[bkey].append(c)

    # One price model per (brand, model) the pool can support. A fit prices the
    # exact car — mileage and age included — where the k-nearest median prices
    # the middle of a neighbourhood of cars (see mcp_scraper.hedonic).
    fits = hedonic.fits_by_model([
        {**c, "brand": c.get("brand"), "model": c.get("model")} for c in pool
    ])

    out: dict[str, dict] = {}
    for row in gradeable:
        fit = fits.get(_car_key(row))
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


def score_one_car_fit(row: dict, fit: Any) -> dict:
    """Ranking fields for one car against a fitted price model.

    Same factors and same formula as the median path — only the reference
    changes, from "the median of 20 similar ads" to "what this model predicts
    for this year and this mileage". `market.model` says which one produced the
    numbers, because the two are not comparable across listings.
    """
    price = float(row["price"])
    expected = fit.expected(row["year"], row["mileage_km"], row.get("fuel"),
                            row.get("gearbox"))
    z = fit.z(price, row["year"], row["mileage_km"], row.get("fuel"),
              row.get("gearbox"))
    # Still checked, even though the model adjusts for both: a 2004 car scored
    # off a cohort of 2015-2021 ones is an extrapolation, and the fit has no
    # way of knowing it is being asked about a car outside its own range.
    comp = scoring.comparability([
        scoring.dimension_fit(row["mileage_km"], fit.kms, min_tolerance=20_000.0),
        scoring.dimension_fit(row["year"], fit.years, min_tolerance=2.0),
    ])
    conf_raw, conf_label = scoring.confidence(
        cohort_size=fit.n, cohort_values=fit.prices, comparability_score=comp,
    )
    penalties = scoring.text_penalties(
        f"{row.get('title') or ''} {row.get('description') or ''}",
        scoring.CAR_RULES,
    )
    penalty_factor = scoring.combine_penalties(penalties)
    low, high = fit.interval(row["year"], row["mileage_km"], row.get("fuel"),
                             row.get("gearbox"))
    return {
        "score": round(scoring.final_score(
            z=z, confidence_raw=conf_raw, penalty_factor=penalty_factor,
        ), 4),
        "robust_z": round(z, 2),
        "decote_pct": round((expected - price) / expected * 100.0, 1),
        "confidence": conf_label,
        "confidence_raw": round(conf_raw, 3),
        "comparability": round(comp, 3),
        "penalties": scoring.explain(penalties),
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
    median = scoring.median(prices)
    z = scoring.robust_z(row["price"], prices)
    comp = scoring.comparability([
        scoring.dimension_fit(
            row["mileage_km"], [c["mileage_km"] for c in cohort],
            min_tolerance=20_000.0,
        ),
        scoring.dimension_fit(
            row["year"], [c["year"] for c in cohort], min_tolerance=2.0,
        ),
    ])
    conf_raw, conf_label = scoring.confidence(
        cohort_size=len(cohort), cohort_values=prices, comparability_score=comp,
    )
    penalties = scoring.text_penalties(
        f"{row.get('title') or ''} {row.get('description') or ''}",
        scoring.CAR_RULES,
    )
    penalty_factor = scoring.combine_penalties(penalties)
    return {
        "score": round(scoring.final_score(
            z=z, confidence_raw=conf_raw, penalty_factor=penalty_factor,
        ), 4),
        "robust_z": round(z, 2) if z is not None else None,
        "decote_pct": round((median - row["price"]) / median * 100.0, 1),
        "confidence": conf_label,
        "confidence_raw": round(conf_raw, 3),
        "comparability": round(comp, 3),
        "penalties": scoring.explain(penalties),
        "market": {
            "model": "knn_median",
            "scope": scope,
            "n_sales": len(cohort),
            "median_price": round(median, 0),
            "p25_price": round(statistics.quantiles(prices, n=4)[0], 0)
                         if len(prices) > 3 else None,
            "p75_price": round(statistics.quantiles(prices, n=4)[2], 0)
                         if len(prices) > 3 else None,
            "median_year": round(scoring.median([c["year"] for c in cohort]), 1),
            "median_mileage": round(scoring.median([c["mileage_km"] for c in cohort])),
        },
    }


def comparable_cars(row: dict, limit: int = 40) -> list[dict]:
    """The ads this car was priced against, nearest first — the car equivalent
    of `nearby_sales`, and filtered the same way as the cohort so the list and
    the score come from one population."""
    bkey, mkey = _car_key(row)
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
