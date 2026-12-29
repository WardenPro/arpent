"""Async TTL cache with single-flight (coalesces concurrent identical requests).

Two tiers:

1. **Memory** — `ttl_seconds` (default 600). Fast path, dies with the process.
2. **Durable** — `disk_ttl_seconds` (default 3600). An MCP server is restarted
   on every client session; without a durable tier each restart re-pays
   BrightData for searches it fetched minutes earlier. Where it lives:

   - a SQLite table in the same file as the listings cache (the default):
     shared by the processes of one machine;
   - Redis, once `ARPENT_REDIS_URL` is set (`redis_store.py`): shared by every
     process on every machine, and expired by Redis itself. A Redis that does
     not answer is a cache without its durable tier, never a failed tool: the
     value is fetched and kept in memory, and Redis is left alone for
     `SHARED_RETRY_S` so an outage costs one timeout, not one per call.

Values must be JSON-encodable, or Pydantic models of a type listed in
`_PERSISTABLE_MODELS` (`SearchResult` / `Listing` — the two expensive
payloads). Anything else stays memory-only: `get_or_set` never fails
because a value could not be persisted.

Single-flight is per process: two processes asked the same thing at the same
instant both fetch it. The fetches that cost money do not rely on it: a live
search holds a lease on its area across processes (`freshness.area_lease`).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any, Optional

from pydantic import BaseModel

from . import redis_store, store
from .schemas import Listing, SearchResult

log = logging.getLogger(__name__)

# After a failure, how long the cache does without Redis before trying it again.
SHARED_RETRY_S = 30.0

# Models the disk tier can rebuild. A model outside this map is treated as
# non-persistable rather than silently degraded to a plain dict, which would
# break every caller doing `result.listings`.
_PERSISTABLE_MODELS: dict[str, type[BaseModel]] = {
    "SearchResult": SearchResult,
    "Listing": Listing,
}


def _encode(value: Any) -> Optional[str]:
    """JSON text for the disk tier, or None when the value can't round-trip."""
    name: Optional[str] = None
    if isinstance(value, BaseModel):
        name = type(value).__name__
        if name not in _PERSISTABLE_MODELS:
            return None
        value = value.model_dump(mode="json")
    payload = {"__model__": name, "data": value}
    try:
        return json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError):
        return None


def _decode(blob: str) -> tuple[bool, Any]:
    """(ok, value). ok=False when the row is unusable — caller re-fetches."""
    try:
        payload = json.loads(blob)
        name = payload.get("__model__")
        if name is None:
            return True, payload["data"]
        model = _PERSISTABLE_MODELS.get(name)
        if model is None:
            return False, None
        return True, model.model_validate(payload["data"])
    except Exception as e:  # corrupt row / schema drift → treat as a miss
        log.debug("cache: dropping undecodable disk entry (%s)", e)
        return False, None


def _shared_key(key: str) -> str:
    """The Redis name of a cache key: hashed, a key quotes what was searched
    for and has no bound on its length."""
    return f"{redis_store.PREFIX}cache:{hashlib.sha256(key.encode()).hexdigest()}"


