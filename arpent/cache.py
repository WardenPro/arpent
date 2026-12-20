"""Async TTL cache with single-flight (coalesces concurrent identical requests).

Two tiers:

1. **Memory** — `ttl_seconds` (default 600). Fast path, dies with the process.
2. **Disk** — `disk_ttl_seconds` (default 3600), a SQLite table in the same
   file as the listings cache. An MCP server is restarted on every client
   session; without a durable tier each restart re-pays BrightData for
   searches it fetched minutes earlier.

Values must be JSON-encodable, or Pydantic models of a type listed in
`_PERSISTABLE_MODELS` (`SearchResult` / `Listing` — the two expensive
payloads). Anything else stays memory-only: `get_or_set` never fails
because a value could not be persisted.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any, Optional

from pydantic import BaseModel

from . import store
from .schemas import Listing, SearchResult

log = logging.getLogger(__name__)

# Models the disk tier can rebuild. A model outside this map is treated as
# non-persistable rather than silently degraded to a plain dict, which would
# break every caller doing `result.listings`.
_PERSISTABLE_MODELS: dict[str, type[BaseModel]] = {
    "SearchResult": SearchResult,
    "Listing": Listing,
}


def _encode(value: Any) -> Optional[str]:
    """JSON text for the disk tier, or None when the value can't round-trip."""
    payload: dict[str, Any]
    if isinstance(value, BaseModel):
        name = type(value).__name__
        if name not in _PERSISTABLE_MODELS:
            return None
        payload = {"__model__": name, "data": value.model_dump(mode="json")}
    else:
        payload = {"__model__": None, "data": value}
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

    async def _disk_get(self, key: str) -> tuple[bool, Any]:
        if not self.persist:
            return False, None
        try:
            row = await asyncio.to_thread(store.cache_get, key)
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
            await asyncio.to_thread(
                store.cache_set, key, blob, time.time() + self.disk_ttl
            )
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
        }
