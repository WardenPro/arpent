"""Stats helpers over Listing collections — median, quartiles, €/m², gap-from-median."""
from __future__ import annotations

import statistics
from typing import Optional

from .filters import listing_surface
from .schemas import Listing


def _price(l: Listing) -> Optional[float]:
    return l.price.amount if l.price else None


def _price_per_sqm(l: Listing) -> Optional[float]:
    p = _price(l)
    s = listing_surface(l)
    if p is None or s is None or s <= 0:
        return None
    return p / s


_METRICS = {
    "price": _price,
    "price_per_sqm": _price_per_sqm,
    "surface": listing_surface,
}


def _quantile(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    s = sorted(values)
    pos = q * (len(s) - 1)
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] * (1 - frac) + s[hi] * frac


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
    return {
        "metric": metric,
        "count": len(values),
        "min": min(values),
        "max": max(values),
        "mean": statistics.fmean(values),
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
    values = [v for v in (fn(l) for l in listings) if v is not None and v > 0]
    median = statistics.median(values) if values else None
    out: list[dict] = []
    for l in listings:
        v = fn(l)
        d = l.model_dump()
        d["_metric"] = metric
        d["_value"] = v
        if v is not None and median:
            d["_gap_pct"] = (v - median) / median * 100.0
        else:
            d["_gap_pct"] = None
        out.append(d)
    return out
