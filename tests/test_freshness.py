"""Freshness of an area: `search` answers from the store when the area is recent.

The end-to-end tests go through the real `search` tool with a counting fake
adapter: the number of upstream calls is the thing being tested — each one is
a paid BrightData request in production.
"""
from __future__ import annotations

import asyncio
import time
import uuid

import pytest

from arpent import freshness, insee, store
from arpent.adapters.base import ScrapeAdapter, registry
from arpent.filters import NearFilter, SearchFilters
from arpent.schemas import Listing, Location, Money, SearchResult
from arpent.text import fold

DAY = 86400


# ------------------------------------------------------------------ fake site

class CountingAdapter(ScrapeAdapter):
    """Announces `available` ads in the asked city and returns up to `limit`."""

    id = "fresh"
    description = "counting test adapter"
    domains = ("fresh.test",)

    def __init__(self) -> None:
        self.calls = 0
        self.available = 6
        self.delay = 0.0
        # How the site writes the town of its ads, when not as it was asked.
        self.label: str | None = None

    async def search(self, query=None, filters=None, page=1, limit=20, backend="auto"):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        f = filters or {}
        city, zipcode = f.get("city") or "Metz", f.get("zipcode") or "57000"
        ads = [
            Listing(site=self.id, id=f"{city}-{i}", url=f"https://fresh.test/ad/{city}-{i}",
                    title=f"Maison {i} à {city}", price=Money(amount=100_000.0 * i),
                    location=Location(city=self.label or city, zipcode=zipcode,
                                      lat=49.1, lng=6.17))
            for i in range(1, self.available + 1)
        ]
        ads = [a for a in ads if f.get("price_max") is None
               or a.price.amount <= f["price_max"]]
        kept = ads[:limit]
        return SearchResult(
            site=self.id, query={"filters": f}, total=len(ads), page=page,
            # Read up to the ad that filled the page, as leboncoin does.
            scanned=len(kept) if len(kept) == limit else len(ads),
            listings=kept,
        )

    async def get_detail(self, url, backend="auto"):  # pragma: no cover - unused
        raise NotImplementedError


@pytest.fixture
def site():
    adapter = CountingAdapter()
    registry.register(adapter)
    yield adapter
    registry._by_id.pop(adapter.id, None)


@pytest.fixture
def city():
    """A city no other test has searched: the listings DB is per session."""
    return f"Ville{uuid.uuid4().hex[:8]}"


async def _search(city, *, limit=20, page=1, **kw):
    from arpent.server import search

    filters = {"kind": "for_sale", "property_type": "house", "city": city,
               **kw.pop("filters", {})}
    return await search(site="fresh", filters=filters, limit=limit, page=page, **kw)


# ------------------------------------------------------------------ areas

def test_area_follows_leboncoin_precedence():
    near = NearFilter(lat=49.1, lng=6.17, radius_m=5000)
    assert freshness.area_of(SearchFilters(near=near, city="Metz")).kind == "near"
    a = freshness.area_of(SearchFilters(city="Metz", zipcode="57000"))
    assert (a.kind, a.value, a.departments) == ("zipcode", "57000", frozenset({"57"}))
    assert freshness.area_of(SearchFilters(city="Écrouves")).value == "ecrouves"
    assert freshness.area_of(SearchFilters(city="-")) is None
    assert freshness.area_of(SearchFilters(department="2a")).value == "2A"
    assert freshness.area_of(SearchFilters(kind="for_sale")) is None


def test_a_department_contains_its_postcodes_but_not_a_bare_city():
    dept = freshness.Area("department", "57")
    assert dept.contains(freshness.area_of(SearchFilters(zipcode="57000")))
    assert dept.contains(freshness.area_of(SearchFilters(city="Metz", department="57")))
    assert not dept.contains(freshness.area_of(SearchFilters(zipcode="54000")))
    # Without a postcode or a department, nothing says Metz is in the 57.
    assert not dept.contains(freshness.area_of(SearchFilters(city="Metz")))


def test_a_circle_contains_the_circles_inside_it():
    big = freshness.Area("near", "49.10000,6.17000,10000")
    assert big.contains(freshness.Area("near", "49.11000,6.17000,5000"))
    assert not big.contains(freshness.Area("near", "49.10000,6.17000,20000"))
    assert not big.contains(freshness.Area("near", "49.20000,6.17000,5000"))


