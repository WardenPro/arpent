"""Offline tests for the two-tier TTL cache (memory + SQLite).

The disk tier exists so a server restart does not re-pay BrightData for a
search it already fetched, so the tests that matter are: a cold cache
served from disk, and a payload that survives the round-trip as a real
model rather than a dict.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date
from types import SimpleNamespace

import pytest

from arpent import cache as cache_module, store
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


# --- The durable tier in Redis (ARPENT_REDIS_URL) ---------------------------------------------

def _counted(value):
    calls = []

    async def factory():
        calls.append(1)
        return value

    return factory, calls


async def test_with_redis_another_process_does_not_refetch(db, shared_store):
    factory, calls = _counted({"listings": [1, 2, 3]})
    first = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await first.get_or_set("search:metz:vue lac", factory) == {"listings": [1, 2, 3]}

    elsewhere = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await elsewhere.get_or_set("search:metz:vue lac", factory) == {"listings": [1, 2, 3]}
    assert len(calls) == 1
    # Redis is the durable tier then, not SQLite as well.
    assert store.cache_get("search:metz:vue lac") is None
    (name,) = shared_store.direct.scan_iter()
    assert name == cache_module._shared_key("search:metz:vue lac")
    assert name.startswith("arpent:cache:") and len(name) == len("arpent:cache:") + 64
    assert "metz" not in name  # hashed: a key quotes what was searched for
    assert 3_599_000 < shared_store.direct.pttl(name) <= 3_600_000


async def test_a_model_comes_back_from_redis_as_a_model(db, shared_store):
    original = make_result(2)
    factory, calls = _counted(original)
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("s", factory)
    got = await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("s", factory)
    assert len(calls) == 1
    assert isinstance(got, SearchResult) and got == original


async def test_the_memory_copy_never_outlives_the_redis_entry(db, shared_store):
    factory, _ = _counted({"v": 1})
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=2).get_or_set("k", factory)
    restarted = TTLCache(ttl_seconds=600, disk_ttl_seconds=2)
    before = time.time()
    await restarted.get_or_set("k", factory)
    expires_at, _value = restarted._data["k"]
    assert before + 1 < expires_at <= time.time() + 2


async def test_the_memory_copy_lasts_as_long_as_the_redis_entry(db, shared_store):
    """What is left of the entry, to the millisecond Redis says: not less either.
    A long life, so that a slow machine is far from the margin."""
    factory, _ = _counted({"v": 1})
    life = 1_000_000
    before = time.time()
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=life).get_or_set("k", factory)
    restarted = TTLCache(ttl_seconds=2 * life, disk_ttl_seconds=life)
    await restarted.get_or_set("k", factory)
    expires_at, _value = restarted._data["k"]
    assert before + life - 60 < expires_at <= time.time() + life


async def test_a_new_cache_asks_redis_whatever_the_clock_reads(db, shared_store, monkeypatch):
    """No pause is running before a first failure, even where the monotonic
    clock, whose origin is not defined, has barely started."""
    factory, calls = _counted({"v": 1})
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory)
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: 0.0, time=time.time))
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory)
    assert len(calls) == 1


async def test_a_redis_that_refuses_transactions_is_still_read(db, shared_store, refuse_transactions):
    factory, calls = _counted({"v": 1})
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory)
    refuse_transactions()
    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory) == {"v": 1}
    assert len(calls) == 1


async def test_redis_expires_an_entry_by_itself(db, shared_store):
    factory, calls = _counted({"v": 1})
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=0.2).get_or_set("k", factory)
    time.sleep(0.3)
    # Asked by name, which makes Redis expire it now: DBSIZE still counts a dead
    # key until the active cycle happens to sample it.
    assert shared_store.direct.exists(cache_module._shared_key("k")) == 0
    await TTLCache(ttl_seconds=60, disk_ttl_seconds=0.2).get_or_set("k", factory)
    assert len(calls) == 2


async def test_an_entry_that_never_expires_is_not_trusted(db, shared_store):
    """Written by something else than this cache: it would never be refreshed."""
    name = cache_module._shared_key("k")
    shared_store.direct.set(name, '{"__model__": null, "data": "stale"}')
    factory, calls = _counted("fresh")
    assert await TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).get_or_set("k", factory) == "fresh"
    assert len(calls) == 1
    assert shared_store.direct.pttl(name) > 0  # rewritten, with an expiry this time


async def test_what_redis_cannot_hold_stays_in_memory(db, shared_store):
    sentinel = object()
    factory, _ = _counted(sentinel)
    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    assert await c.get_or_set("k", factory) is sentinel
    await TTLCache(ttl_seconds=60, persist=False).get_or_set("other", factory)
    assert shared_store.direct.dbsize() == 0


async def test_redis_down_is_a_cache_without_its_shared_tier_not_a_failure(
        db, shared_store, monkeypatch, caplog):
    shared_store.down()
    monkeypatch.setenv("ARPENT_REDIS_URL", "redis://:s3cret-pass@127.0.0.1:1/0")
    factory, calls = _counted({"v": 1})
    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    with caplog.at_level("WARNING"):
        started = time.monotonic()
        assert await c.get_or_set("a", factory) == {"v": 1}
        assert await c.get_or_set("a", factory) == {"v": 1}  # the memory tier still serves
        assert await c.get_or_set("b", factory) == {"v": 1}
    assert len(calls) == 2
    # One failure, one line: Redis is left alone for a while, the write that
    # follows the failed read and the next key do not try it again.
    assert [r.getMessage() for r in caplog.records] == [
        "cache: Redis read failed (ConnectionError) — memory-only for 30 s"]
    assert "s3cret-pass" not in caplog.text
    assert cache_module.SHARED_RETRY_S == 30
    assert started + 29 < c._shared_down_until <= time.monotonic() + 30
    assert store.cache_get("a") is None  # and SQLite does not take over in silence

    # Redis is back, but not asked before the pause ends…
    shared_store.up()
    await c.get_or_set("c", factory)
    assert shared_store.direct.dbsize() == 0
    # …then it is used again.
    c._shared_down_until = time.monotonic()
    await c.get_or_set("d", factory)
    assert list(shared_store.direct.scan_iter()) == [cache_module._shared_key("d")]


async def test_redis_lost_during_the_fetch_keeps_the_value(db, shared_store, caplog):
    async def factory():
        shared_store.down()
        return {"v": 1}

    c = TTLCache(ttl_seconds=60, disk_ttl_seconds=3600)
    with caplog.at_level("WARNING"):
        assert await c.get_or_set("k", factory) == {"v": 1}
    assert [r.getMessage() for r in caplog.records] == [
        "cache: Redis write failed (ConnectionError) — memory-only for 30 s"]
    assert c._shared_down_until > time.monotonic() + 29
    assert await c.get_or_set("k", factory) == {"v": 1}


async def test_a_full_redis_still_serves_what_it_holds_and_the_rest_stays_in_memory(
        db, shared_store, fill_redis, caplog):
    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        return {"n": calls}

    assert await TTLCache(disk_ttl_seconds=60).get_or_set("held", fetch) == {"n": 1}
    fill_redis()
    other = TTLCache(disk_ttl_seconds=60)  # another process
    with caplog.at_level(logging.WARNING, logger=cache_module.__name__):
        assert await other.get_or_set("held", fetch) == {"n": 1}  # read from Redis, full or not
        assert caplog.records == []
        assert await other.get_or_set("new", fetch) == {"n": 2}  # computed, and not stored there
    assert [r.getMessage() for r in caplog.records] == [
        "cache: Redis write failed (OutOfMemoryError) — memory-only for 30 s"]
    assert await other.get_or_set("new", fetch) == {"n": 2}  # from its memory
    assert shared_store.direct.exists(cache_module._shared_key("new")) == 0


async def test_stats_name_where_the_durable_tier_lives(db, shared_store):
    assert TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).stats()["durable_tier"] == "redis"
    assert TTLCache(ttl_seconds=60, persist=False).stats()["durable_tier"] is None


def test_stats_name_sqlite_without_redis(db):
    assert TTLCache(ttl_seconds=60, disk_ttl_seconds=3600).stats()["durable_tier"] == "sqlite"
    assert TTLCache(ttl_seconds=60, persist=False).stats()["durable_tier"] is None
