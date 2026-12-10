"""Underpriced car detection against a cohort of comparable ads.

Cars are an asking-price market — there is no DVF for them — so the reference
is built from other ads, either as a fitted regression (`hedonic`) or as the
median of the k nearest in (year, mileage). The consequence of that is the
`anchor` step at the end: a cohort of asking prices cannot see its own *level*,
so an external quote gets to say how much to believe it.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Optional

from .. import hedonic, scoring, search_index, store
from ..adapters import registry
from ..filters import (
    listing_brand as _listing_brand,
    listing_fuel as _listing_fuel,
    listing_gearbox as _listing_gearbox,
    listing_mileage as _listing_mileage,
    listing_model as _listing_model,
    listing_year as _listing_year,
)
from ..schemas import Listing
from ..trims import extract_trim
from .discount import days_on_market, seller_discount

# Under this many usable live ads there is nothing to rank.
MIN_LIVE = 3
# Under this the DB pool is not a cohort and the live pool becomes its own.
MIN_DB_POOL = 10
# k-nearest fallback only: fewer neighbours than this and the median is noise.
MIN_KNN_COHORT = 5
# Share of the live pool that has to sit in one department for it to count as
# the cohort's geography.
DOMINANT_DEPT_SHARE = 0.6
COHORT_MAX_AGE_DAYS = 30
COHORT_QUERY_LIMIT = 2000


@dataclass
class Candidate:
    """One live ad with the fields the cohort is measured on."""
    listing: Listing
    price: float
    year: int
    km: int
    brand: str
    model: Optional[str]
    fuel: Optional[str]
    gearbox: Optional[str]
    trim: Optional[str] = None          # read from the title, see trims.py
    department: Optional[str] = None    # from the zipcode

    def as_cohort_row(self) -> dict:
        return {"id": self.listing.id, "price": self.price,
                "year": self.year, "mileage_km": self.km,
                "trim": self.trim, "department": self.department}


@dataclass
class Scored:
    """A graded candidate, before it becomes a response row.

    The ranking inputs stay named fields rather than riding in the payload
    under a private key that a later `pop` had to remember to strip: the anchor
    step below re-derives the score from them, and an early return anywhere in
    between used to leak `_weights` into the MCP response.
    """
    candidate: Candidate
    z: Optional[float]
    confidence_raw: float
    penalty_factor: float
    penalties: list = field(default_factory=list)
    comparability: float = 0.0
    decote_pct: float = 0.0
    median: float = 0.0
    cohort_size: int = 0
    reference_model: str = "knn_median"
    expected: Optional[float] = None
    interval: Optional[tuple[float, float]] = None
    # The external quote for this car, and its price history, both attached
    # after grading by the steps that fetch them in one batch.
    quote: Optional[dict] = None
    discount_row: Optional[dict] = None

    @property
    def score(self) -> float:
        return scoring.final_score(
            z=self.z, confidence_raw=self.confidence_raw,
            penalty_factor=self.penalty_factor,
        )

    def as_dict(self) -> dict:
        lst = self.candidate.listing
        disc = seller_discount(self.discount_row)
        row: dict[str, Any] = {
            "title": lst.title,
            "price": int(self.candidate.price),
            "year": self.candidate.year,
            "mileage_km": self.candidate.km,
            "brand": _listing_brand(lst),
            "model": _listing_model(lst),
            "fuel": self.candidate.fuel,
            "gearbox": self.candidate.gearbox,
            "trim": self.candidate.trim,
            "score": round(self.score, 3),
            "robust_z": round(self.z, 2) if self.z is not None else None,
            "decote_pct": round(self.decote_pct, 2),
            "confidence": scoring.confidence_label(self.confidence_raw),
            "confidence_raw": round(self.confidence_raw, 3),
            "comparability": round(self.comparability, 3),
            "penalties": scoring.explain(self.penalties),
            # Which reference produced the two figures above. A z from a fitted
            # model and a z from a 20-ad median are not the same measurement, so
            # the name travels with them.
            "reference_model": self.reference_model,
            "expected_price": int(self.expected) if self.expected else None,
            "expected_range": ([int(self.interval[0]), int(self.interval[1])]
                               if self.interval else None),
            "cohort_size": self.cohort_size,
            "cohort_median_price": int(self.median),
            "seller_kind": (lst.seller.kind if lst.seller else None),
            "url": lst.url,
            "first_seen_days_ago": days_on_market(disc),
            **disc,
        }
        if self.quote and self.quote.get("price"):
            row["lacentrale_ref"] = int(self.quote["price"])
            row["lacentrale_decote_pct"] = hedonic.anchor_decote(
                self.candidate.price, float(self.quote["price"]))
            row["lacentrale_source"] = self.quote.get("source")
            row["lacentrale_kind"] = self.quote.get("kind")
        return row


def _live_candidates(
    listings: list[Listing], *, brand: str, model: Optional[str],
) -> tuple[list[Candidate], list[tuple]]:
    """The ads that carry a price, a year and a mileage, plus their cache rows.

    Anything missing one of the three cannot be placed on the depreciation
    curve at all, so it is dropped rather than guessed at.
    """
    candidates: list[Candidate] = []
    upserts: list[tuple] = []
    for lst in listings:
        price = lst.price.amount if lst.price else None
        year = _listing_year(lst)
        km = _listing_mileage(lst)
        if price is None or year is None or km is None:
            continue
        c = Candidate(
            listing=lst, price=float(price), year=int(year), km=int(km),
            brand=(_listing_brand(lst) or brand).upper(),
            model=_listing_model(lst) or (model.upper() if model else None),
            fuel=_listing_fuel(lst), gearbox=_listing_gearbox(lst),
            trim=extract_trim(lst.title, _listing_brand(lst) or brand),
            department=store.department_from_zipcode(
                lst.location.zipcode if lst.location else None),
        )
        candidates.append(c)
        upserts.append((lst, {
            "kind": "car", "brand": c.brand, "model": c.model,
            "year": c.year, "mileage_km": c.km,
            "fuel": c.fuel, "gearbox": c.gearbox,
        }))
    return candidates, upserts


def dominant_department(candidates: list[Candidate]) -> Optional[str]:
    """Department holding ≥60 % of the live pool, or None.

    Used to pick a precise cohort geo when the caller didn't specify one but the
    pool happens to be concentrated (e.g. a `city`-scoped search). Avoids
    forcing a national cohort when local is meaningful.
    """
    counts: dict[str, int] = {}
    for c in candidates:
        loc = c.listing.location
        dept = store.department_from_zipcode(loc.zipcode if loc else None)
        if dept:
            counts[dept] = counts.get(dept, 0) + 1
    if not counts:
        return None
    top, n = max(counts.items(), key=lambda kv: kv[1])
    return top if n / len(candidates) >= DOMINANT_DEPT_SHARE else None


async def cohort_pool(
    *,
    brand: str,
    model: Optional[str],
    year_min: Optional[int],
    year_max: Optional[int],
    mileage_max: Optional[int],
    fuel: Optional[str],
    target_dept: Optional[str],
    min_size: int = 30,
) -> tuple[list[dict], str]:
    """Cohort rows from the DB, widening geo until big enough.

    Order: department → national. Region tier skipped (would need a dept→region
    map; national is the next reliable fallback). Returns (pool, geo_scope).
    """
    def _q(geo: Optional[dict]) -> list[dict]:
        return store.query_cohort_cars(
            brand=brand, model=model, year_min=year_min, year_max=year_max,
            mileage_max=mileage_max, fuel=fuel, geo=geo,
            max_age_days=COHORT_MAX_AGE_DAYS, limit=COHORT_QUERY_LIMIT,
        )
    if target_dept:
        pool = await asyncio.to_thread(_q, {"department": target_dept})
        if len(pool) >= min_size:
            return pool, f"department:{target_dept}"
    return await asyncio.to_thread(_q, None), "national"


def _dedup(pool: list[dict]) -> list[dict]:
    """One row per listing id, to keep a single seller's repeats from becoming
    the market."""
    seen: set[str] = set()
    out: list[dict] = []
    for row in pool:
        rid = row.get("id") or ""
        if rid in seen:
            continue
        seen.add(rid)
        out.append(row)
    return out


def _cohort_row_fields(row: dict) -> dict:
    """Trim and department of a cohort row, read once per row rather than per fit.

    Cache rows carry `title` and `zipcode`, and their stored department is empty
    for some of them; self-pool rows already have both fields.
    """
    if "trim" not in row:
        row["trim"] = extract_trim(row.get("title"), row.get("brand"))
    if not row.get("department"):
        row["department"] = store.department_from_zipcode(row.get("zipcode"))
    return row


def _knn_distance(pool: list[dict]):
    """Normalised (year, mileage) distance, scaled by the pool's own spans."""
    years = [c["year"] for c in pool]
    kms = [c["mileage_km"] for c in pool]
    y_span = max(max(years) - min(years), 1)
    k_span = max(max(kms) - min(kms), 1)

    def dist(year: int, km: int, other: dict) -> float:
        dy = (year - other["year"]) / y_span
        dk = (km - other["mileage_km"]) / k_span
        return (dy * dy + dk * dk) ** 0.5
    return dist


