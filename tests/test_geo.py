"""Offline tests for POI query building + distance math.

`pois()` runs against a stubbed Overpass so the Overpass QL we emit is
asserted directly — the primary_school preset silently returned zero
results in production because nothing checked the query it built.
"""
from __future__ import annotations

import httpx
import pytest

from arpent import geo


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


# ---------- French school levels and transport presets ----------

@pytest.mark.parametrize("preset,word", [
    ("nursery_school", "maternelle"),
    ("middle_school", "coll[eè]ge"),
    ("high_school", "lyc[eé]e"),
])
async def test_school_levels_match_the_tag_or_the_name(monkeypatch, preset, word):
    """Like primary_school: `school:FR` is set on a minority of French schools."""
    q = await build_query(monkeypatch, preset)
    assert f'["amenity"="school"]["school:FR"~"{word}",i]' in q
    assert f'["amenity"="school"]["name"~"{word}",i]' in q


async def test_rail_station_leaves_the_metro_out(monkeypatch):
    q = await build_query(monkeypatch, "rail_station")
    assert '["railway"="station"]["station"!="subway"]' in q


def test_mirrors_are_full_planet_instances():
    """overpass.osm.ch holds Switzerland only: an empty answer for France."""
    assert not any("osm.ch" in m for m in geo.OVERPASS_MIRRORS)
    assert len(set(geo.OVERPASS_MIRRORS)) == len(geo.OVERPASS_MIRRORS) >= 2


async def test_a_200_with_an_error_remark_falls_through(monkeypatch):
    """A mirror out of time answers 200 with a remark and partial elements."""
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(200, json={
                "elements": [], "remark": "runtime error: Query timed out in \"query\""})
        return httpx.Response(200, json={"elements": [
            {"type": "node", "lat": 48.69, "lon": 6.18, "tags": {"name": "ok"}}]})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois("school", 48.69, 6.18, 500)
    assert [p.name for p in out] == ["ok"] and len(seen) == 2


async def test_a_harmless_remark_is_not_a_failure(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": [], "remark": "note: nothing special"})

    stub_overpass(monkeypatch, handler)
    assert await geo.pois("school", 48.69, 6.18, 500) == []


# ---------- several categories in one round-trip ----------

async def test_pois_many_sends_one_query_with_a_marker_per_category(monkeypatch):
    sent: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(httpx.QueryParams(request.content.decode())["data"])
        return httpx.Response(200, json={"elements": []})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois_many({"bus_stop": 500, "high_school": 3000}, 48.69, 6.18)
    assert out == {"bus_stop": [], "high_school": []}
    assert len(sent) == 1
    q = sent[0]
    assert q.startswith("[out:json]") and q.endswith(";")
    assert '["highway"="bus_stop"](around:500,48.69,6.18)' in q
    assert '["name"~"lyc[eé]e",i](around:3000,48.69,6.18)' in q
    # Each category's statement comes before its own marker, after the previous one.
    assert q.index("bus_stop") < q.index('cat="0"') < q.index("lyc") < q.index('cat="1"')


async def test_pois_many_splits_the_answer_at_each_marker(monkeypatch):
    elements = [
        {"type": "node", "lat": 48.70, "lon": 6.18, "tags": {"name": "far stop"}},
        {"type": "node", "lat": 48.6901, "lon": 6.18, "tags": {"name": "near stop"}},
        {"type": "arpent_sep", "id": 1, "tags": {"cat": "0"}},
        {"type": "way", "center": {"lat": 48.691, "lon": 6.18}, "tags": {"name": "Lycée Poincaré"}},
        {"type": "relation", "tags": {"name": "no coords"}},
        {"type": "arpent_sep", "id": 2, "tags": {"cat": "1"}},
        # A marker naming no asked category is ignored, and so is what precedes it.
        {"type": "node", "lat": 48.69, "lon": 6.18, "tags": {"name": "stray"}},
        {"type": "arpent_sep", "id": 3, "tags": {"cat": "9"}},
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": elements})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois_many({"bus_stop": 500, "high_school": 3000}, 48.69, 6.18, limit=5)
    assert [p.name for p in out["bus_stop"]] == ["near stop", "far stop"]
    assert [p.name for p in out["high_school"]] == ["Lycée Poincaré"]
    assert out["high_school"][0].distance_m == pytest.approx(111, abs=2)


async def test_pois_many_refuses_an_unknown_category_before_any_request(monkeypatch):
    async def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    stub_overpass(monkeypatch, handler)
    with pytest.raises(ValueError, match="unknown POI category"):
        await geo.pois_many({"boulangerie": 500}, 48.69, 6.18)


async def test_pois_many_passes_its_timeout_to_each_mirror(monkeypatch):
    seen: list[float] = []

    def build(*a, **kw):
        seen.append(kw["timeout"])
        kw["transport"] = httpx.MockTransport(lambda r: httpx.Response(200, json={"elements": []}))
        return _REAL_ASYNC_CLIENT(*a, **kw)

    monkeypatch.setattr(geo.httpx, "AsyncClient", build)
    await geo.pois_many({"pharmacy": 800}, 48.69, 6.18, timeout_s=7.0)
    assert seen == [7.0]
