"""Offline tests for the two-tier TTL cache (memory + SQLite).

The disk tier exists so a server restart does not re-pay BrightData for a
search it already fetched, so the tests that matter are: a cold cache
served from disk, and a payload that survives the round-trip as a real
model rather than a dict.
"""
from __future__ import annotations

import asyncio
import time
from datetime import date

import pytest

from arpent import store
from arpent.cache import TTLCache
from arpent.schemas import Listing, Location, Money, SearchResult


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Point the store's default DB at a temp file for the whole module."""
    path = tmp_path / "cache.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    store._initialized.discard(str(path))
    return path


def make_result(n: int = 2) -> SearchResult:
    return SearchResult(
        site="leboncoin",
        query={"brand": "peugeot"},
        total=n,
        listings=[
            Listing(
                site="leboncoin",
                id=str(i),
                url=f"https://lbc/{i}",
                title=f"ad {i}",
                price=Money(amount=1000 + i),
                location=Location(city="Nancy", zipcode="54000"),
                attributes={"Kilométrage": "120 000 km"},
            )
            for i in range(n)
        ],
    )


async def test_memory_hit_does_not_call_factory(db):
    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return {"v": 1}

    assert await c.get_or_set("k", factory) == {"v": 1}
    assert await c.get_or_set("k", factory) == {"v": 1}
    assert calls == 1


async def test_disk_survives_a_new_process(db):
    """The whole point: a fresh TTLCache (= restarted server) must not refetch."""
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return {"listings": [1, 2, 3]}

    first = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await first.get_or_set("search:x", factory) == {"listings": [1, 2, 3]}

    restarted = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await restarted.get_or_set("search:x", factory) == {"listings": [1, 2, 3]}
    assert calls == 1, "second process re-paid for a cached payload"


async def test_search_result_round_trips_as_a_model(db):
    """A disk hit must rebuild SearchResult, not hand back a dict —
    every caller does `result.listings`."""
    async def factory():
        return make_result(2)

    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("search:cars", factory)

    async def boom():
        raise AssertionError("should have been served from disk")

    got = await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("search:cars", boom)
    assert isinstance(got, SearchResult)
    assert got.total == 2
    assert [x.id for x in got.listings] == ["0", "1"]
    assert got.listings[0].price.amount == 1000
    assert got.listings[0].attributes["Kilométrage"] == "120 000 km"


async def test_search_cache_writes_json_dates_and_preserves_accents_on_disk(db):
    async def search():
        return SearchResult(site="leboncoin", query={"city": "Épinal", "since": date(2026, 1, 2)})

    key = "search:epinal"
    await TTLCache(disk_ttl_seconds=3600).get_or_set(key, search)
    blob, _ = store.cache_get(key)
    assert "Épinal" in blob
    restored = await TTLCache(disk_ttl_seconds=3600).get_or_set(key, search)
    assert isinstance(restored, SearchResult)
    assert restored.query == {"city": "Épinal", "since": "2026-01-02"}


async def test_listing_round_trips_as_a_model(db):
    async def factory():
        return make_result(1).listings[0]

    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("detail:1", factory)
    got = await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("detail:1", factory)
    assert isinstance(got, Listing)
    assert got.location.city == "Nancy"


async def test_expired_disk_entry_is_a_miss(db):
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return {"v": calls}

    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=-1)  # already expired on write
    assert await c.get_or_set("k", factory) == {"v": 1}
    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory) == {"v": 2}


async def test_cached_none_is_a_hit_not_a_miss(db):
    """`ods_market_stats` legitimately returns None; caching it must stick."""
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return None

    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("ods:metz", factory)
    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("ods:metz", factory) is None
    assert calls == 1


async def test_unserializable_value_stays_memory_only(db):
    """A value the disk cannot hold must not break the call."""
    sentinel = object()

    async def factory():
        return sentinel

    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await c.get_or_set("k", factory) is sentinel   # memory tier works
    assert await c.get_or_set("k", factory) is sentinel
    assert store.cache_get("k") is None                   # nothing persisted


