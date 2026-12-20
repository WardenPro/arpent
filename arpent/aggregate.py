"""Stats helpers over Listing collections — median, quartiles, €/m², gap-from-median."""
from __future__ import annotations

import statistics
from typing import Optional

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


def _quantile(ordered: list[float], q: float) -> float:
    """Interpolate in a non-empty, sorted sample."""
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def stats(listings: list[Listing], metric: str = "price") -> dict:
    """Compute count/median/quartiles/mean for a metric across listings.

    `metric` ∈ {"price", "price_per_sqm", "surface"}.
    """
    if metric not in _METRICS:
        raise ValueError(f"unknown metric '{metric}'. known: {list(_METRICS)}")
    fn = _METRICS[metric]
    values = [v for v in (fn(l) for l in listings) if v is not None and v > 0]
    if not values:
        return {"metric": metric, "count": 0}
    mean = statistics.fmean(values)
    values.sort()
    return {
        "metric": metric,
        "count": len(values),
        "min": values[0],
        "max": values[-1],
        "mean": mean,
        "median": statistics.median(values),
        "p25": _quantile(values, 0.25),
        "p75": _quantile(values, 0.75),
    }


def with_gap_from_median(listings: list[Listing], metric: str = "price_per_sqm") -> list[dict]:
    """Return listings as dicts annotated with `value` + `gap_pct` (vs. median).

    Negative gap_pct = below median (cheaper). Use to filter for
    "≥20% below median price/m²" style queries.
    """
    if metric not in _METRICS:
        raise ValueError(f"unknown metric '{metric}'")
    fn = _METRICS[metric]
    values = [fn(listing) for listing in listings]
    positive = [v for v in values if v is not None and v > 0]
    median = statistics.median(positive) if positive else None
    out: list[dict] = []
    # equivalent mutant: each listing contributes one value, so strict never sees a length mismatch
    for listing, v in zip(listings, values, strict=True):
        d = listing.model_dump()
        d["_metric"] = metric
        d["_value"] = v
        if v is not None and median:
            d["_gap_pct"] = (v - median) / median * 100.0
        else:
            d["_gap_pct"] = None
        out.append(d)
    return out