@pytest.mark.parametrize("sweep,request_,ok", [
    ({}, {"price_max": 300_000}, True),
    ({"price_max": 300_000}, {"price_max": 200_000}, True),
    ({"price_max": 300_000}, {"price_max": 400_000}, False),
    ({"price_max": 300_000}, {}, False),
    ({"price_min": 100_000}, {"price_min": 150_000}, True),
    ({"property_type": "house"}, {"property_type": "apartment"}, False),
    ({"dpe": ["A", "B", "C"]}, {"dpe": ["A", "B"]}, True),
    ({"dpe": ["A"]}, {"dpe": ["A", "B"]}, False),
    ({"features": ["garden"]}, {"features": ["garden", "pool"]}, True),
    ({"features": ["garden", "pool"]}, {"features": ["garden"]}, False),
    ({"model": "clio"}, {"model": "clio v"}, True),
])
def test_a_sweep_covers_only_requests_at_least_as_narrow(sweep, request_, ok):
    assert freshness.covers(sweep, request_) is ok


def test_scope_folds_spellings_and_drops_location():
    sf = SearchFilters(kind="car", brand="Citroën", city="Metz", dpe=["b", "a"])
    assert freshness.scope_of(sf) == {"brand": "citroen", "dpe": ["A", "B"]}


def test_searches_the_cache_cannot_answer_are_left_alone():
    assert freshness.request_of("x", None, SearchFilters(city="Metz"), 1, 20) is None
    assert freshness.request_of("x", None, SearchFilters(kind="for_sale"), 1, 20) is None
    odd = SearchFilters(kind="for_sale", city="Metz", u_unknown="1")
    assert freshness.request_of("x", None, odd, 1, 20) is None


def test_stored_search_includes_both_price_limits_and_the_minimum_area(city):
    samples = [(99_999, 60), (100_000, 50), (110_000, 49), (120_000, 70), (120_001, 70)]
    store.upsert_listings(
        (Listing(site="fresh", id=f"{city}-{price}", url="u", title="Maison",
                 price=Money(amount=price), location=Location(city=city)),
         {"kind": "for_sale", "surface": area})
        for price, area in samples
    )
    filters = SearchFilters(kind="for_sale", city=city, price_min=100_000, price_max=120_000,
                            surface_min=50)
    total, rows = freshness.stored(freshness.request_of("fresh", None, filters, 1, 10), 0)
    assert total == 2 and {row["price"] for row in rows} == {100_000, 120_000}


def test_stored_search_combines_keywords_synonyms_and_unknown_features(city):
    descriptions = ["Vue, garage et véranda", "Vue et place de stationnement",
                    "Vue et véranda", "Garage et véranda"]
    store.upsert_listings(
        (Listing(site="fresh", id=f"{city}-{i}", url="u", title="Maison",
                 description=text, location=Location(city=city)), {"kind": "for_sale"})
        for i, text in enumerate(descriptions)
    )
    filters = SearchFilters(kind="for_sale", city=city, features=["PARKING", "VERANDA"])
    req = freshness.request_of("fresh", "Vue", filters, 1, 10)
    total, rows = freshness.stored(req, 0)
    assert total == 1
    assert rows[0]["id"] == f"{city}-0"


# ------------------------------------------------------------------ leases

def test_a_lease_has_one_holder_until_released_or_expired(tmp_path):
    db = tmp_path / "l.db"
    assert store.lease_acquire("k", "a", 60, path=db)
    assert not store.lease_acquire("k", "b", 60, path=db)
    assert store.lease_acquire("k", "a", 60, path=db)          # re-entrant for its owner
    store.lease_release("k", "b", path=db)                     # not b's to release
    assert not store.lease_acquire("k", "b", 60, path=db)
    store.lease_release("k", "a", path=db)
    assert store.lease_acquire("k", "b", 60, path=db)
    assert store.lease_acquire("dead", "x", -1, path=db)       # already expired
    assert store.lease_acquire("dead", "y", 60, path=db)


def test_sweeps_are_listed_newest_first_inside_the_window(tmp_path):
    db = tmp_path / "s.db"
    now = int(time.time())
    for value, age in (("57", 1), ("54", 2), ("67", 10)):
        store.sweep_record(site="s", kind="for_sale", area_kind="department",
                           area_value=value, scope="{}", swept_at=now - age * DAY, path=db)
    rows = store.sweeps_since("s", "for_sale", now - 5 * DAY, path=db)
    assert [r["area_value"] for r in rows] == ["57", "54"]


# ------------------------------------------------------------------ search tool

async def test_a_second_search_of_the_same_area_costs_nothing(site, city):
    first = await _search(city)
    second = await _search(city)
    assert site.calls == 1
    assert first["source"] == "live" and second["source"] == "cache"
    assert second["freshness"]["complete"] is True
    assert {l["id"] for l in second["listings"]} == {l["id"] for l in first["listings"]}
    assert second["total"] == 6