def _grade(
    c: Candidate, *, fit: Any, pool: list[dict], dist, k: int,
) -> Optional[Scored]:
    """Grade one candidate against the cohort, or None if it cannot be graded.

    Two references, and the pool decides which. A fitted price model prices
    *this* car — its year, its mileage, its fuel — where the k-nearest median
    prices the middle of a cloud of cars around it. At 210 000 km the nearest 20
    examples all have far less, so their median is a price no such car sells for
    and the "discount" it reports is really the mileage.
    """
    if fit:
        expected = fit.expected(c.year, c.km, c.fuel, c.gearbox,
                                trim=c.trim, department=c.department)
        interval = fit.interval(c.year, c.km, c.fuel, c.gearbox,
                                trim=c.trim, department=c.department)
        median = expected
        prices, n = fit.prices, fit.n
        cohort_kms, cohort_years = fit.kms, fit.years
        z = fit.z(c.price, c.year, c.km, c.fuel, c.gearbox,
                  trim=c.trim, department=c.department)
        reference_model = "hedonic"
    else:
        neighbours = sorted(
            (row for row in pool if row.get("id") != c.listing.id),
            key=lambda row: dist(c.year, c.km, row),
        )[:k]
        if len(neighbours) < MIN_KNN_COHORT:
            return None
        prices = [row["price"] for row in neighbours]
        median = scoring.median(prices)
        n = len(neighbours)
        cohort_kms = [row["mileage_km"] for row in neighbours if row.get("mileage_km")]
        cohort_years = [row["year"] for row in neighbours if row.get("year")]
        z = scoring.robust_z(c.price, prices)
        expected = interval = None
        reference_model = "knn_median"

    # Comparability on the two dimensions that set a car's price. This is what
    # demotes a 400 000 km example priced against a cohort averaging 150 000 km,
    # with or without a keyword hit — and under a fit it is also the
    # extrapolation guard: the model will happily quote a 2004 car it never saw.
    comp = scoring.comparability([
        scoring.dimension_fit(c.km, cohort_kms, min_tolerance=20_000.0),
        scoring.dimension_fit(c.year, cohort_years, min_tolerance=2.0),
    ])
    conf_raw, _ = scoring.confidence(
        cohort_size=n, cohort_values=prices, comparability_score=comp,
    )
    penalties = scoring.text_penalties(
        f"{c.listing.title or ''} {c.listing.description or ''}", scoring.CAR_RULES,
    )
    return Scored(
        candidate=c, z=z, confidence_raw=conf_raw,
        penalty_factor=scoring.combine_penalties(penalties), penalties=penalties,
        comparability=comp, decote_pct=(median - c.price) / median * 100.0,
        median=median, cohort_size=n, reference_model=reference_model,
        expected=expected, interval=interval,
    )


