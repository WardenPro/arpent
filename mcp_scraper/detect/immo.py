"""Underpriced property detection against a DVF cohort.

The pipeline is four steps, each its own function so the interesting one is
readable on its own: fetch the live listings and persist them, load the
reference data, pick a cohort per listing, grade it. The grading model itself
is `scoring.grade_property`, shared with the map.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Optional

from .. import market, scoring, search_index, store
from ..adapters import registry
from ..filters import (
    listing_dpe as _listing_dpe,
    listing_rooms as _listing_rooms,
    listing_surface as _listing_surface,
)
from ..opendata import dvf_search, ods_market_stats
from ..schemas import Listing
from .discount import days_on_market, seller_discount

# Maps our property_type to DVF type_local used for cohort selection.
PT_TO_DVF: dict[str, Optional[str]] = {
    "apartment": "Appartement",
    "house":     "Maison",
    "immeuble":  "Appartement",  # compare building €/m² against apartment cohort
    "other":     None,           # no type filter
}

# Maps our property_type to LBC property_type.
PT_TO_LBC: dict[str, Optional[str]] = {
    "apartment": "apartment",
    "house":     "house",
    "immeuble":  None,   # use text query instead
    "other":     "other",
}

# How many live listings one call pulls, and how thin a cache cohort may be
# before it stops being a reference at all.
LIVE_PAGE_SIZE = 50
MIN_CACHE_COHORT = 5
# Surface band for a commune-wide or cache cohort, as a fraction of the
# candidate's own surface. The local DVF cohort does not use it — `market`
# selects on distance and applies its own band.
SURFACE_BAND = (0.6, 1.4)


@dataclass(frozen=True)
class Cohort:
    """The reference a single listing was priced against."""
    values: list[float]
    surfaces: list[float]
    reference: str
    radius_m: Optional[float] = None
    scope: Optional[str] = None


def _lbc_filters(
    *,
    city: str,
    lbc_type: Optional[str],
    property_type: str,
    max_price: Optional[float],
    min_surface: Optional[float],
    max_surface: Optional[float],
    exclude_renovation: bool,
) -> dict[str, Any]:
    f: dict[str, Any] = {"kind": "for_sale", "city": city}
    if lbc_type:
        f["property_type"] = lbc_type
    if max_price is not None:
        f["price_max"] = max_price
    if min_surface is not None:
        f["surface_min"] = min_surface
    if max_surface is not None:
        f["surface_max"] = max_surface
    if exclude_renovation:
        f["dpe"] = ["A", "B", "C", "D", "E"]
    return f


def _band(surface: float) -> tuple[float, float]:
    lo, hi = SURFACE_BAND
    return surface * lo, surface * hi


def _commune_cohort(
    dvf_sales: list, *, surface: float, property_type: str, k: int,
) -> Cohort:
    """Commune-wide DVF: the k most recent comparable notarial sales."""
    if property_type == "immeuble":
        # An immeuble de rapport has no meaningful surface peer group in DVF —
        # it is compared against the commune's apartment €/m² outright.
        pool = dvf_sales
    else:
        lo, hi = _band(surface)
        pool = [s for s in dvf_sales
                if s.surface_reelle_bati and lo <= s.surface_reelle_bati <= hi]
    recent = sorted(pool, key=lambda s: s.date or "", reverse=True)[:k]
    return Cohort(
        values=[s.price_per_sqm for s in recent if s.price_per_sqm],
        surfaces=[s.surface_reelle_bati for s in recent if s.surface_reelle_bati],
        reference="dvf_commune",
    )


def _cache_cohort(
    db_listings: list[dict], *, surface: float, self_id: str, k: int,
) -> Cohort:
    """Asking prices from our own cache. Only reached when DVF is empty."""
    lo, hi = _band(surface)
    pool = [d for d in db_listings
            if d["surface"] and lo <= d["surface"] <= hi and d["id"] != self_id]
    recent = sorted(pool, key=lambda d: d["last_seen_at"], reverse=True)[:k]
    return Cohort(
        values=[d["price"] / d["surface"] for d in recent if d["surface"]],
        surfaces=[d["surface"] for d in recent if d["surface"]],
        reference="cache_listings",
    )


def _cohort_for(
    lst: Listing,
    *,
    surface: Optional[float],
    basis: str,
    local: Optional[market.LocalMarket],
    dvf_sales: list,
    db_listings: list[dict],
    cohort_source: str,
    property_type: str,
    k: int,
) -> Optional[Cohort]:
    """The best available reference for one listing, or None if there is none.

    Best first: the k nearest comparable DVF sales (a neighbourhood price),
    then the commune's notarial sales, then our own cached asking prices. A
    commune median hides a 2x spread (Nancy: 1614 €/m² in Haussonville vs 3371
    around Stanislas), which manufactures discounts and overprices purely from
    geography — hence the local tier existing at all.
    """
    if local:
        return Cohort(values=local.sample, surfaces=local.surfaces,
                      reference="dvf_local", radius_m=local.radius_m,
                      scope=local.scope)
    if basis != market.BUILT:
        # A plot or a garage has no second-best reference: the commune DVF
        # cohort and the cache cohort are both measured in €/m² of floor area,
        # and pricing a 557 m² plot against those is what used to return a null
        # score and drop the listing from the list while its point stayed on the
        # map. Declining is the honest answer.
        return None
    if surface is None or surface <= 0:
        return None
    if cohort_source == "dvf":
        return _commune_cohort(dvf_sales, surface=surface,
                              property_type=property_type, k=k)
    return _cache_cohort(db_listings, surface=surface, self_id=lst.id, k=k)


async def _live_listings(
    *,
    city: str,
    property_type: str,
    lbc_type: Optional[str],
    department: Optional[str],
    filters: dict[str, Any],
) -> list[Listing]:
    """Search leboncoin, then persist so the next call has a wider cohort and
    can score price drops since first post."""
    adapter = registry.get("leboncoin")
    result = await adapter.search(
        query="immeuble de rapport" if property_type == "immeuble" else None,
        filters=filters, page=1, limit=LIVE_PAGE_SIZE,
    )
    listings = result.listings
    # The rest of the paid page (filtered out, or past the limit) is stored too.
    await search_index.index(result, filters, returned=False)
    if listings:
        await asyncio.to_thread(store.upsert_listings, [
            (lst, {
                "kind": "for_sale",
                "property_type": lbc_type or property_type,
                "surface": _listing_surface(lst),
                "rooms": _listing_rooms(lst),
                "dpe": _listing_dpe(lst),
                "department": department,
            })
            for lst in listings
        ])
    return listings


async def run(
    *,
    city: str,
    property_type: str = "apartment",
    department: Optional[str] = None,
    max_price: Optional[float] = None,
    min_surface: Optional[float] = None,
    max_surface: Optional[float] = None,
    exclude_renovation: bool = False,
    k: int = 10,
    min_decote_pct: float = 5.0,
    limit: int = 10,
) -> dict:
    """Rank the live listings of one city by how far under their cohort they sit.

    See the `detect_underpriced` tool docstring in `server.py` for the argument
    and response contract — this is the implementation behind it.
    """
    dvf_type = PT_TO_DVF.get(property_type)
    lbc_type = PT_TO_LBC.get(property_type, property_type)
    basis = market.basis_for(property_type)

    listings = await _live_listings(
        city=city, property_type=property_type, lbc_type=lbc_type,
        department=department,
        filters=_lbc_filters(
            city=city, lbc_type=lbc_type, property_type=property_type,
            max_price=max_price, min_surface=min_surface,
            max_surface=max_surface, exclude_renovation=exclude_renovation,
        ),
    )

    dvf_raw, ods_stats = await asyncio.gather(
        dvf_search(nom_commune=city, type_local=dvf_type, year_min=2020, limit=2000),
        ods_market_stats(commune=city, property_type=property_type),
    )
    dvf_sales = [s for s in dvf_raw if s.price_per_sqm and s.price_per_sqm > 100]
    ods_median: Optional[float] = ods_stats.prix_median_m2 if ods_stats else None

    # If DVF is empty for this city (rural / small commune), fall back to the
    # cache cohort of comparable listings. Listings ≠ notarial truth, but it is
    # still a better-than-nothing reference and beats giving up.
    cohort_source = "dvf"
    db_listings: list[dict] = []
    if not dvf_sales:
        db_listings = [
            d for d in await asyncio.to_thread(
                store.query_cohort_immo,
                property_type=lbc_type or property_type, city=city,
                department=department, surface_min=min_surface,
                surface_max=max_surface,
            )
            if d.get("price") and d.get("surface")
        ]
        if len(db_listings) < MIN_CACHE_COHORT:
            return {
                "city": city,
                "property_type": property_type,
                "dvf_type_local": dvf_type or "all",
                "dvf_sales_loaded": 0,
                "cohort_source": "none",
                "listings_analyzed": 0,
                "results": [],
                "warning": (
                    f"No DVF sales found for {city}, and the cache cohort "
                    f"is too thin ({len(db_listings)}). Broaden filters or "
                    f"wait for the cache to grow."
                ),
            }
        cohort_source = "cache_listings"

    # The local tier is resolved for the whole batch in one DuckDB query. The
    # basis decides what a listing needs to be gradeable at all — a garage with
    # no surface still is, a flat without one is not.
    local_by_id = await market.local_markets(
        [
            market.Candidate(key=lst.id, lat=lst.location.lat,
                             lng=lst.location.lng,
                             surface=_listing_surface(lst) or 0.0)
            for lst in listings
            if lst.location and lst.location.lat and lst.location.lng
            and (basis == market.UNIT or _listing_surface(lst))
        ],
        property_type=property_type,
    )
    # One batched freshness lookup up front — per-listing queries meant one
    # SQLite connection per result.
    decote_by_id = await asyncio.to_thread(store.decote, [lst.id for lst in listings])

    scored: list[dict] = []
    analyzed = 0
    for lst in listings:
        price = lst.price.amount if lst.price else None
        surface = _listing_surface(lst)
        if price is None:
            continue
        if basis != market.UNIT and (surface is None or surface <= 0):
            continue
        analyzed += 1

        cohort = _cohort_for(
            lst, surface=surface, basis=basis, local=local_by_id.get(lst.id),
            dvf_sales=dvf_sales, db_listings=db_listings,
            cohort_source=cohort_source, property_type=property_type, k=k,
        )
        if not cohort or not cohort.values:
            continue

        grade = scoring.grade_property(
            price=price, surface=surface, basis=basis,
            cohort_values=cohort.values, cohort_surfaces=cohort.surfaces,
            radius_m=cohort.radius_m,
            text=f"{lst.title or ''} {lst.description or ''}",
            dpe=_listing_dpe(lst),
        )
        if grade.decote_pct < min_decote_pct:
            continue

        disc = seller_discount(decote_by_id.get(lst.id))
        item: dict[str, Any] = {
            "title": lst.title,
            "price": int(price),
            "surface": surface,
            "price_per_sqm": round(grade.value, 2),
            "score": round(grade.score, 3),
            "robust_z": round(grade.z, 2) if grade.z is not None else None,
            "decote_pct": round(grade.decote_pct, 2),
            "confidence": grade.confidence,
            "confidence_raw": round(grade.confidence_raw, 3),
            "comparability": round(grade.comparability, 3),
            "penalties": scoring.explain(grade.penalties),
            "market_reference": cohort.reference,
            # What the two €/m² figures above actually measure: floor area for a
            # dwelling, terrain for a plot, the whole lot for a garage. Without
            # it a caller reading `price_per_sqm` on a 557 m² plot would compare
            # it to a flat's.
            "basis": basis,
            "unit": market.UNIT_LABEL[basis],
            "cohort_scope": cohort.scope,
            "cohort_size": len(cohort.values),
            "cohort_median_ppsqm": round(grade.cohort_median, 2),
            "cohort_radius_m": (round(cohort.radius_m)
                                if cohort.radius_m is not None else None),
            "dpe": _listing_dpe(lst) or "—",
            "url": lst.url,
            "first_seen_days_ago": days_on_market(disc),
            **disc,
        }
        if ods_median and basis == market.BUILT:
            item["opendata_median_ppsqm"] = round(ods_median, 2)
            item["opendata_decote_pct"] = round(
                (ods_median - grade.value) / ods_median * 100.0, 2)
        scored.append(item)

    # Ranked by score, not by raw discount: the biggest percentage gap is
    # usually a viager, a wreck or a mislabelled lot.
    scored.sort(key=lambda r: r["score"], reverse=True)

    return {
        "city": city,
        "property_type": property_type,
        "dvf_type_local": dvf_type or "all",
        "dvf_sales_loaded": len(dvf_sales),
        "cohort_source": cohort_source,
        "cohort_pool_size": (len(dvf_sales) if cohort_source == "dvf"
                             else len(db_listings)),
        "listings_analyzed": analyzed,
        "results": scored[:limit],
        "opendata": (
            {
                "source": "opendata_dvf",
                "nb_transactions": ods_stats.nb_transactions,
                "prix_median_m2": ods_stats.prix_median_m2,
                "prix_moyen_m2": ods_stats.prix_moyen_m2,
                "annee_reference": ods_stats.annee_max,
            }
            if ods_stats else {"source": "opendata_dvf", "available": False}
        ),
    }
