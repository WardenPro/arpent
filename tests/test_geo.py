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


# ====================================================================
# Régression : réponses Overpass et Nominatim enregistrées, zéro réseau.
# ====================================================================

# Une réponse Overpass telle que l'API la renvoie (`out center tags`) : en-tête,
# un nœud, un chemin et une relation avec leur `center`, des tags partiels.
OVERPASS_REPLY = {
    "version": 0.6,
    "generator": "Overpass API 0.7.62.1 084b4234",
    "osm3s": {"timestamp_osm_base": "2026-12-01T10:00:00Z",
              "copyright": "The data included in this document is from www.openstreetmap.org."},
    "elements": [
        {"type": "way", "id": 2, "center": {"lat": 48.6990, "lon": 6.1800},
         "tags": {"amenity": "school", "name": "École élémentaire Jean Jaurès",
                  "school:FR": "élémentaire"}},
        {"type": "node", "id": 1, "lat": 48.6909, "lon": 6.1800,
         "tags": {"amenity": "school", "name": "Groupe scolaire Saint-Pierre"}},
        {"type": "relation", "id": 3, "center": {"lat": 48.7100, "lon": 6.1800},
         "tags": {"amenity": "school"}},
        {"type": "node", "id": 4, "lat": 48.6950, "lon": 6.1800, "tags": None},
        {"type": "way", "id": 5, "tags": {"name": "sans géométrie"}},
    ],
}


def record(seen: list, handler):
    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)
    return wrapped


async def test_a_recorded_overpass_reply_is_read_sorted_and_named(monkeypatch):
    stub_overpass(monkeypatch, lambda r: httpx.Response(200, json=OVERPASS_REPLY))
    out = await geo.pois("primary_school", 48.69, 6.18, 3000)

    assert [p.name for p in out] == [
        "Groupe scolaire Saint-Pierre", None, "École élémentaire Jean Jaurès", None]
    assert [p.lat for p in out] == [48.6909, 48.6950, 48.6990, 48.7100]
    # Une distance réelle : 0,0009° de latitude font ~100 m.
    assert out[0].distance_m == pytest.approx(100, abs=1)
    assert out[2].distance_m == pytest.approx(1001, abs=2)
    assert out[2].tags["school:FR"] == "élémentaire"
    # Des tags `null` deviennent un dict vide, pas une erreur.
    assert out[1].tags == {}
    distances = [p.distance_m for p in out]
    assert distances == sorted(distances)


async def test_the_limit_reaches_overpass_and_trims_the_answer(monkeypatch):
    seen: list[httpx.Request] = []
    stub_overpass(monkeypatch, record(seen, lambda r: httpx.Response(200, json=OVERPASS_REPLY)))
    out = await geo.pois("school", 48.69, 6.18, 3000, limit=2)
    assert len(out) == 2 and out[0].name == "Groupe scolaire Saint-Pierre"
    query = httpx.QueryParams(seen[0].content.decode())["data"]
    assert query.endswith("out center tags 2;")
    assert "[timeout:25]" in query


async def test_the_request_is_a_post_with_a_user_agent(monkeypatch):
    seen: list[httpx.Request] = []
    stub_overpass(monkeypatch, record(seen, lambda r: httpx.Response(200, json={"elements": []})))
    await geo.pois("bakery", 48.69, 6.18, 500)
    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert str(seen[0].url) == geo.OVERPASS_MIRRORS[0]
    assert seen[0].headers["User-Agent"] == geo.DEFAULT_UA


@pytest.mark.parametrize("body", [{}, {"elements": []}])
async def test_an_empty_answer_is_an_empty_list(monkeypatch, body):
    stub_overpass(monkeypatch, lambda r: httpx.Response(200, json=body))
    assert await geo.pois("pharmacy", 48.69, 6.18, 500) == []


# Régression : un 200 qui porte `remark: runtime error` est un échec du miroir.
async def test_a_runtime_error_remark_tries_the_next_mirror(monkeypatch):
    seen: list[httpx.Request] = []
    timed_out = {"remark": "runtime error: Query timed out in \"query\" at line 1 "
                           "after 26 seconds.", "elements": []}

    def handler(request: httpx.Request) -> httpx.Response:
        if len(seen) == 1:
            return httpx.Response(200, json=timed_out)
        return httpx.Response(200, json=OVERPASS_REPLY)

    stub_overpass(monkeypatch, record(seen, handler))
    assert len(await geo.pois("school", 48.69, 6.18, 3000)) == 4