async def _anchor(
    results: list[Scored], *, pool: list[dict], fit: Any,
    brand: str, model: Optional[str], fuel: Optional[str], gearbox: Optional[str],
) -> dict:
    """Cross-check the cohort against an external quote, and attach per-car ones.

    Everything above is fitted on asking prices from one marketplace, so if
    every seller of that model in that region is 15 % over the going rate, the
    reference learns the inflated level and calls the whole cohort fair. The
    quote is the only thing here that can see that.

    It corrects confidence, never the expected price: one scraped figure, for a
    car whose options and condition we do not know, does not get to move a
    price — but it does get to say how much to believe a discount measured
    against a cohort it disagrees with. The direction depends on the kind of
    quote (see `hedonic.anchor_bias`): a lacentrale asking price only penalises
    a cohort above it. Mutates `results`' confidence in place and returns the
    `anchor` block.
    """
    from ..adapters.lacentrale import LaCentraleAdapter
    lc = LaCentraleAdapter()

    mid_year = int(scoring.median([float(row["year"]) for row in pool]))
    mid_km = int(scoring.median([float(row["mileage_km"]) for row in pool]))
    cohort_ref = (fit.expected(mid_year, mid_km) if fit
                  else scoring.median([row["price"] for row in pool]))

    # The cohort quote and the per-result quotes are independent lookups, so
    # they go out together rather than one after the other — this used to be
    # `limit` sequential fetches after the cohort's own.
    #
    # `return_exceptions` so one unreachable row quote cannot discard the
    # cohort-level cross-check, which is the half worth having: it is the only
    # thing that can see the cohort's own price *level*. Failures are counted
    # into the anchor block rather than dropped silently.
    cohort_quote, *row_quotes = await asyncio.gather(
        lc.reference_price(brand=brand, model=model or "", year=mid_year,
                           mileage_km=mid_km, fuel=fuel, gearbox=gearbox),
        *(
            lc.reference_price(
                brand=_listing_brand(r.candidate.listing) or brand,
                model=_listing_model(r.candidate.listing) or model or "",
                year=r.candidate.year, mileage_km=r.candidate.km,
                fuel=r.candidate.fuel, gearbox=r.candidate.gearbox,
            )
            for r in results
        ),
        return_exceptions=True,
    )
    failed = 0
    for r, quote in zip(results, row_quotes, strict=True):
        if isinstance(quote, BaseException):
            failed += 1
            r.quote = None
        else:
            r.quote = quote

    if isinstance(cohort_quote, BaseException):
        raise cohort_quote
    if not (cohort_quote and cohort_quote.get("price")):
        return {"used": False, "row_quotes_failed": failed} if failed else {"used": False}

    bias = hedonic.anchor_bias(cohort_ref, float(cohort_quote["price"]),
                               kind=cohort_quote.get("kind"))
    factor = bias["confidence_factor"]
    if factor < 1.0:
        # `Scored.score` is derived from `confidence_raw`, so lowering it here is
        # the whole re-ranking: no second copy of the scoring arithmetic.
        for r in results:
            r.confidence_raw *= factor
    anchor = {
        "used": True,
        "source": cohort_quote.get("source"),
        "reference_kind": cohort_quote.get("kind"),
        "reference_price": int(cohort_quote["price"]),
        "sample_size": cohort_quote.get("sample_size"),
        "at": {"year": mid_year, "mileage_km": mid_km},
        "cohort_reference": int(cohort_ref),
        **bias,
    }
    if failed:
        anchor["row_quotes_failed"] = failed
    return anchor