# leboncoin writes the town of an ad with its postcode, often its neighbourhood.
@pytest.mark.parametrize("typed", [
    "Saint-Étienne-de-{}", "saint etienne de {}", "St Etienne de {}",
    "SAINT\u00a0ETIENNE\u2011DE\u00a0{}", "Saint-Étienne-de-{} 42000",
])
async def test_the_cache_reads_a_town_as_the_site_writes_it(site, city, typed):
    site.label = f"Saint-Étienne-de-{city} 42000 Centre"
    first = await _search(typed.format(city))
    second = await _search(typed.format(city))
    assert site.calls == 1
    assert (first["source"], second["source"]) == ("live", "cache")
    assert second["total"] == 6
    assert {l["id"] for l in second["listings"]} == {l["id"] for l in first["listings"]}
    assert second["listings"][0]["location"]["city"] == site.label


async def test_two_spellings_of_a_town_are_one_area(site, city):
    site.label = f"Vandœuvre-lès-{city} 54500"
    await _search(f"Vandoeuvre les {city}")
    again = await _search(f"Vandœuvre-lès-{city}")
    assert site.calls == 1
    assert (again["source"], again["total"]) == ("cache", 6)
    assert again["freshness"]["area"] == f"city:vandoeuvre les {city.lower()}"


async def test_a_town_is_not_read_for_its_neighbour_of_a_longer_name(site, city):
    site.label = f"Saint-Étienne-de-{city} 42000"
    await _search(f"Saint-Étienne-de-{city}")
    site.label = f"Saint-Étienne-de-{city}-le-Haut 42100"
    other = await _search(f"Saint-Étienne-de-{city}-le-Haut")
    assert (site.calls, other["source"], other["total"]) == (2, "live", 6)
    back = await _search(f"Saint-Étienne-de-{city}")
    assert (site.calls, back["source"], back["total"]) == (2, "cache", 6)
    assert {l["location"]["city"] for l in back["listings"]} == {
        f"Saint-Étienne-de-{city} 42000"}


@pytest.mark.parametrize("label", [
    "Saint-Étienne 42000 Centre", "Vandœuvre-lès-Nancy 54500", "L'Haÿ-les-Roses",
    "Lyon 3e Arrondissement", "St-Denis Cedex", "Paris 75015",
])
def test_a_town_already_under_its_key_or_the_former_one_reads_the_same(label):
    """What lets `area_sweeps` keep its rows: the key of a key, and of what
    `fold` wrote before it, is the key."""
    key = store.town_key(label)
    assert store.town_key(key) == store.town_key(fold(label)) == key
    # The coverage of a commune reads the same rows, arrondissements folded in.
    assert insee.normalize_name(key) == insee.normalize_name(label)


def test_the_store_reads_a_town_under_its_key_in_sql(tmp_path):
    with store._connect(tmp_path / "listings.db") as conn:
        assert conn.execute(
            "SELECT town_key('Saint-Étienne 42000 Centre'), town_key('Lyon 3e Arrondissement'),"
            " town_key(NULL)").fetchone()[:] == (
                "saint etienne", "lyon 3e arrondissement", "")


def test_an_arrondissement_is_not_its_city():
    """A search of one arrondissement read that one only: it does not answer for the city."""
    whole = freshness.area_of(SearchFilters(city="Lyon"))
    third = freshness.area_of(SearchFilters(city="Lyon 3e Arrondissement"))
    assert (whole.value, third.value) == ("lyon", "lyon 3e arrondissement")
    assert not whole.contains(third) and not third.contains(whole)


async def test_an_area_recorded_under_the_former_key_still_answers(site, city):
    """`area_sweeps` holds the towns as `fold` wrote them, hyphens and ligature
    kept: they are read under today's key, without a migration."""
    name = f"Vandœuvre-lès-{city}"
    filters = SearchFilters(kind="for_sale", property_type="house", city=name)
    req = freshness.request_of("fresh", None, filters, 1, 20)
    store.upsert_listings(
        (Listing(site="fresh", id=f"{city}-{i}", url="u", title="Maison",
                 price=Money(amount=100_000.0), location=Location(city=f"{name} 54500")),
         {"kind": "for_sale", "property_type": "house"})
        for i in range(3))
    former = fold(name)
    assert former == f"vandœuvre-les-{city.lower()}" != req.area.value
    store.sweep_record(site="fresh", kind="for_sale", area_kind="city", area_value=former,
                       scope=req.scope_json, total=3, scanned=3, complete=True)
    out = await _search(f"Vandoeuvre les {city}")
    assert (site.calls, out["source"], out["total"]) == (0, "cache", 3)
    assert out["freshness"]["area"] == f"city:{former}"


async def test_a_narrower_search_is_answered_by_a_wider_one(site, city):
    await _search(city)
    narrow = await _search(city, filters={"price_max": 300_000})
    assert site.calls == 1
    assert narrow["source"] == "cache"
    assert sorted(l["price"]["amount"] for l in narrow["listings"]) == [100_000, 200_000, 300_000]
    assert narrow["total"] == 3


