"""Offline tests for aggregate stats helpers."""
from __future__ import annotations

import pytest

from mcp_scraper.aggregate import stats, with_gap_from_median
from mcp_scraper.schemas import Listing, Money


def make(price: float, surface: float | None = None) -> Listing:
    attrs = {"Surface habitable": f"{surface} m²"} if surface else {}
    return Listing(
        site="test",
        id=str(id(price)),
        url=f"https://x/{price}",
        title="t",
        price=Money(amount=price),
        attributes=attrs,
    )


def test_stats_price():
    ls = [make(100), make(200), make(300), make(400), make(500)]
    s = stats(ls, metric="price")
    assert s["count"] == 5
    assert s["min"] == 100
    assert s["max"] == 500
    assert s["median"] == 300
    assert s["mean"] == 300
    assert s["p25"] == 200
    assert s["p75"] == 400


def test_stats_price_per_sqm():
    ls = [make(100000, 50), make(200000, 50), make(300000, 50)]
    s = stats(ls, metric="price_per_sqm")
    assert s["count"] == 3
    assert s["median"] == 4000  # 200000/50


def test_stats_skips_missing_metric():
    ls = [make(100), make(200, 50)]  # only second has surface
    s = stats(ls, metric="price_per_sqm")
    assert s["count"] == 1
    assert s["median"] == 200 / 50


def test_stats_empty():
    assert stats([], metric="price") == {"metric": "price", "count": 0}


def test_stats_unknown_metric_raises():
    with pytest.raises(ValueError):
        stats([], metric="foo")


def test_gap_pct_below_median():
    ls = [make(100000, 50), make(200000, 50), make(400000, 50)]
    # median price/m² = 4000 ; the first is 2000/m² → -50% gap
    out = with_gap_from_median(ls, metric="price_per_sqm")
    gaps = [d["_gap_pct"] for d in out]
    assert gaps[0] == pytest.approx(-50.0)
    assert gaps[1] == pytest.approx(0.0)
    assert gaps[2] == pytest.approx(100.0)


def test_gap_pct_handles_missing_metric():
    ls = [make(100)]  # no surface
    out = with_gap_from_median(ls, metric="price_per_sqm")
    assert out[0]["_gap_pct"] is None
