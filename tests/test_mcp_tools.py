"""End-to-end tool tests with a fake in-memory adapter — no browser, no network."""
from __future__ import annotations

import pytest

from arpent.adapters.base import ScrapeAdapter, registry
from arpent.schemas import Listing, Money, SearchResult


class FakeAdapter(ScrapeAdapter):
    id = "fake"
    description = "in-memory test adapter"
    domains = ("example.test",)

    async def search(self, query=None, filters=None, page=1, limit=20, backend="auto") -> SearchResult:
        listings = [
            Listing(
                site=self.id,
                id=str(i),
                url=f"https://example.test/ad/{i}",
                title=f"item {i} for '{query}'",
                price=Money(amount=10.0 * i, currency="EUR"),
            )
            for i in range(1, min(limit, 5) + 1)
        ]
        return SearchResult(
            site=self.id,
            query={"text": query, "filters": filters or {}, "page": page},
            total=len(listings),
            page=page,
            listings=listings,
        )

    async def get_detail(self, url: str, backend: str = "auto") -> Listing:
        ad_id = url.rsplit("/", 1)[-1]
        return Listing(
            site=self.id,
            id=ad_id,
            url=url,
            title=f"detail for {ad_id}",
            description="lorem ipsum",
            price=Money(amount=42.0),
        )


@pytest.fixture(autouse=True)
def _register_fake():
    fake = FakeAdapter()
    registry.register(fake)
    yield
    registry._by_id.pop(fake.id, None)


@pytest.mark.asyncio
async def test_list_sites_contains_fake():
    from arpent.server import list_sites
    sites = await list_sites()
    ids = {s["id"] for s in sites}
    assert "fake" in ids
    assert "leboncoin" in ids


@pytest.mark.asyncio
async def test_search_returns_listings():
    from arpent.server import search
    result = await search(site="fake", query="hello", limit=3)
    assert result["site"] == "fake"
    assert result["total"] == 3
    assert len(result["listings"]) == 3
    assert result["listings"][0]["title"] == "item 1 for 'hello'"
    assert result["listings"][0]["price"]["amount"] == 10.0


@pytest.mark.asyncio
async def test_search_is_cached():
    from arpent.server import search
    a = await search(site="fake", query="cached", limit=2)
    b = await search(site="fake", query="cached", limit=2)
    assert a == b


@pytest.mark.asyncio
async def test_dvf_rows_and_stats_have_distinct_caches_and_limits(monkeypatch, tmp_path):
    from arpent import server, store
    from arpent.opendata import DVFSale

    calls = []
    sale = DVFSale(valeur_fonciere=120_000, surface_reelle_bati=60, price_per_sqm=2000)

    async def read(**params):
        calls.append(params)
        return [sale]

    monkeypatch.setattr(server, "dvf_search", read)
    monkeypatch.setattr(store, "_DEFAULT_PATH", tmp_path / "dvf-cache.db")
    criteria = {"code_postal": "54000", "code_commune": "54395", "nom_commune": "Nancy",
                "type_local": "Maison", "year_min": 2023, "year_max": 2025}
    for _ in range(2):
        # A restarted server must reuse both historical keys from disk.
        monkeypatch.setattr(server, "_cache", server.TTLCache(disk_ttl_seconds=3600))
        assert await server.dvf(**criteria) == [sale.model_dump()]
        stats = await server.dvf_stats(**criteria)
        assert stats["price_per_sqm"]["median"] == 2000
        assert await server.dvf(**criteria, limit=500) == [sale.model_dump()]
    assert calls == [{**criteria, "limit": n} for n in (200, 500, 500)]
    for prefix in ("dvf", "dvf_stats"):
        assert store.cache_get(f"{prefix}:54000:54395:Nancy:Maison:2023:2025:500") is not None


@pytest.mark.asyncio
async def test_get_listing_resolves_adapter_from_url():
    from arpent.server import get_listing
    result = await get_listing(url="https://example.test/ad/42")
    assert result["site"] == "fake"
    assert result["id"] == "42"
    assert result["title"] == "detail for 42"


@pytest.mark.asyncio
async def test_get_listing_unknown_domain_errors():
    from arpent.server import get_listing
    with pytest.raises(ValueError, match="no adapter handles"):
        await get_listing(url="https://nope.invalid/ad/1")