class TTLCache:
    def __init__(
        self,
        ttl_seconds: int = 600,
        max_entries: int = 2048,
        disk_ttl_seconds: Optional[int] = None,
        persist: bool = True,
    ):
        self.ttl = ttl_seconds
        self.max = max_entries
        # Disk keeps entries longer than memory on purpose: it exists to
        # survive restarts, and a listing's price rarely moves within an hour.
        if disk_ttl_seconds is None:
            disk_ttl_seconds = int(os.getenv("CACHE_DISK_TTL_SECONDS", "3600"))
        self.disk_ttl = disk_ttl_seconds
        self.persist = persist and disk_ttl_seconds > 0
        self._shared_down_until = 0.0  # time.monotonic()
        self._data: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, asyncio.Future] = {}
        self._lock = asyncio.Lock()

    def _evict(self) -> None:
        if len(self._data) <= self.max:
            return
        # Drop oldest 20%
        items = sorted(self._data.items(), key=lambda kv: kv[1][0])
        for k, _ in items[: max(1, self.max // 5)]:
            self._data.pop(k, None)

    def _shared_failed(self, what: str, e: redis_store.Unavailable) -> None:
        self._shared_down_until = time.monotonic() + SHARED_RETRY_S
        log.warning("cache: Redis %s failed (%s) — memory-only for %.0f s",
                    what, e, SHARED_RETRY_S)

    def _shared_up(self) -> bool:
        # equivalent mutant: `>`, two readings of the clock are never exactly SHARED_RETRY_S apart
        return time.monotonic() >= self._shared_down_until

    async def _read(self, key: str) -> Optional[tuple[str, float]]:
        """(blob, expires_at) from the durable tier, or None."""
        if not redis_store.enabled():
            return await asyncio.to_thread(store.cache_get, key)
        if not self._shared_up():
            return None
        name = _shared_key(key)

        def get(r: Any) -> tuple[Optional[str], int]:
            # One round trip, not one transaction: a Redis at its memory ceiling
            # refuses whatever is queued in a MULTI, reads included.
            # equivalent mutant: None is as falsy as False
            blob, ttl_ms = r.pipeline(transaction=False).get(name).pttl(name).execute()
            return blob, ttl_ms

        try:
            blob, ttl_ms = await asyncio.to_thread(redis_store.run, get)
        except redis_store.Unavailable as e:
            self._shared_failed("read", e)
            return None
        # PTTL is negative for a key that is gone, or was written without an expiry.
        # equivalent mutant: an entry in its last millisecond, read or fetched again, is the same answer
        if blob is None or ttl_ms <= 0:
            return None
        return blob, time.time() + ttl_ms / 1000

    async def _write(self, key: str, blob: str) -> None:
        if not redis_store.enabled():
            await asyncio.to_thread(store.cache_set, key, blob, time.time() + self.disk_ttl)
            return
        if not self._shared_up():
            return
        name, ttl_ms = _shared_key(key), int(self.disk_ttl * 1000)
        try:
            await asyncio.to_thread(redis_store.run, lambda r: r.set(name, blob, px=ttl_ms))
        except redis_store.Unavailable as e:
            self._shared_failed("write", e)

    async def _disk_get(self, key: str) -> tuple[bool, Any]:
        if not self.persist:
            return False, None
        try:
            row = await self._read(key)
        except Exception as e:  # a broken cache file must never break a tool
            log.warning("cache: disk read failed (%s) — falling through", e)
            return False, None
        if row is None:
            return False, None
        blob, expires_at = row
        ok, value = _decode(blob)
        if not ok:
            return False, None
        # Never let the memory copy outlive the disk entry it came from.
        self._data[key] = (min(time.time() + self.ttl, expires_at), value)
        self._evict()
        return True, value

    async def _disk_set(self, key: str, value: Any) -> None:
        if not self.persist:
            return
        blob = _encode(value)
        if blob is None:
            return
        try:
            await self._write(key, blob)
        except Exception as e:
            log.warning("cache: disk write failed (%s) — memory-only", e)

    async def get_or_set(self, key: str, factory: Callable[[], Awaitable[Any]]) -> Any:
        now = time.time()
        hit = self._data.get(key)
        if hit and hit[0] > now:
            return hit[1]

        async with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] > now:
                return hit[1]
            fut = self._inflight.get(key)
            if fut is None:
                fut = asyncio.get_running_loop().create_future()
                # The owner may fail with no other waiter. Consume that future's
                # exception so asyncio does not report a false unhandled error.
                fut.add_done_callback(
                    lambda done: done.exception() if not done.cancelled() else None
                )
                self._inflight[key] = fut
                owner = True
            else:
                owner = False

        if not owner:
            # Cancelling one waiter must not cancel the shared operation.
            return await asyncio.shield(fut)

        try:
            # Only the single-flight owner touches the disk, so concurrent
            # callers for the same key share one lookup and one fetch.
            found, value = await self._disk_get(key)
            if not found:
                value = await factory()
                self._data[key] = (time.time() + self.ttl, value)
                self._evict()
                await self._disk_set(key, value)
            fut.set_result(value)
            return value
        except BaseException as exc:
            # CancelledError is a BaseException. Wake every waiter when the
            # owner is cancelled, then allow a later call to start fresh.
            fut.set_exception(exc)
            raise
        finally:
            self._inflight.pop(key, None)

    def stats(self) -> dict:
        """Counters for the `cache_stats` MCP tool."""
        now = time.time()
        return {
            "memory_entries": len(self._data),
            "memory_live_entries": sum(1 for exp, _ in self._data.values() if exp > now),
            "memory_ttl_seconds": self.ttl,
            "disk_ttl_seconds": self.disk_ttl if self.persist else 0,
            "disk_persist": self.persist,
            # Where the durable tier lives, for whoever reads `cache_stats`.
            "durable_tier": ("redis" if redis_store.enabled() else "sqlite") if self.persist else None,
        }