async def run(
    *,
    brand: str,
    model: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    mileage_max: Optional[int] = None,
    fuel: Optional[str] = None,
    gearbox: Optional[str] = None,
    department: Optional[str] = None,
    city: Optional[str] = None,
    zipcode: Optional[str] = None,
    price_max: Optional[float] = None,
    pool_size: int = 100,
    k: int = 20,
    min_decote_pct: float = 10.0,
    limit: int = 10,
    enrich: bool = False,
) -> dict:
    """Rank live car ads by how far under their cohort's price they sit.

    See the `detect_underpriced_cars` tool docstring in `server.py` for the
    argument and response contract — this is the implementation behind it.
    """
    lbc_filters: dict[str, Any] = {"kind": "car", "brand": brand}
    for key, value in (
        ("model", model), ("year_min", year_min), ("year_max", year_max),
        ("mileage_max", mileage_max), ("fuel", fuel), ("gearbox", gearbox),
        ("department", department), ("city", city), ("zipcode", zipcode),
        ("price_max", price_max),
    ):
        if value:
            lbc_filters[key] = value

    adapter = registry.get("leboncoin")
    sr = await adapter.search(filters=lbc_filters, page=1, limit=pool_size)
    live, upserts = _live_candidates(sr.listings, brand=brand, model=model)
    if upserts:
        await asyncio.to_thread(store.upsert_listings, upserts)
    # The rest of the paid page (filtered out, or past the pool) is stored too.
    await search_index.index(sr, lbc_filters, returned=False)

    if len(live) < MIN_LIVE:
        return {
            "brand": brand, "model": model,
            "pool_size_loaded": len(sr.listings),
            "analyzed": len(live),
            "results": [],
            "warning": (f"Live pool too small ({len(live)}). Broaden filters "
                        f"or wait for the cache to grow."),
        }

    pool, geo_scope = await cohort_pool(
        brand=brand, model=model, year_min=year_min, year_max=year_max,
        mileage_max=mileage_max, fuel=fuel,
        target_dept=department or dominant_department(live),
    )
    # Cold-start protection: with no usable history the live pool prices itself.
    used_self_cohort = len(pool) < MIN_DB_POOL
    if used_self_cohort:
        pool, geo_scope = [c.as_cohort_row() for c in live], "self_pool"
    pool = [_cohort_row_fields(row) for row in _dedup(pool)]

    # The fit and its diagnostics ship in the response (`price_model`), which is
    # a better place than a log line nobody reads.
    fit = await asyncio.to_thread(hedonic.fit_cohort, pool)
    dist = _knn_distance(pool)
    history = await asyncio.to_thread(store.decote, [c.listing.id for c in live])

    graded = [_grade(c, fit=fit, pool=pool, dist=dist, k=k) for c in live]
    results = [g for g in graded if g and g.decote_pct >= min_decote_pct]
    for r in results:
        r.discount_row = history.get(r.candidate.listing.id)

    # Ranked by score, not raw discount — the deepest percentage gap is normally
    # scrap, not a bargain. Sliced before enrichment so the external quotes are
    # only fetched for rows that will actually ship.
    results.sort(key=lambda r: r.score, reverse=True)
    results = results[:limit]

    anchor: dict = {"used": False}
    if enrich and results:
        try:
            anchor = await _anchor(results, pool=pool, fit=fit, brand=brand,
                                   model=model, fuel=fuel, gearbox=gearbox)
        except Exception as e:  # noqa: BLE001 — a scraped quote is a bonus
            # The ranking above stands on its own; a failed cross-check is
            # reported and does not take the results down with it.
            anchor = {"used": False, "error": str(e)}
            for r in results:
                r.quote = None
        else:
            results.sort(key=lambda r: r.score, reverse=True)

    rows = [r.as_dict() for r in results]
    if "error" in anchor:
        for row in rows:
            row["enrich_error"] = anchor["error"]

    return {
        "brand": brand,
        "model": model,
        "pool_size_loaded": len(sr.listings),
        "analyzed": len(live),
        "geo_scope": geo_scope,
        "cohort_pool_size": len(pool),
        "used_self_cohort": used_self_cohort,
        # How the reference was built, so a caller can tell a fitted
        # expectation from a 20-ad median without inspecting every row.
        "reference_model": "hedonic" if fit else "knn_median",
        "price_model": fit.as_dict() if fit else None,
        "anchor": anchor,
        "results": rows,
    }
