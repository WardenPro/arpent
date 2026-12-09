"""Offline tests for POI query building + distance math.

`pois()` runs against a stubbed Overpass so the Overpass QL we emit is
asserted directly — the primary_school preset silently returned zero
results in production because nothing checked the query it built.
"""
from __future__ import annotations

import httpx
import pytest

from mcp_scraper import geo


@pytest.fixture(autouse=True)
def no_throttle(monkeypatch):
    """Skip the 1.5 s/request Overpass courtesy delay in tests."""
    async def _noop(*_a, **_kw):
        return None

    monkeypatch.setattr(geo, "_throttle", _noop)


# Captured once: stubbing twice in one test would otherwise wrap an
# already-stubbed client and pass `transport` twice.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def stub_overpass(monkeypatch, handler) -> None:
    def build(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return _REAL_ASYNC_CLIENT(*a, **kw)

    monkeypatch.setattr(geo.httpx, "AsyncClient", build)


async def build_query(monkeypatch, category: str, radius_m: int = 800) -> str:
    """Return the Overpass QL `pois()` sends for `category`."""
    sent: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        sent["query"] = httpx.QueryParams(request.content.decode())["data"]
        return httpx.Response(200, json={"elements": []})

    stub_overpass(monkeypatch, handler)
    await geo.pois(category, 48.69, 6.18, radius_m)
    return sent["query"]


# ---------- haversine ----------

def test_haversine_zero_distance():
    assert geo.haversine_m(48.69, 6.18, 48.69, 6.18) == pytest.approx(0, abs=1e-6)


def test_haversine_known_distance_nancy_metz():
    # Nancy → Metz is ~48 km as the crow flies.
    d = geo.haversine_m(48.6921, 6.1844, 49.1193, 6.1757)
    assert 47_000 < d < 49_000


def test_haversine_is_symmetric():
    a = geo.haversine_m(48.69, 6.18, 43.30, 5.37)
    b = geo.haversine_m(43.30, 5.37, 48.69, 6.18)
    assert a == pytest.approx(b)


# ---------- preset resolution ----------

def test_primary_school_is_a_multi_filter_preset():
    """The school:FR tag alone matched almost nothing in France."""
    preset = geo.POI_PRESETS["primary_school"]
    assert isinstance(preset, list) and len(preset) == 2


async def test_primary_school_query_matches_by_name_too(monkeypatch):
    q = await build_query(monkeypatch, "primary_school")
    assert '"school:FR"' in q
    assert '"name"~"primaire' in q
    # Both branches must cover node/way/relation, or a school mapped as a
    # building polygon is invisible.
    for el in ("node", "way", "relation"):
        assert q.count(f"{el}[") == 2


async def test_primary_school_name_match_is_case_insensitive(monkeypatch):
    # OSM names read "École primaire ..."; the filter must not be case-anchored.
    q = await build_query(monkeypatch, "primary_school")
    assert ",i]" in q


async def test_single_filter_preset_emits_three_statements(monkeypatch):
    q = await build_query(monkeypatch, "supermarket")
    assert q.count('["shop"="supermarket"]') == 3


async def test_raw_key_value_category_is_accepted(monkeypatch):
    q = await build_query(monkeypatch, "amenity=cinema")
    assert '["amenity"="cinema"]' in q


async def test_raw_bracket_filter_is_passed_through(monkeypatch):
    q = await build_query(monkeypatch, '["shop"="bakery"]')
    assert '["shop"="bakery"]' in q


async def test_unknown_category_raises_with_the_known_list():
    with pytest.raises(ValueError) as exc:
        await geo.pois("boulangerie", 48.0, 6.0, 500)
    assert "primary_school" in str(exc.value)


async def test_radius_and_coords_land_in_the_query(monkeypatch):
    q = await build_query(monkeypatch, "pharmacy", radius_m=1234)
    assert "(around:1234,48.69,6.18)" in q


async def test_every_preset_builds_a_valid_query(monkeypatch):
    """Guards against a preset added as a bare string typo."""
    for name in geo.POI_PRESETS:
        q = await build_query(monkeypatch, name)
        assert q.startswith("[out:json]") and q.endswith(";")
        assert "node[" in q


# ---------- result shaping ----------

async def test_pois_sorts_by_distance_and_reads_way_centers(monkeypatch):
    elements = [
        {"type": "node", "lat": 48.70, "lon": 6.19, "tags": {"name": "far"}},
        {"type": "way", "center": {"lat": 48.6901, "lon": 6.1801},
         "tags": {"name": "near"}},
        {"type": "relation", "tags": {"name": "no coords"}},  # must be dropped
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": elements})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois("school", 48.69, 6.18, 5000)
    assert [p.name for p in out] == ["near", "far"]
    assert out[0].distance_m < out[1].distance_m


async def test_pois_truncates_to_limit(monkeypatch):
    elements = [
        {"type": "node", "lat": 48.69 + i / 1000, "lon": 6.18, "tags": {"name": str(i)}}
        for i in range(10)
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": elements})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois("school", 48.69, 6.18, 5000, limit=3)
    assert [p.name for p in out] == ["0", "1", "2"]


async def test_pois_falls_through_to_the_next_mirror(monkeypatch):
    """overpass-api.de answers 504 under load; the tool must not die."""
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(504, text="gateway timeout")
        return httpx.Response(200, json={"elements": []})

    stub_overpass(monkeypatch, handler)
    assert await geo.pois("school", 48.69, 6.18, 500) == []
    assert len(seen) == 2
    assert seen[0] != seen[1]


async def test_pois_raises_when_every_mirror_fails(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(504, text="gateway timeout")

    stub_overpass(monkeypatch, handler)
    with pytest.raises(RuntimeError, match="all Overpass mirrors failed"):
        await geo.pois("school", 48.69, 6.18, 500)
