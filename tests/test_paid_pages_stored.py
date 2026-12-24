"""Every ad on a paid page is stored, and a page is always paid for whole.

A leboncoin page costs the same whether the caller keeps one ad or all of
them. So the finder API is always asked for a full page, the next page starts
where that one ended, and the ads the caller's filters or `limit` set aside are
stored anyway: someone else's search may want exactly them.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from unittest.mock import AsyncMock

import pytest

from arpent import brd, market, search_index, store
from arpent.adapters import leboncoin as lbc
from arpent.adapters.base import ScrapeAdapter, registry
from arpent.adapters.leboncoin import LeboncoinAdapter, _build_api_body
from arpent.detect import immo
from arpent.filters import SearchFilters
from arpent.opendata import DVFSale
from arpent.schemas import Listing, Location, Money, SearchResult


def _row(listing_id: str):
    with store._connect() as conn:
        return conn.execute(
            "SELECT kind, property_type, department, price, surface, rooms, dpe FROM listings WHERE id=?",
            (listing_id,),
        ).fetchone()


def _listing(listing_id: str, *, price: float, kind_url: str = "ventes_immobilieres",
             type_de_bien: str = "Maison") -> Listing:
    return Listing(
        site="leboncoin", id=listing_id,
        url=f"https://www.leboncoin.fr/ad/{kind_url}/{listing_id}",
        title=f"Annonce {listing_id}", price=Money(amount=price),
        location=Location(city="Metz", zipcode="57000"),
        attributes={"Type de bien": type_de_bien},
    )


# ------------------------------------------------------------ finder API page

@pytest.mark.parametrize("offset", [0, 35, 70])
def test_the_finder_api_is_always_asked_for_a_full_page(offset):
    body = json.loads(_build_api_body(
        None, SearchFilters(kind="for_sale", city="Metz", zipcode="57000"), offset))
    assert body["limit"] == lbc._API_PAGE_SIZE
    assert body["offset"] == offset


@pytest.fixture
def finder(monkeypatch):
    """A finder API with 200 ads, ids from 1: even ids at 100 k€, odd ids at 200 k€."""
    monkeypatch.setattr(brd, "is_enabled", lambda: True)
    monkeypatch.setattr(LeboncoinAdapter, "_proxy_ready", staticmethod(lambda: False))
    asked: list[int] = []

    async def fetch_api(self, query, filters, offset):
        asked.append(offset)
        return [
            {"list_id": n, "subject": f"Maison {n}", "price": [100_000 if n % 2 == 0 else 200_000]}
            for n in range(offset + 1, offset + lbc._API_PAGE_SIZE + 1)
        ], 200

    monkeypatch.setattr(LeboncoinAdapter, "_fetch_api", fetch_api)
    return asked


def test_a_search_reads_each_page_whole_and_skips_no_ad(finder):
    # 20 ads under 150 k€ wanted: page 1 holds 17 of them, so a second page is
    # read. It must start at offset 35, right after the 35 the first page returned.
    res = asyncio.run(LeboncoinAdapter()._search_with(
        query=None,
        filters=SearchFilters(kind="for_sale", city="Metz", zipcode="57000",
                              price_max=150_000),
        start_page=1, limit=20,
    ))
    assert finder == [0, 35]
    assert len(res.listings) == 20
    assert all(lst.price.amount <= 150_000 for lst in res.listings)
    # Every ad of both pages was read and comes back, returned or not.
    assert sorted(int(lst.id) for lst in res.everything_read()) == list(range(1, 71))
    assert res.scanned == 70
    assert len(res.also_read) == 50


def test_the_ads_read_but_not_returned_stay_out_of_the_response():
    res = SearchResult(site="leboncoin", query={}, listings=[_listing("a", price=1.0)],
                       also_read=[_listing("b", price=2.0)])
    dumped = res.model_dump()
    assert "also_read" not in dumped
    assert [d["id"] for d in dumped["listings"]] == ["a"]


# ------------------------------------------------------------ the search tool

class _PagedSite(ScrapeAdapter):
    """Returns one house and reads, on the same paid page, a flat it rejected."""

    id = "paged"
    description = "paid page test adapter"
    domains = ("paged.test",)

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.details = 0

    async def search(self, query=None, filters=None, page=1, limit=20, backend="auto"):
        return SearchResult(
            site=self.id, query={"filters": filters or {}}, total=2, scanned=2, page=page,
            listings=[_listing(f"{self.tag}-house", price=150_000)],
            also_read=[_listing(f"{self.tag}-flat", price=90_000, type_de_bien="Appartement")],
        )

    async def get_detail(self, url, backend="auto"):
        self.details += 1
        return _listing(f"{self.tag}-detail", price=120_000, kind_url="locations",
                        type_de_bien="Appartement")


@pytest.fixture
def paged():
    adapter = _PagedSite(uuid.uuid4().hex[:8])
    registry.register(adapter)
    yield adapter
    registry._by_id.pop(adapter.id, None)


def test_search_stores_the_ads_its_filters_rejected(paged):
    from arpent.server import search

    out = asyncio.run(search(site="paged", filters={
        "kind": "for_sale", "property_type": "house", "city": f"Ville{paged.tag}"}))
    assert [lst["id"] for lst in out["listings"]] == [f"{paged.tag}-house"]
    assert "also_read" not in out

    house, flat = _row(f"{paged.tag}-house"), _row(f"{paged.tag}-flat")
    assert (house["kind"], house["property_type"]) == ("for_sale", "house")
    # Typed from the ad, not from the filter it failed: a flat, not a house.
    assert (flat["kind"], flat["property_type"], flat["price"]) == ("for_sale", "apartment", 90_000)


def test_get_listing_stores_the_ad_it_fetched(paged):
    from arpent.server import get_listing

    out = asyncio.run(get_listing(f"https://paged.test/ad/{paged.tag}"))
    assert out["id"] == f"{paged.tag}-detail"
    row = _row(f"{paged.tag}-detail")
    assert (row["kind"], row["property_type"], row["price"]) == ("for_rent", "apartment", 120_000)


@pytest.mark.parametrize("text, full", [("Toiture à prévoir.", 1), (None, None)])
async def test_an_ads_own_page_gives_its_whole_text(text, full):
    ad = _listing(f"own-{uuid.uuid4().hex}", price=130_000).model_copy(update={"description": text})
    assert await search_index.index_detail(ad, ad.url) == ad
    with store._connect() as conn:
        row = conn.execute("SELECT description, full_text FROM listings WHERE id=?", (ad.id,)).fetchone()
    assert tuple(row) == (text, full)


async def test_an_ads_page_is_stored_with_the_ad_its_search_found():
    """SeLoger's page carries another id than its cards: stored apart, the ad would
    stay in part, and its page be paid for at every question."""
    tag = uuid.uuid4().hex
    card = _listing(f"card-{tag}", price=130_000).model_copy(update={"description": "Immeuble…"})
    await search_index.index(SearchResult(site="leboncoin", query={}, listings=[card]))
    page = card.model_copy(update={"id": f"page-{tag}", "description": "Immeuble. Toiture à prévoir."})
    assert (await search_index.index_detail(page, card.url)).id == card.id
    assert _row(page.id) is None
    with store._connect() as conn:
        row = conn.execute("SELECT description, full_text FROM listings WHERE id=?",
                           (card.id,)).fetchone()
    assert tuple(row) == ("Immeuble. Toiture à prévoir.", 1)
    assert store.id_at("https://www.leboncoin.fr/ad/nowhere") is None


def test_a_dossier_scrape_stores_the_whole_page(paged, monkeypatch):
    from arpent import dossier

    monkeypatch.setattr(registry, "get", lambda site_id: paged)
    out = asyncio.run(dossier._live_search(
        {"postal_code": "57000"}, "house", "for_sale", limit=10))
    assert out["n"] == 1
    assert _row(f"{paged.tag}-house") is not None
    assert _row(f"{paged.tag}-flat")["property_type"] == "apartment"


async def test_indexing_only_rejected_ads_leaves_selected_ones_to_the_detector(paged):
    page = await paged.search()
    await search_index.index(page, {"kind": "for_sale", "property_type": "house"}, returned=False)
    assert _row(page.listings[0].id) is None
    assert _row(page.also_read[0].id)["property_type"] == "apartment"


@pytest.fixture
async def property_page(paged, monkeypatch):
    page = await paged.search()
    monkeypatch.setattr(paged, "search", AsyncMock(return_value=page))
    monkeypatch.setattr(registry, "get", lambda site_id: paged)
    sales = [DVFSale(surface_reelle_bati=100, price_per_sqm=v) for v in range(1800, 2300, 100)]
    monkeypatch.setattr(immo, "dvf_search", AsyncMock(return_value=sales))
    monkeypatch.setattr(immo, "ods_market_stats", AsyncMock(return_value=None))
    monkeypatch.setattr(immo.market, "local_markets", AsyncMock(return_value={}))
    return page


async def test_property_detector_scores_only_the_selected_ad_but_keeps_both(paged, property_page):
    house = property_page.listings[0]
    house.attributes.update({"Surface": "100 m²", "DPE": "C", "Pièces": "4"})
    house.location.lat, house.location.lng = 49.1, 6.2

    found = await immo.run(city="Metz", property_type="immeuble")
    assert paged.search.call_args.kwargs["query"] == "immeuble de rapport"
    assert paged.search.call_args.kwargs["filters"] == {"kind": "for_sale", "city": "Metz"}
    assert immo.market.local_markets.call_args.args[0][0].surface == 100
    stored = _row(house.id)
    assert stored["property_type"] == "immeuble" and stored["rooms"] == 4
    assert _row(f"{paged.tag}-flat")["property_type"] == "apartment"
    result, = found["results"]
    assert result["surface"] == stored["surface"] == 100
    assert result["price_per_sqm"] == 1500 and result["decote_pct"] == 25
    assert result["dpe"] == stored["dpe"] == "C"
    assert result["market_reference"] == "dvf_commune"


async def test_without_dvf_a_building_is_compared_only_to_other_buildings(paged, property_page):
    city = f"Ville{paged.tag}"
    building = property_page.listings[0]
    flat = property_page.also_read[0]
    for ad in (building, flat):
        ad.location.city = city
        ad.attributes["Surface"] = "100 m²"
    peers = [_listing(f"{paged.tag}-{i}", price=200_000, type_de_bien="Immeuble") for i in range(5)]
    viager = _listing(f"{paged.tag}-viager", price=50_000, type_de_bien="Immeuble")
    viager.description = "Immeuble de rapport en viager occupé"
    peers.append(viager)
    for ad in peers:
        ad.location.city = city
    store.upsert_listings((ad, {"kind": "for_sale", "property_type": "immeuble", "surface": 100})
                          for ad in peers)
    immo.dvf_search.return_value = []

    found = await immo.run(city=city, property_type="immeuble")
    [result] = found["results"]
    assert result["market_reference"] == "cache_listings"
    assert result["cohort_size"] == 5  # excludes the building itself, the viager and the flat
    assert result["decote_pct"] == 25


async def test_house_search_uses_local_candidates_and_accounts_for_dpe(paged, property_page):
    def house(key, dpe=None):
        ad = _listing(f"{paged.tag}-{key}", price=150_000)
        ad.title = "Maison à Metz"
        ad.location = Location(city="Metz", lat=49.1, lng=6.2)
        ad.attributes["Surface"] = "100 m²"
        if dpe:
            ad.attributes["DPE"] = dpe
        return ad

    good, poor, unknown = house("c", "C"), house("g", "G"), house("unknown")
    unlocated, unsized = house("unlocated"), house("unsized")
    unlocated.location.lat = None
    del unsized.attributes["Surface"]
    viager, wanted, symbolic = house("rente"), house("buyer"), house("symbolic")
    viager.description = "Vente en viager"
    wanted.title = "Nous cherchons une maison à Metz"
    symbolic.price = Money(amount=1)
    property_page.listings = [good, poor, unknown, unlocated, unsized, viager, wanted, symbolic]

    found = await immo.run(city="Metz", property_type="house", department="57")
    assert paged.search.call_args.kwargs["filters"]["property_type"] == "house"
    stored = _row(good.id)
    assert (stored["kind"], stored["property_type"], stored["department"]) == ("for_sale", "house", "57")
    candidates = immo.market.local_markets.call_args.args[0]
    assert [c.key for c in candidates] == [good.id, poor.id, unknown.id]
    results = {r["url"]: r for r in found["results"]}
    assert unsized.url not in results and results[unlocated.url]["market_reference"] == "dvf_commune"
    for special in (viager, wanted, symbolic):
        assert special.url not in results and _row(special.id)["price"] == special.price.amount
    assert results[unknown.url]["dpe"] == "—"
    assert results[poor.url]["penalties"] != results[good.url]["penalties"]
    assert results[poor.url]["score"] < results[good.url]["score"]


async def test_a_parking_without_a_surface_is_still_priced_as_a_unit(property_page):
    box = property_page.listings[0]
    box.attributes["Type de bien"] = "Parking"
    box.location.lat, box.location.lng = 49.1, 6.2
    box.price = Money(amount=10_000)
    immo.market.local_markets.return_value = {box.id: market.LocalMarket(
        n=8, median_ppsqm=15_000, p25_ppsqm=14_000, p75_ppsqm=16_000,
        radius_m=200, sample=[15_000] * 8, basis=market.UNIT,
    )}
    found = await immo.run(city="Metz", property_type="parking")
    [candidate] = immo.market.local_markets.call_args.args[0]
    assert (candidate.key, candidate.surface) == (box.id, 0)
    [result] = found["results"]
    assert result["basis"] == market.UNIT and result["price_per_sqm"] == 10_000
