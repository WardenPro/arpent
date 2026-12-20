"""La Centrale reference price: the `kind` each source reports.

The anchor treats an asking price and an argus cote differently (see
`hedonic.anchor_bias`), so the kind has to be right where the number is made.
The HTTP layer is stubbed: nothing leaves the machine.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from arpent import brd
from arpent.adapters import lacentrale

# Five listing cards with JSON-LD offers: median 10 000.
LISTINGS_HTML = "".join(
    '<script type="application/ld+json">'
    f'{{"@type": "Product", "offers": {{"price": {price}}}}}'
    "</script>"
    for price in (9_000, 9_500, 10_000, 10_500, 11_000)
)


@pytest.mark.asyncio
async def test_a_lacentrale_median_is_an_asking_price(monkeypatch):
    async def fake_fetch(url):
        return LISTINGS_HTML

    monkeypatch.setattr(brd, "fetch_html", fake_fetch)
    ref = await lacentrale.LaCentraleAdapter().reference_price(
        brand="Peugeot", model="208", year=2018, mileage_km=60_000)
    assert ref["source"] == "lacentrale"
    assert ref["kind"] == "asking_price"
    assert ref["price"] == 10_000


@pytest.mark.asyncio
async def test_the_argus_fallback_is_a_cote(monkeypatch):
    async def fake_fetch(url):
        if "lacentrale" in url:
            raise RuntimeError("lacentrale blocked")
        return "<main>Cote de la voiture : 9800 €</main>"

    monkeypatch.setattr(brd, "fetch_html", fake_fetch)
    ref = await lacentrale.LaCentraleAdapter().reference_price(
        brand="Peugeot", model="208", year=2018, mileage_km=60_000)
    assert ref["source"] == "argus"
    assert ref["kind"] == "cote"
    assert ref["price"] == 9_800


@pytest.mark.parametrize("size,low,high", [(9, 1000, 9000), (10, 2000, 10000), (11, 2000, 10000)])
async def test_lacentrale_price_bounds_change_at_ten_valid_offers(monkeypatch, size, low, high):
    html = " ".join(f"{n * 1000} €" for n in range(size, 0, -1)) + " 200001 €"
    fetch = AsyncMock(return_value=html)
    monkeypatch.setattr(brd, "fetch_html", fetch)
    ref = await lacentrale.LaCentraleAdapter().reference_price("Peugeot", "208", 2018, 60_000)
    assert ref["sample_size"] == size and ref["price"] == (size + 1) * 500
    assert (ref["low"], ref["high"]) == (low, high)
    fetch.assert_awaited_once_with(ref["url"])


async def test_a_thin_sample_falls_back_to_the_full_argus_range(monkeypatch):
    catalog = "1000 € 9000 € 9500 € 200000 € 200001 €"
    guide = " ".join(f"{n * 1000} €" for n in range(1, 12))
    fetch = AsyncMock(side_effect=[catalog, guide])
    monkeypatch.setattr(brd, "fetch_html", fetch)
    ref = await lacentrale.LaCentraleAdapter().reference_price("Peugeot", "208", 2018, 60_000)
    assert fetch.await_count == 2
    assert ref["source"] == "argus" and ref["kind"] == "cote"
    assert (ref["low"], ref["price"], ref["high"]) == (1000, 6000, 11000)