async def test_a_wider_or_different_search_goes_live(site, city):
    await _search(city, filters={"price_max": 300_000})
    wider = await _search(city)
    assert wider["source"] == "live" and site.calls == 2
    flats = await _search(city, filters={"property_type": "apartment"})
    assert flats["source"] == "live" and site.calls == 3


async def test_refresh_always_scrapes(site, city):
    await _search(city)
    again = await _search(city, refresh=True)
    assert again["source"] == "live" and site.calls == 2
    zero_window = await _search(city, max_age_days=0)
    assert zero_window["source"] == "live" and site.calls == 3


async def test_an_old_sweep_is_not_fresh(site, city):
    await _search(city)
    later = await _search(city, max_age_days=1e-9)
    assert later["source"] == "live" and site.calls == 2


async def test_a_partial_sweep_answers_only_what_it_can_fill(site, city):
    site.available = 50
    await _search(city, limit=10)            # read 10 of 50: partial
    same = await _search(city, limit=10)
    assert same["source"] == "cache" and site.calls == 1
    bigger = await _search(city, limit=30)   # the store holds 10, not 30
    assert bigger["source"] == "live" and site.calls == 2


async def test_two_users_searching_together_pay_for_one_search(site, city):
    site.delay = 0.3
    a, b = await asyncio.gather(_search(city), _search(city))
    assert site.calls == 1
    assert sorted([a["source"], b["source"]]) == ["cache", "live"]


async def test_two_refreshes_together_still_scrape_once(site, city):
    await _search(city)
    site.delay = 0.3
    a, b = await asyncio.gather(_search(city, refresh=True), _search(city, refresh=True))
    assert site.calls == 2       # the first search, then one refresh for both
    served = sorted([a["source"], b["source"]])
    assert served == ["cache", "live"]
    cached = a if a["source"] == "cache" else b
    assert cached["freshness"]["max_age_days"] is None


async def test_a_department_sweep_answers_a_postcode_search(site, city):
    dept = f"9{uuid.uuid4().int % 6}"              # 90-95: no Corsica, no DOM
    zipcode = f"{dept}{uuid.uuid4().int % 1000:03d}"
    freshness.record_department_sweep(site="fresh", kind="for_sale", department=dept,
                                      announced=1, seen=1, complete=True)
    store.upsert_listings([(
        Listing(site="fresh", id=f"{city}-swept", url="https://fresh.test/ad/s", title="Maison",
                price=Money(amount=150_000.0),
                location=Location(city=city, zipcode=zipcode)),
        {"kind": "for_sale", "property_type": "house"},
    )])
    out = await _search(city, filters={"zipcode": zipcode})
    assert site.calls == 0
    assert out["source"] == "cache" and out["freshness"]["swept_by"] == "indexer"
    assert [l["id"] for l in out["listings"]] == [f"{city}-swept"]


async def test_a_failed_search_is_not_recorded_as_coverage(site, city):
    async def broken(*a, **k):
        site.calls += 1
        return SearchResult(site="fresh", query={}, total=None, listings=[])

    site.search = broken
    out = await _search(city)
    assert out["source"] == "live" and site.calls == 1
    req = freshness.request_of("fresh", None, SearchFilters(
        kind="for_sale", property_type="house", city=city), 1, 20)
    assert freshness.covering_sweeps(req, 0) == []


async def test_a_search_without_kind_or_place_is_never_served_from_the_cache(site):
    from arpent.server import search

    a = await search(site="fresh", query="maison", limit=3)
    assert a["source"] == "live"
    assert freshness.request_of("fresh", "maison", SearchFilters(), 1, 3) is None


async def test_response_cache_without_area_respects_backend_and_refresh(site, city):
    from arpent.server import search

    # No kind: only the exact-response cache can answer.
    params = {"site": "fresh", "query": city, "filters": {"price_min": 0, "rooms_min": 1}}
    first = await search(**params)
    repeat = await search(site="fresh", query=city, filters={"rooms_min": 1, "price_min": 0})
    assert first == repeat and site.calls == 1
    await search(**params, backend="browser")
    await search(**params, refresh=True)
    await search(**params, max_age_days=0)
    assert site.calls == 4


async def test_a_held_lease_is_waited_for_then_ignored(site, city):
    req = freshness.request_of("fresh", None, SearchFilters(kind="for_sale", city=city), 1, 20)
    assert store.lease_acquire(req.lease_key, "someone-else", 60)
    async with freshness.area_lease(req, wait_s=0.05) as held:
        assert held is False
    store.lease_release(req.lease_key, "someone-else")
