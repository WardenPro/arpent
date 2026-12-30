"""Stats helpers over Listing collections — median, quartiles, €/m², gap-from-median.

A sale `scoring.sale_warning` calls not comparable (viager, 1 €…) never enters a
median of prices. It is named to the caller, not silently dropped."""
from __future__ import annotations

import statistics
from collections.abc import Sequence
from typing import Optional

from . import scoring, search_index
from .filters import listing_price, listing_surface
from .schemas import Listing


def _price_per_sqm(l: Listing) -> Optional[float]:
    p = listing_price(l)
    s = listing_surface(l)
    if p is None or s is None or s <= 0:
        return None
    return p / s


_METRICS = {
    "price": listing_price,
    "price_per_sqm": _price_per_sqm,
    "surface": listing_surface,
}


# What a special sale's amount distorts; its surface compares like any other.
_PRICE_METRICS = ("price", "price_per_sqm")


def as_listing(given: dict) -> Listing:
    """An ad as `search` returns it, or a `search_cache` card: its `price` and
    `surface` are flat, and once abridged for the assistant it has no `site` nor
    `url`."""
    price = given.get("price")
    if isinstance(price, (int, float)):
        given = {"site": "", "url": "", **given, "price": {"amount": price}}
    if (surface := given.get("surface")) is not None:
        given = {**given, "attributes": {**given.get("attributes", {}), "surface": str(surface)}}
    return Listing.model_validate(given)


def price_warning(listing: Listing, given: dict) -> Optional[str]:
    """Why this ad's amount does not compare, from the ad as the caller passed it.

    `given` keeps what `Listing` drops: a `price_warning` already on the ad (a
    `search_cache` card) and its `kind`, which `search` leaves to the URL. An
    ad not known to be a sale is left alone, as `sale_warning` does."""
    if warning := given.get("price_warning"):
        return warning
    return scoring.sale_warning({
        "kind": search_index.kind_of(listing, {"kind": given.get("kind")}),
        "title": listing.title, "description": listing.description,
        "price": listing_price(listing),
    })


def _values(listings: list[Listing], metric: str,
            warnings: Sequence[Optional[str]]) -> list[Optional[float]]:
    """One value per ad, None where it has none to compare."""
    fn = _METRICS[metric]
    return [None if warning and metric in _PRICE_METRICS else fn(listing)
            # equivalent mutant: one warning per listing, so strict never sees a length mismatch
            for listing, warning in zip(listings, warnings, strict=True)]


def _quantile(ordered: list[float], q: float) -> float:
    """Interpolate in a non-empty, sorted sample."""
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def stats(listings: list[Listing], metric: str = "price",
          warnings: Optional[Sequence[Optional[str]]] = None) -> dict:
    """Compute count/median/quartiles/mean for a metric across listings.

    `metric` ∈ {"price", "price_per_sqm", "surface"}. `warnings` holds the
    `price_warning` of each listing; on a price metric the warned ones are left
    out, and `caveats` says how many and why.
    """
    if metric not in _METRICS:
        raise ValueError(f"unknown metric '{metric}'. known: {list(_METRICS)}")
    warnings = warnings or [None] * len(listings)
    values = [v for v in _values(listings, metric, warnings) if v is not None and v > 0]
    out: dict = {"metric": metric, "count": len(values)}
    left_out = [w for w in warnings if w] if metric in _PRICE_METRICS else []
    if left_out:
        out["caveats"] = [f"{len(left_out)} vente(s) hors calcul, prix non comparable : "
                          f"{', '.join(sorted(set(left_out)))}."]
    if not values:
        return out
    mean = statistics.fmean(values)
    values.sort()
    return {
        **out,
        "min": values[0],
        "max": values[-1],
        "mean": mean,
        "median": statistics.median(values),
        "p25": _quantile(values, 0.25),
        "p75": _quantile(values, 0.75),
    }


def with_gap_from_median(listings: list[Listing], metric: str = "price_per_sqm",
                         warnings: Optional[Sequence[Optional[str]]] = None) -> list[dict]:
    """Return listings as dicts annotated with `value` + `gap_pct` (vs. median).

    Negative gap_pct = below median (cheaper). Use to filter for
    "≥20% below median price/m²" style queries. A warned ad (see `stats`) stays
    listed with its `price_warning`, without value or gap on a price metric.
    """
    if metric not in _METRICS:
        raise ValueError(f"unknown metric '{metric}'")
    warnings = warnings or [None] * len(listings)
    values = _values(listings, metric, warnings)
    positive = [v for v in values if v is not None and v > 0]
    median = statistics.median(positive) if positive else None
    out: list[dict] = []
    # equivalent mutant: each listing contributes one value, so strict never sees a length mismatch
    for listing, v, warning in zip(listings, values, warnings, strict=True):
        d = listing.model_dump()
        if warning:
            d["price_warning"] = warning
        d["_metric"] = metric
        d["_value"] = v
        if v is not None and median:
            d["_gap_pct"] = (v - median) / median * 100.0
        else:
            d["_gap_pct"] = None
        out.append(d)
    return out
