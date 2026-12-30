"""Store every ad a paid fetch read, not only the ones a caller asked for.

A search page is billed whole (see `leboncoin._fetch_page`). The caller's
filters and `limit` decide what it gets back; they do not decide what is worth
keeping. An ad its filters rejected — wrong DPE, no balcony, one past the 20th —
is exactly what someone else's search will ask for tomorrow, and the store is
what answers that search for free (`freshness.lookup`, `search_cache`).

So an adapter returns those ads in `SearchResult.also_read`, and every path
that pays for a page indexes the result through here:

- the returned ads, typed with the caller's filters as fallbacks (they passed
  them, so a filter value is true of them);
- the other ads, typed from the ad alone, with only what the fetch itself
  guaranteed: the category the URL asked for (`kind`) and the searched
  department as a last resort when an ad carries no postcode. A post-fetch
  filter is never true of an ad it may have rejected, so none is used.
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from . import store
from .filters import (
    listing_brand,
    listing_dpe,
    listing_fuel,
    listing_furnished,
    listing_gearbox,
    listing_mileage,
    listing_model,
    listing_property_type,
    listing_rooms,
    listing_surface,
    listing_vehicle_type,
    listing_year,
)
from .schemas import Listing, SearchResult

# What a fetched page guarantees about every ad on it, whatever the post-fetch
# filters did: the category is in the URL, and the department is only the
# store's fallback when the ad has no postcode (store._listing_to_row).
_PAGE_SCOPE = ("kind", "department")
_CAR_HINTS = ("brand", "model", "fuel", "gearbox", "vehicle_type")


def page_scope(filters: dict[str, Any]) -> dict[str, Any]:
    """The part of `filters` true of every ad on a page fetched with them."""
    return {k: filters[k] for k in _PAGE_SCOPE if filters.get(k)}


def kind_of(listing: Listing, f: dict[str, Any]) -> Optional[str]:
    """Filter first, then the ad's URL, then the car filters."""
    if f.get("kind"):
        return f["kind"]
    url = (listing.url or "").lower()
    # leboncoin's paths, then SeLoger's.
    if "ventes_immobilieres" in url or "/annonces/achat/" in url:
        return "for_sale"
    if "locations" in url or "/annonces/location/" in url:
        return "for_rent"
    if "voitures" in url or any(f.get(k) for k in _CAR_HINTS):
        return "car"
    return None


def property_fields(listing: Listing, property_type: str | None) -> dict[str, Any]:
    return {
        "property_type": property_type,
        "surface": listing_surface(listing),
        "rooms": listing_rooms(listing),
        "dpe": listing_dpe(listing),
        "furnished": listing_furnished(listing),
    }


def car_fields(listing: Listing, *, brand: str | None = None,
               model: str | None = None) -> dict[str, Any]:
    # A car indexed without both year and mileage never joins a pricing cohort.
    brand = listing_brand(listing) or brand
    model = listing_model(listing) or model
    return {
        "brand": brand.upper() if brand else None,
        "model": model.upper() if model else None,
        "year": listing_year(listing),
        "mileage_km": listing_mileage(listing),
        "fuel": listing_fuel(listing),
        "gearbox": listing_gearbox(listing),
        "vehicle_type": listing_vehicle_type(listing),
    }


def typed_fields(listing: Listing, f: dict[str, Any]) -> dict[str, Any]:
    """The typed columns `store.upsert_listings` takes for one ad.

    `f` supplies fallbacks for what the ad does not say. Pass only filters that
    are true of the ad: the caller's for an ad they matched, `page_scope` for
    one they may not have.
    """
    extra: dict[str, Any] = {}
    kind = kind_of(listing, f)
    if kind:
        extra["kind"] = kind
    if kind in ("for_sale", "for_rent"):
        property_type = f.get("property_type") or listing_property_type(listing)
        extra.update(property_fields(listing, property_type))
    elif kind == "car":
        extra.update(car_fields(listing, brand=f.get("brand"), model=f.get("model")))
    if f.get("department"):
        extra["department"] = f["department"]
    return extra


def rows(result: SearchResult, filters: Optional[dict[str, Any]] = None,
         *, returned: bool = True) -> list[tuple[Listing, dict[str, Any]]]:
    """`(listing, typed fields)` for every ad `result` read.

    `returned=False` leaves out the ads the result returns, for a caller that
    stores those itself with fields of its own (the detectors).
    """
    f = filters or {}
    scope = page_scope(f)
    out = [(lst, typed_fields(lst, f)) for lst in result.listings] if returned else []
    out += [(lst, typed_fields(lst, scope)) for lst in result.also_read]
    return out


async def index(result: SearchResult, filters: Optional[dict[str, Any]] = None,
                *, returned: bool = True) -> None:
    """Store every ad `result` read (see `rows`)."""
    items = rows(result, filters, returned=returned)
    if items:
        await asyncio.to_thread(store.upsert_listings, items)


async def index_detail(listing: Listing, url: str) -> Listing:
    """Store one ad fetched on its own page (`get_listing(url)`), typed from itself:
    its text is the whole one. Under the id its search gave it, as SeLoger's page
    has another: stored beside itself, the ad would be read again, and paid again.
    Returns the ad as stored."""
    known = await asyncio.to_thread(store.id_at, url)
    if known is not None:
        listing = listing.model_copy(update={"id": known})
    whole = {"full_text": 1} if listing.description else {}
    await asyncio.to_thread(store.upsert_listings,
                            [(listing, {**typed_fields(listing, {}), **whole})])
    return listing
