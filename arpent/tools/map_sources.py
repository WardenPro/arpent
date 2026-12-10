"""What the map's two panels share: isolated sources and a short memory.

The comparison panel and the building sheet each gather several public
sources (DVF here, ADEME, RNB, BDNB, API Carto, Overpass). One of them down
must cost its own block, never the panel — the rule `dossier._guard` set —
and a click that comes back twice in a minute must not ask every source again.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Optional

log = logging.getLogger(__name__)

TIMEOUT_S = 12.0


async def guard(name: str, aw: Awaitable[Any],
                timeout: float = TIMEOUT_S) -> tuple[str, Any, Optional[str]]:
    """Run one source; a failure or a timeout becomes a message, not an exception."""
    try:
        return name, await asyncio.wait_for(aw, timeout=timeout), None
    except asyncio.TimeoutError:
        return name, None, "délai dépassé"
    except Exception as e:  # noqa: BLE001 — an open-data outage is a normal state
        log.info("map source %s unavailable (%s: %s)", name, type(e).__name__, e)
        return name, None, "source indisponible"


class Memo:
    """A small TTL memory for assembled answers.

    An answer with a failed source is kept only `degraded_ttl` seconds, so a
    passing outage heals on the next click instead of lasting the full TTL.
    """

    def __init__(self, ttl: float = 900.0, degraded_ttl: float = 60.0,
                 max_entries: int = 512) -> None:
        self.ttl = ttl
        self.degraded_ttl = degraded_ttl
        self.max = max_entries
        self._data: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Optional[Any]:
        hit = self._data.get(key)
        if hit is None:
            return None
        if hit[0] <= time.monotonic():
            self._data.pop(key, None)
            return None
        return hit[1]

    def put(self, key: Any, value: Any, *, degraded: bool = False) -> None:
        if len(self._data) >= self.max:
            # Oldest expiry first: the entries closest to dying anyway.
            for k, _ in sorted(self._data.items(), key=lambda kv: kv[1][0])[: self.max // 5 or 1]:
                self._data.pop(k, None)
        ttl = self.degraded_ttl if degraded else self.ttl
        self._data[key] = (time.monotonic() + ttl, value)

    def clear(self) -> None:
        self._data.clear()

    async def get_or_build(self, key: Any, build: Callable[[], Awaitable[dict]]) -> dict:
        found = self.get(key)
        if found is not None:
            return dict(found)
        value = await build()
        self.put(key, value, degraded=bool(value.get("errors")))
        return dict(value)
