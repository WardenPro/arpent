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

import pytest

from mcp_scraper import brd, store
from mcp_scraper.adapters import leboncoin as lbc
from mcp_scraper.adapters.base import ScrapeAdapter, registry
from mcp_scraper.adapters.leboncoin import LeboncoinAdapter, _build_api_body
from mcp_scraper.filters import SearchFilters
from mcp_scraper.schemas import Listing, Location, Money, SearchResult


def _row(listing_id: str):
    with store._connect() as conn:
        return conn.execute(
            "SELECT kind, property_type, price FROM listings WHERE id=?", (listing_id,),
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
    from mcp_scraper.server import search

    out = asyncio.run(search(site="paged", filters={
        "kind": "for_sale", "property_type": "house", "city": f"Ville{paged.tag}"}))
    assert [lst["id"] for lst in out["listings"]] == [f"{paged.tag}-house"]
    assert "also_read" not in out

    house, flat = _row(f"{paged.tag}-house"), _row(f"{paged.tag}-flat")
    assert (house["kind"], house["property_type"]) == ("for_sale", "house")
    # Typed from the ad, not from the filter it failed: a flat, not a house.
    assert (flat["kind"], flat["property_type"], flat["price"]) == ("for_sale", "apartment", 90_000)


def test_get_listing_stores_the_ad_it_fetched(paged):
    from mcp_scraper.server import get_listing

    out = asyncio.run(get_listing(f"https://paged.test/ad/{paged.tag}"))
    assert out["id"] == f"{paged.tag}-detail"
    row = _row(f"{paged.tag}-detail")
    assert (row["kind"], row["property_type"], row["price"]) == ("for_rent", "apartment", 120_000)


def test_a_dossier_scrape_stores_the_whole_page(paged, monkeypatch):
    from mcp_scraper import dossier

    monkeypatch.setattr(registry, "get", lambda site_id: paged)
    out = asyncio.run(dossier._live_search(
        {"postal_code": "57000"}, "house", "for_sale", limit=10))
    assert out["n"] == 1
    assert _row(f"{paged.tag}-house") is not None
    assert _row(f"{paged.tag}-flat")["property_type"] == "apartment"