async def test_factory_exception_is_not_cached(db):
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        raise RuntimeError("upstream down")

    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            await c.get_or_set("k", factory)
    assert calls == 2
    assert store.cache_get("k") is None


async def test_single_flight_coalesces_concurrent_callers(db):
    calls = 0

    async def slow():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return {"v": 1}

    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    results = await asyncio.gather(*(c.get_or_set("k", slow) for _ in range(5)))
    assert results == [{"v": 1}] * 5
    assert calls == 1


async def test_cancelling_a_waiter_does_not_cancel_the_shared_fetch(db):
    started, release = asyncio.Event(), asyncio.Event()

    async def slow():
        started.set()
        await release.wait()
        return "done"

    cache = TTLCache(persist=False)
    owner = asyncio.create_task(cache.get_or_set("k", slow))
    await started.wait()
    waiter = asyncio.create_task(cache.get_or_set("k", slow))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    release.set()
    assert await owner == "done"
    assert await cache.get_or_set("k", slow) == "done"


async def test_cancelling_the_owner_wakes_waiters_and_allows_retry(db):
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.Event().wait()

    cache = TTLCache(persist=False)
    owner = asyncio.create_task(cache.get_or_set("k", slow))
    await started.wait()
    waiter = asyncio.create_task(cache.get_or_set("k", slow))
    await asyncio.sleep(0)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(waiter, 1)
    assert await cache.get_or_set("k", lambda: asyncio.sleep(0, result="fresh")) == "fresh"


async def test_memory_copy_never_outlives_the_disk_entry(db):
    """Promoting a disk hit must not extend it past its own expiry."""
    async def factory():
        return {"v": 1}

    await TTLCache(ttl_seconds=60, disk_ttl_seconds=2).get_or_set("k", factory)

    restarted = TTLCache(ttl_seconds=600, disk_ttl_seconds=2)
    await restarted.get_or_set("k", factory)
    expires_at, _ = restarted._data["k"]
    assert expires_at <= time.time() + 2 + 0.5


async def test_persist_false_skips_the_disk(db):
    async def factory():
        return {"v": 1}

    await TTLCache(ttl_seconds=60, persist=False).get_or_set("k", factory)
    assert store.cache_get("k") is None


async def test_corrupt_disk_row_falls_back_to_the_factory(db):
    store.cache_set("k", "{not json", time.time() + 600)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return {"v": 1}

    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory) == {"v": 1}
    assert calls == 1


async def test_unknown_model_tag_falls_back_to_the_factory(db):
    """Schema drift (a model we no longer know) must read as a miss."""
    store.cache_set("k", '{"__model__": "GoneModel", "data": {}}', time.time() + 600)

    async def factory():
        return {"v": "fresh"}

    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory) == {"v": "fresh"}


async def test_eviction_keeps_the_map_bounded(db):
    c = TTLCache(ttl_seconds=60, max_entries=10, persist=False)
    for i in range(30):
        await c.get_or_set(f"k{i}", lambda: asyncio.sleep(0, {"v": 1}))
    assert len(c._data) <= 10


async def test_stats_reports_both_tiers(db):
    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)

    async def factory():
        return {"v": 1}

    await c.get_or_set("k", factory)
    s = c.stats()
    assert s["memory_entries"] == 1
    assert s["disk_persist"] is True
    assert s["disk_ttl_seconds"] == 3600
    assert store.cache_disk_stats()["live_entries"] == 1


def test_purge_expired_only_drops_dead_rows(db):
    store.cache_set("live", '{"__model__": null, "data": 1}', time.time() + 600)
    store.cache_set("dead", '{"__model__": null, "data": 1}', time.time() - 1)
    assert store.cache_purge_expired() == 1
    assert store.cache_get("live") is not None
    assert store.cache_get("dead") is None


def test_cache_set_overwrites_same_key(db):
    store.cache_set("k", '{"__model__": null, "data": 1}', time.time() + 600)
    store.cache_set("k", '{"__model__": null, "data": 2}', time.time() + 600)
    blob, _ = store.cache_get("k")
    assert '"data": 2' in blob
    assert store.cache_disk_stats()["entries"] == 1