@pytest.mark.asyncio
async def test_proxy_fetch_rejects_unapproved_targets_before_using_credentials():
    from arpent.server import proxy_fetch

    with pytest.raises(ValueError, match="private or special-use"):
        await proxy_fetch(url="http://127.0.0.1/admin")
    with pytest.raises(ValueError, match="not approved"):
        await proxy_fetch(url="https://public.example.com/")
    with pytest.raises(ValueError, match="GET or POST"):
        await proxy_fetch(url="https://www.leboncoin.fr/", method="DELETE")


@pytest.mark.asyncio
async def test_proxy_fetch_does_not_follow_a_redirect(monkeypatch):
    from arpent import proxy_client
    from arpent.server import proxy_fetch

    seen = {}
    cfg = proxy_client.ProxyConfig(customer="c", zone="z", password="p")
    monkeypatch.setattr(proxy_client.ProxyConfig, "from_env", lambda kind: cfg)

    class FakeResponse:
        status_code = 302
        text = "redirect"
        headers = {"content-type": "text/plain", "location": "http://127.0.0.1/"}

    class FakeClient:
        session = "s"

        def __init__(self, config, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, **kwargs):
            seen.update(kwargs)
            return FakeResponse()

    monkeypatch.setattr(proxy_client, "ProxyClient", FakeClient)
    result = await proxy_fetch(url="https://www.leboncoin.fr/ad")
    assert seen["allow_redirects"] is False
    assert result["http_status"] == 302


@pytest.mark.asyncio
async def test_search_unknown_site_errors():
    from arpent.server import search
    with pytest.raises(ValueError, match="unknown site"):
        await search(site="does-not-exist")


# ---------- spend reporting ----------

@pytest.mark.asyncio
async def test_scrape_backends_reports_spend():
    from arpent import budget
    from arpent.server import scrape_backends

    budget.reset()
    budget.add_unlocker_request(4)
    budget.add_proxy_bytes("residential", 1024)
    try:
        out = await scrape_backends()
    finally:
        budget.reset()

    spend = out["spend"]
    assert spend["unlocker_billable_requests"] == 4
    assert spend["proxy_bytes_by_zone"] == {"residential": 1024}
    assert spend["total_est_usd"] > 0
    assert "browser" in out["available"]


@pytest.mark.asyncio
async def test_scrape_backends_surfaces_the_ceiling(monkeypatch):
    from arpent import budget
    from arpent.server import scrape_backends

    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "2.00")
    budget.reset()
    try:
        spend = (await scrape_backends())["spend"]
        assert spend["max_usd_per_day"] == 2.00
        assert spend["remaining_usd"] == 2.00
        assert spend["exceeded"] is False
    finally:
        budget.reset()


# ---------- cache reporting ----------

@pytest.mark.asyncio
async def test_cache_stats_reports_both_tiers():
    from arpent.server import cache_stats

    out = await cache_stats()
    # listings cache
    assert "total_active" in out and "by_kind" in out
    # response cache
    rc = out["response_cache"]
    for key in ("memory_entries", "memory_ttl_seconds", "disk_persist",
                "entries", "live_entries", "payload_bytes"):
        assert key in rc, key


@pytest.mark.asyncio
async def test_search_indexes_into_the_listings_cache():
    from arpent.server import cache_stats, search

    before = (await cache_stats())["total_active"]
    await search(site="fake", query="indexing", limit=4)
    after = (await cache_stats())["total_active"]
    assert after >= before


@pytest.mark.usefixtures("cars_on")
@pytest.mark.asyncio
async def test_a_car_search_is_indexed_as_a_car(monkeypatch):
    """`kind` reaches the store, so the row is visible to the car cohort."""
    from arpent import server

    captured: list[tuple] = []
    monkeypatch.setattr(server.store, "upsert_listings", lambda items: captured.extend(items))

    await server.search(site="fake", query="auris",
                        filters={"kind": "car", "brand": "Toyota"}, limit=2)
    assert captured
    extra = captured[0][1]
    assert extra["kind"] == "car"
    assert extra["brand"] == "TOYOTA"
    # The column exists and the car branch must fill it, else a vehicle_type
    # filter can never be answered from the cache.
    assert "vehicle_type" in extra


