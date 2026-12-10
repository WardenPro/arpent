"""The isolation and the short memory the map's panels share (tools/map_sources.py)."""
from __future__ import annotations

import asyncio

from arpent.tools import map_sources


async def test_guard_turns_failures_into_messages():
    async def ok():
        return 42

    async def boom():
        raise RuntimeError("secret stack detail")

    async def slow():
        await asyncio.sleep(1)

    assert await map_sources.guard("a", ok()) == ("a", 42, None)
    # The message is generic: an upstream error text never reaches the page.
    assert await map_sources.guard("b", boom()) == ("b", None, "source indisponible")
    assert await map_sources.guard("c", slow(), timeout=0.01) == ("c", None, "délai dépassé")


def test_memo_expires_and_degraded_entries_expire_sooner(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(map_sources.time, "monotonic", lambda: now[0])
    memo = map_sources.Memo(ttl=100, degraded_ttl=10)
    memo.put("good", {"x": 1})
    memo.put("bad", {"x": 2}, degraded=True)
    now[0] += 11
    assert memo.get("good") == {"x": 1} and memo.get("bad") is None
    now[0] += 100
    assert memo.get("good") is None
    assert memo.get("never") is None


def test_memo_evicts_the_entries_closest_to_expiry(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(map_sources.time, "monotonic", lambda: now[0])
    memo = map_sources.Memo(ttl=100, degraded_ttl=1, max_entries=5)
    memo.put("dying", 1, degraded=True)
    for k in range(4):
        memo.put(k, k)
    memo.put("new", 5)
    assert memo.get("dying") is None and memo.get("new") == 5 and memo.get(3) == 3
    memo.clear()
    assert memo.get("new") is None


async def test_get_or_build_builds_once_and_copies():
    memo = map_sources.Memo()
    calls = []

    async def build():
        calls.append(1)
        return {"errors": {}, "v": 1}

    first = await memo.get_or_build("k", build)
    first["v"] = 99  # a caller mutating its answer does not touch the memory
    again = await memo.get_or_build("k", build)
    assert again["v"] == 1 and len(calls) == 1