async def test_a_non_json_200_falls_through_to_the_next_mirror(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if len(seen) == 1:
            return httpx.Response(200, text="<html>rate limited</html>")
        return httpx.Response(200, json=OVERPASS_REPLY)

    stub_overpass(monkeypatch, record(seen, handler))
    out = await geo.pois("school", 48.69, 6.18, 3000)
    assert len(seen) == 2 and len(out) == 4


@pytest.mark.parametrize("failure", [
    lambda r: httpx.Response(429, text="Too Many Requests"),
    lambda r: httpx.Response(500, text="boom"),
    lambda r: (_ for _ in ()).throw(httpx.ConnectTimeout("timeout", request=r)),
    lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=r)),
])
async def test_every_kind_of_failure_tries_every_mirror_once(monkeypatch, failure):
    seen: list[httpx.Request] = []
    stub_overpass(monkeypatch, record(seen, failure))
    with pytest.raises(RuntimeError, match=r"all Overpass mirrors failed \(3 tried\)"):
        await geo.pois("school", 48.69, 6.18, 500)
    assert [str(r.url) for r in seen] == geo.OVERPASS_MIRRORS


async def test_the_last_mirror_can_still_answer(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if len(seen) < len(geo.OVERPASS_MIRRORS):
            return httpx.Response(504)
        return httpx.Response(200, json={"elements": [OVERPASS_REPLY["elements"][1]]})

    stub_overpass(monkeypatch, record(seen, handler))
    out = await geo.pois("school", 48.69, 6.18, 500)
    assert [p.name for p in out] == ["Groupe scolaire Saint-Pierre"]
    assert len(seen) == len(geo.OVERPASS_MIRRORS)


async def test_an_unknown_category_sends_nothing(monkeypatch):
    seen: list[httpx.Request] = []
    stub_overpass(monkeypatch, record(seen, lambda r: httpx.Response(200, json={})))
    with pytest.raises(ValueError, match="unknown POI category 'piscine'"):
        await geo.pois("piscine", 48.69, 6.18, 500)
    assert seen == []


async def test_key_value_with_an_equal_sign_in_the_value(monkeypatch):
    q = await build_query(monkeypatch, "name=A=B")
    assert '["name"="A=B"]' in q


def test_every_dossier_poi_kind_is_a_preset():
    from arpent import dossier
    assert set(dossier.POI_KINDS) <= set(geo.POI_PRESETS)


# ---------- Nominatim ----------

NOMINATIM_REPLY = [{
    "place_id": 123, "lat": "48.6937223", "lon": "6.1834097",
    "display_name": "Nancy, Meurthe-et-Moselle, Grand Est, France métropolitaine, France",
    "boundingbox": ["48.6739", "48.7085", "6.1342", "6.2072"],
    "type": "city", "importance": 0.7,
}]


def stub_nominatim(monkeypatch, handler) -> None:
    stub_overpass(monkeypatch, handler)       # même client httpx, même module


async def test_geocode_reads_a_recorded_nominatim_reply(monkeypatch):
    seen: list[httpx.Request] = []
    stub_nominatim(monkeypatch, record(seen, lambda r: httpx.Response(200, json=NOMINATIM_REPLY)))
    point = await geo.geocode("Nancy")
    assert (point.lat, point.lng) == (48.6937223, 6.1834097)
    assert point.bbox == [48.6739, 48.7085, 6.1342, 6.2072]
    assert point.type == "city" and point.display_name.startswith("Nancy")
    assert seen[0].headers["User-Agent"] == geo.DEFAULT_UA
    assert seen[0].headers["Accept-Language"] == "fr"
    params = seen[0].url.params
    assert params["q"] == "Nancy" and params["countrycodes"] == "fr" and params["limit"] == "1"


async def test_geocode_without_a_match_is_none(monkeypatch):
    stub_nominatim(monkeypatch, lambda r: httpx.Response(200, json=[]))
    assert await geo.geocode("Zzzz") is None


@pytest.mark.parametrize("place", ["", "   "])
async def test_geocode_of_nothing_sends_nothing(monkeypatch, place):
    seen: list[httpx.Request] = []
    stub_nominatim(monkeypatch, record(seen, lambda r: httpx.Response(200, json=[])))
    assert await geo.geocode(place) is None
    assert seen == []


@pytest.mark.parametrize("bbox", [None, ["1", "2"], "48,49,6,7"])
async def test_geocode_drops_a_malformed_bounding_box(monkeypatch, bbox):
    reply = [{**NOMINATIM_REPLY[0], "boundingbox": bbox}]
    stub_nominatim(monkeypatch, lambda r: httpx.Response(200, json=reply))
    assert (await geo.geocode("Nancy")).bbox is None


async def test_geocode_raises_on_an_http_error(monkeypatch):
    stub_nominatim(monkeypatch, lambda r: httpx.Response(503, text="down"))
    with pytest.raises(httpx.HTTPStatusError):
        await geo.geocode("Nancy")


@pytest.mark.parametrize("address,city", [
    ({"city": "Nancy", "town": "x", "postcode": "54000", "country_code": "fr"}, "Nancy"),
    ({"town": "Pont-à-Mousson"}, "Pont-à-Mousson"),
    ({"village": "Fessy"}, "Fessy"),
    ({"municipality": "Annecy"}, "Annecy"),
    ({"county": "Haute-Savoie"}, "Haute-Savoie"),
])
async def test_reverse_geocode_falls_back_from_city_to_county(monkeypatch, address, city):
    stub_nominatim(monkeypatch, lambda r: httpx.Response(200, json={"address": address}))
    out = await geo.reverse_geocode(48.69, 6.18)
    assert out["city"] == city
    assert out["postcode"] == address.get("postcode")


async def test_reverse_geocode_asks_for_the_point_at_commune_zoom(monkeypatch):
    seen: list[httpx.Request] = []
    reply = {"address": {"city": "Nancy", "postcode": "54000", "country_code": "fr"}}
    stub_nominatim(monkeypatch, record(seen, lambda r: httpx.Response(200, json=reply)))
    assert await geo.reverse_geocode(48.69, 6.18) == {
        "city": "Nancy", "postcode": "54000", "country": "fr"}
    assert seen[0].headers["User-Agent"] == geo.DEFAULT_UA
    assert seen[0].headers["Accept-Language"] == "fr"
    params = seen[0].url.params
    assert (params["lat"], params["lon"]) == ("48.69", "6.18")
    # Zoom 14 answers with the commune, and only addressdetails carries it.
    assert params["zoom"] == "14" and params["addressdetails"] == "1"
    assert params["format"] == "jsonv2"


@pytest.mark.parametrize("reply", [
    httpx.Response(200, json={"address": {"road": "Rue X"}}),
    httpx.Response(200, json={}),
    httpx.Response(200, json={"error": "Unable to geocode"}),
    httpx.Response(500, text="boom"),
    httpx.Response(200, text="not json"),
])
async def test_reverse_geocode_never_raises(monkeypatch, reply):
    stub_nominatim(monkeypatch, lambda r: reply)
    assert await geo.reverse_geocode(48.69, 6.18) is None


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
    # A box per category, not `around`: see `pois_many`.
    assert "around" not in q
    assert f'nwr["highway"="bus_stop"]{geo._box(48.69, 6.18, 500)};' in q
    assert f'nwr["amenity"="school"]["name"~"lyc[eé]e",i]{geo._box(48.69, 6.18, 3000)};' in q
    # Each category's statement comes before its own marker, after the previous one.
    assert q.index("bus_stop") < q.index('cat="0"') < q.index("lyc") < q.index('cat="1"')
    # A category's filters form one union, one statement per filter.
    box = geo._box(48.69, 6.18, 3000)
    assert (
        f'out;(nwr["amenity"="school"]["school:FR"~"lyc[eé]e",i]{box};'
        f'nwr["amenity"="school"]["name"~"lyc[eé]e",i]{box};);out center tags 200;'
    ) in q


async def test_pois_many_splits_the_answer_at_each_marker(monkeypatch):
    elements = [
        {"type": "node", "lat": 48.693, "lon": 6.18, "tags": {"name": "far stop"}},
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


async def test_pois_many_drops_the_corners_of_the_box(monkeypatch):
    # 48.6945 is 500 m north: on the circle. 48.6946 is ~511 m: in the box only.
    elements = [
        {"type": "node", "lat": 48.6946, "lon": 6.18, "tags": {"name": "corner"}},
        {"type": "node", "lat": 48.69449, "lon": 6.18, "tags": {"name": "edge"}},
        {"type": "arpent_sep", "id": 1, "tags": {"cat": "0"}},
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": elements})

    stub_overpass(monkeypatch, handler)
    out = await geo.pois_many({"bus_stop": 500}, 48.69, 6.18)
    assert [p.name for p in out["bus_stop"]] == ["edge"]


async def test_pois_many_keeps_a_place_right_on_the_circle(monkeypatch):
    elements = [
        {"type": "node", "lat": 48.6945, "lon": 6.18, "tags": {"name": "on the circle"}},
        {"type": "arpent_sep", "id": 1, "tags": {"cat": "0"}},
    ]

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elements": elements})

    stub_overpass(monkeypatch, handler)
    monkeypatch.setattr(geo, "haversine_m", lambda *_: 500.0)
    out = await geo.pois_many({"bus_stop": 500}, 48.69, 6.18)
    assert [p.name for p in out["bus_stop"]] == ["on the circle"]


def test_box_holds_the_circle():
    s, w, n, e = (float(v) for v in geo._box(48.69, 6.18, 1000).strip("()").split(","))
    for lat, lng in ((n, 6.18), (s, 6.18), (48.69, e), (48.69, w)):
        assert 1000 < geo.haversine_m(48.69, 6.18, lat, lng) < 1011
    # At the pole the longitude span is bounded, not infinite.
    assert "inf" not in geo._box(90.0, 0.0, 1000)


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
