"""La Centrale reference price: the `kind` each source reports.

The anchor treats an asking price and an argus cote differently (see
`hedonic.anchor_bias`), so the kind has to be right where the number is made.
The HTTP layer is stubbed: nothing leaves the machine.
"""
from __future__ import annotations

import pytest

from mcp_scraper import brd
from mcp_scraper.adapters import lacentrale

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