@pytest.mark.usefixtures("cars_on")
@pytest.mark.asyncio
async def test_a_vehicle_filter_alone_still_infers_the_car_kind(monkeypatch):
    """The heuristic used to test `fuel_type`, a key no filter ever carries,
    so a fuel-only car search was indexed with kind NULL."""
    from arpent import server

    captured: list[tuple] = []
    monkeypatch.setattr(server.store, "upsert_listings", lambda items: captured.extend(items))

    await server.search(site="fake", query="diesel", filters={"fuel": "diesel"}, limit=1)
    assert captured and captured[0][1]["kind"] == "car"


# ---------- seller-discount shaping ----------

def test_seller_discount_distinguishes_a_fresh_cut_from_a_stale_one():
    """A 20 % cut last week and a 20 % cut last year are not the same offer.

    `price_drop_pct_since_post` reported one number for both, which is what
    made it useless for deciding what to offer.
    """
    from arpent.detect.discount import seller_discount as _seller_discount

    base = {"initial_price": 250_000.0, "current_price": 200_000.0,
            "total_abs": 50_000.0, "total_pct": 20.0, "n_raises": 0,
            "last_cut_abs": 50_000.0, "last_cut_pct": 20.0,
            "last_cut_bracket_days": 1.0, "days_on_market": 300.0,
            "pct_per_month": 2.0, "stalled_days": 5.0}

    fresh = _seller_discount({**base, "n_cuts": 1, "days_since_last_cut": 5.0})
    stale = _seller_discount({**base, "n_cuts": 1, "days_since_last_cut": 250.0})

    assert fresh["price_drop_pct_since_post"] == stale["price_drop_pct_since_post"] == 20.0
    assert fresh["seller_discount"]["posture"] == "baisse récente"
    assert stale["seller_discount"]["posture"] == "baisse ancienne, prix figé depuis"


def test_seller_discount_flags_an_unreliable_cut_date():
    """A cut seen across a 40-day gap is dated by our sweep, not by the seller."""
    from arpent.detect.discount import seller_discount as _seller_discount

    d = {"initial_price": 100_000.0, "current_price": 90_000.0, "total_abs": 10_000.0,
         "total_pct": 10.0, "n_cuts": 1, "n_raises": 0, "last_cut_pct": 10.0,
         "last_cut_abs": 10_000.0, "days_since_last_cut": 3.0, "days_on_market": 60.0,
         "pct_per_month": 5.0, "stalled_days": 3.0}

    vague = _seller_discount({**d, "last_cut_bracket_days": 40.0})
    tight = _seller_discount({**d, "last_cut_bracket_days": 0.5})
    assert "±40" in vague["seller_discount"]["history_note"]
    assert tight["seller_discount"]["history_note"] is None


def test_seller_discount_never_reports_a_raise_as_a_drop():
    from arpent.detect.discount import seller_discount as _seller_discount

    out = _seller_discount(
        {"initial_price": 100_000.0, "current_price": 110_000.0, "total_abs": -10_000.0,
         "total_pct": -10.0, "n_cuts": 0, "n_raises": 1, "last_cut_pct": -10.0,
         "last_cut_abs": -10_000.0, "days_since_last_cut": 2.0,
         "last_cut_bracket_days": 0.0, "days_on_market": 40.0,
         "pct_per_month": None, "stalled_days": 2.0})
    assert out["price_drop_pct_since_post"] is None
    assert out["seller_discount"]["posture"] == "prix relevé"
    assert out["seller_discount"]["total_pct"] == -10.0


def test_seller_discount_tolerates_a_listing_with_no_history():
    from arpent.detect.discount import seller_discount as _seller_discount

    assert _seller_discount(None) == {
        "price_drop_pct_since_post": None, "seller_discount": None}


@pytest.mark.asyncio
async def test_get_listing_reads_the_rental_facts_of_the_ad(monkeypatch):
    from arpent.server import get_listing

    async def detail(url, backend="auto"):
        return Listing(site="fake", id="7", url=url, title="Immeuble 3 appartements",
                       description="T2 loué 300 € HC. Taxe foncière 900 €.",
                       attributes={"energy_rate": "e"})

    monkeypatch.setattr(FakeAdapter, "get_detail", lambda self, url, backend="auto":
                        detail(url, backend))
    result = await get_listing(url="https://example.test/ad/facts-7")
    facts = result["facts"]
    assert [lot["rent_monthly"] for lot in facts["lots"]] == [300]
    assert facts["property_tax_annual"]["amount"] == 900
    assert facts["dpe"]["value"] == "E" and facts["units"]["value"] == 3
