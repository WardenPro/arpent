"""The « Environs » of a listing, offline: Géorisques and Overpass are stubbed,
the reference tables are a DuckDB file written here.

The payloads below are real Géorisques answers (La Ciotat, Arles), trimmed:
the summaries must read the fields these endpoints actually return, and say
nothing when a field is missing rather than guess.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
from datetime import date

import duckdb
import pytest

from arpent import dossier, geo
from arpent.cache import TTLCache
from arpent.tools import environs

LAT, LNG = 43.1748, 5.6045

SISMICITE = {"results": 1, "page": 1, "total_pages": 1, "data": [
    {"code_insee": "13028", "libelle_commune": "LA CIOTAT", "code_zone": "2",
     "zone_sismicite": "2 - FAIBLE"}]}
RADON = {"results": 1, "data": [
    {"classe_potentiel": "1", "code_insee": "13028", "libelle_commune": "LA CIOTAT"}]}
RGA = {"codeExposition": "3", "exposition": "Exposition forte"}
AZI_ARLES = {"results": 1, "data": [{
    "code_national_azi": "13DREAL20050005", "libelle_azi": "AZI - PSS du Rhône",
    "liste_libelle_risque": [{"num_risque": "11", "libelle_risque_long": "Inondation"}],
    "code_insee": "13004", "libelle_commune": "ARLES"}]}
EMPTY = {"results": 0, "page": 1, "total_pages": 0, "data": []}
CATNAT = {"results": 13, "data": [
    {"code_national_catnat": "INTE0200119A", "date_debut_evt": "18/10/2001",
     "date_publication_arrete": "12/03/2002",
     "libelle_risque_jo": "Inondations et/ou Coulées de Boue", "code_insee": "13028"},
    {"code_national_catnat": "INTE1900001A", "date_debut_evt": "23/10/2019",
     "libelle_risque_jo": "Inondations et/ou Coulées de Boue", "code_insee": "13028"},
    {"code_national_catnat": "INTE0601033A", "date_debut_evt": "14/09/2006",
     "libelle_risque_jo": "Mouvements de terrain", "code_insee": "13028"},
    {"code_national_catnat": "X", "date_debut_evt": "?", "libelle_risque_jo": None},
]}
ICPE = {"results": 10, "data": [
    {"raisonSociale": "CARREFOUR LA CIOTAT", "latitude": 43.186381, "longitude": 5.600352,
     "statutSeveso": "Non Seveso", "regime": "Autorisation"},
    {"raisonSociale": "SAFE HARBOR FRANCE", "latitude": 43.172394, "longitude": 5.60635,
     "statutSeveso": "Non Seveso", "regime": "Enregistrement"},
    {"raisonSociale": "DEPOT", "latitude": 43.18, "longitude": 5.61,
     "statutSeveso": "Seveso seuil bas", "regime": "Autorisation"},
    {"raisonSociale": None, "statutSeveso": None, "regime": None},
]}
PAYLOADS = {"sismicite": SISMICITE, "radon": RADON, "rga": RGA, "azi": EMPTY,
            "catnat": CATNAT, "icpe": ICPE}


def poi(name, d):
    return geo.POI(name=name, lat=LAT, lng=LNG, distance_m=d)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(environs, "_cache", TTLCache(ttl_seconds=60, persist=False))


@pytest.fixture
def sources(monkeypatch):
    """Géorisques and Overpass answered instantly, with every call recorded,
    and a DVF file without the reference tables: every place comes from
    Overpass."""
    calls: list[tuple] = []

    async def risk_query(kind, insee, lat, lng, radius_m, limit=20):
        calls.append(("risk", kind, insee, lat, lng, radius_m))
        return PAYLOADS[kind]

    async def pois_many(categories, lat, lng, limit=200, timeout_s=45.0):
        calls.append(("pois", tuple(categories), lat, lng, timeout_s))
        found = {cat: [] for cat in categories}
        found["bus_stop"] = [poi("Kennedy", 410.4), poi("Guérin Mairie", 152.0),
                             poi("Guérin Mairie", 160.0), poi(None, 90.0)]
        found["high_school"] = [poi("Lycée Lumière", 1200.0)]
        return found

    monkeypatch.setattr(dossier, "risk_query", risk_query)
    monkeypatch.setattr(geo, "pois_many", pois_many)
    monkeypatch.setattr(environs, "local_places", lambda categories, lat, lng: {})
    return calls


ROW = {"id": "demo000", "lat": LAT, "lng": LNG, "insee_code": "13028", "city": "La Ciotat"}


# ---------------------------------------------------------------- risks

def test_sismicite_reads_the_zone_as_geo_risques_names_it():
    line = environs.summarize_risk("sismicite", SISMICITE)
    assert (line["status"], line["level"], line["scope"]) == ("low", "2 - FAIBLE", "commune")
    strong = {"data": [{"code_zone": "4", "zone_sismicite": "4 - MOYENNE"}]}
    assert environs.summarize_risk("sismicite", strong)["status"] == "high"
    assert environs.summarize_risk("sismicite", {"data": [{"code_zone": "3"}]})["level"] == "Zone 3"
    assert environs.summarize_risk("sismicite", EMPTY)["status"] == "unknown"
    assert environs.summarize_risk("sismicite", {"data": [{"zone_sismicite": "?"}]})["status"] == "unknown"


def test_radon_names_the_irsn_category():
    assert environs.summarize_risk("radon", RADON)["level"].startswith("Catégorie 1")
    assert environs.summarize_risk("radon", RADON)["status"] == "low"
    three = {"data": [{"classe_potentiel": "3"}]}
    assert environs.summarize_risk("radon", three)["status"] == "high"
    assert environs.summarize_risk("radon", EMPTY)["status"] == "unknown"
    assert environs.summarize_risk("radon", {"data": [{"classe_potentiel": "9"}]})["status"] == "unknown"


def test_rga_is_one_object_for_the_point():
    line = environs.summarize_risk("rga", RGA)
    assert (line["status"], line["level"], line["scope"]) == ("high", "Exposition forte", "point")
    assert environs.summarize_risk("rga", {"codeExposition": "1", "exposition": "Exposition faible"})["status"] == "low"
    assert environs.summarize_risk("rga", {"codeExposition": "0"})["status"] == "none"
    assert environs.summarize_risk("rga", {"exposition": "?"}) == environs._item("rga", "unknown", level="?")
    assert environs.summarize_risk("rga", None)["status"] == "unknown"


def test_azi_says_the_commune_is_covered_not_the_flat():
    line = environs.summarize_risk("azi", AZI_ARLES)
    assert line["status"] == "high" and line["count"] == 1
    assert line["details"] == ["AZI - PSS du Rhône"]
    assert "Commune" in line["level"]
    assert environs.summarize_risk("azi", EMPTY) == environs._item("azi", "none", count=0)


def test_catnat_lists_the_most_recent_decrees_first():
    line = environs.summarize_risk("catnat", CATNAT, today=date(2026, 12, 10))
    # The total of every page, not the length of this one.
    assert line["count"] == 13
    assert line["details"][:2] == [
        "Inondations et/ou Coulées de Boue (23/10/2019)",
        "Mouvements de terrain (14/09/2006)",
    ]
    assert line["level"] == "13 arrêtés, le dernier pour un événement de 2019"
    assert line["status"] == "high"
    # Nothing in ten years: still listed, no longer flagged.
    assert environs.summarize_risk("catnat", CATNAT, today=date(2031, 1, 1))["status"] == "low"
    assert environs.summarize_risk("catnat", EMPTY)["status"] == "none"
    undated = {"results": 1, "data": [{"date_debut_evt": None, "libelle_risque_jo": None}]}
    line = environs.summarize_risk("catnat", undated)
    assert line["details"] == ["Événement"] and line["level"] == "1 arrêté"
    assert line["status"] == "low"


def test_icpe_lists_the_nearest_sites_and_counts_seveso():
    line = environs.summarize_risk("icpe", ICPE, lat=LAT, lng=LNG)
    assert line["count"] == 10
    assert line["details"][0] == "SAFE HARBOR FRANCE — Enregistrement, à 310 m"
    assert any("Seveso seuil bas" in d for d in line["details"])
    assert line["level"] == "10 dans un rayon de 1 km, dont 1 Seveso"
    assert line["status"] == "high"
    calm = {"results": 1, "data": [ICPE["data"][0]]}
    assert environs.summarize_risk("icpe", calm, lat=LAT, lng=LNG)["status"] == "low"
    # Without a point the sites are still named, with no distance.
    nameless = environs.summarize_risk("icpe", {"results": 1, "data": [ICPE["data"][3]]})
    assert nameless["details"] == ["Installation sans nom"]
    assert environs.summarize_risk("icpe", EMPTY)["status"] == "none"


def test_an_unlisted_family_is_counted_only():
    assert environs.summarize_risk("sis", {"results": 2, "data": []})["status"] == "high"
    assert environs.summarize_risk("sis", "garbage")["count"] == 0


def test_parse_fr_date():
    assert environs.parse_fr_date("14/09/2006") == date(2006, 9, 14)
    assert environs.parse_fr_date("2006-09-14") is None
    assert environs.parse_fr_date(None) is None


# ---------------------------------------------------------------- places

def test_places_sharing_a_name_count_once_at_the_nearest():
    out = environs.summarize_pois([poi("Kennedy", 410.4), poi("Guérin Mairie", 160.0),
                                   poi("guérin mairie", 152.2), poi(None, 90.0), poi(" ", 95.0)])
    assert out["count"] == 4  # two named stops + two unnamed
    assert out["nearest"] == [{"name": "guérin mairie", "distance_m": 152},
                              {"name": "Kennedy", "distance_m": 410}]


def test_nearest_is_capped():
    out = environs.summarize_pois([poi(str(i), 100.0 * i) for i in range(10)], limit=3)
    assert out["count"] == 10 and [p["name"] for p in out["nearest"]] == ["0", "1", "2"]
    assert environs.summarize_pois([]) == {"count": 0, "nearest": []}


# ---------------------------------------------------------------- assembly

async def test_every_block_is_filled(sources):
    out = await environs.build(ROW)

    assert out["location"] == {"lat": LAT, "lng": LNG, "insee_code": "13028",
                               "city": "La Ciotat", "blurred": True}
    assert [r["kind"] for r in out["risks"]] == list(dossier.RISK_KINDS)
    assert all(s["ok"] for s in out["sources"]) and len(out["sources"]) == 7
    assert [s["name"] for s in out["sources"]] == [*dossier.RISK_KINDS, "places"]
    bus = next(c for c in out["transports"] if c["key"] == "bus_stop")
    assert bus == {"key": "bus_stop", "label": "Arrêt de bus", "radius_m": 500, "count": 3,
                   "nearest": [{"name": "Guérin Mairie", "distance_m": 152},
                               {"name": "Kennedy", "distance_m": 410}]}
    assert [c["key"] for c in out["schools"]] == [
        "nursery_school", "primary_school", "middle_school", "high_school"]
    assert out["schools"][3]["nearest"] == [{"name": "Lycée Lumière", "distance_m": 1200}]
    assert {c["key"] for c in out["health"]} == {"doctor", "pharmacy"}
    assert {c["key"] for c in out["shops"]} == {"supermarket", "bakery"}
    assert any("floutée" in n for n in out["notes"])
    # One Overpass round-trip for every category, each mirror bounded.
    pois_calls = [c for c in sources if c[0] == "pois"]
    assert len(pois_calls) == 1 and pois_calls[0][4] == environs.POI_MIRROR_TIMEOUT_S
    assert len(pois_calls[0][1]) == sum(len(g) for g in environs.POI_GROUPS.values())


async def test_a_failing_source_leaves_the_others_standing(sources, monkeypatch):
    real = dossier.risk_query

    async def flaky(kind, *a, **kw):
        if kind == "radon":
            raise RuntimeError("Géorisques 502")
        return await real(kind, *a, **kw)

    async def overpass_down(*a, **kw):
        raise RuntimeError("all Overpass mirrors failed")

    monkeypatch.setattr(dossier, "risk_query", flaky)
    monkeypatch.setattr(geo, "pois_many", overpass_down)
    out = await environs.build(ROW)

    radon = next(r for r in out["risks"] if r["kind"] == "radon")
    assert radon["status"] == "error" and "Géorisques 502" in radon["error"]
    assert next(r for r in out["risks"] if r["kind"] == "rga")["status"] == "high"
    by_name = {s["name"]: s for s in out["sources"]}
    assert not by_name["radon"]["ok"] and not by_name["places"]["ok"]
    assert "Overpass" in by_name["places"]["error"]
    assert by_name["rga"]["ok"]
    assert out["transports"] == [] and out["schools"] == []


async def test_a_hanging_source_times_out_alone(sources, monkeypatch):
    async def hang(*a, **kw):
        await asyncio.sleep(5)

    monkeypatch.setattr(geo, "pois_many", hang)
    monkeypatch.setattr(environs, "POI_TIMEOUT_S", 0.05)
    out = await environs.build(ROW)

    places = next(s for s in out["sources"] if s["name"] == "places")
    assert places["ok"] is False and places["error"].startswith("timeout")
    assert len(out["risks"]) == len(dossier.RISK_KINDS)


async def test_answers_are_cached_failures_are_not(sources, monkeypatch):
    await environs.build(ROW)
    await environs.build(ROW)
    assert len([c for c in sources if c[0] == "pois"]) == 1
    assert len([c for c in sources if c[0] == "risk"]) == len(dossier.RISK_KINDS)

    # A commune's tables are shared by every ad in it; a point's are not.
    await environs.build({**ROW, "id": "other", "lat": LAT + 0.01})
    risk_kinds = [c[1] for c in sources if c[0] == "risk"][len(dossier.RISK_KINDS):]
    assert sorted(risk_kinds) == sorted(dossier.RISK_BY_POINT)

    failures = 0

    async def down(*a, **kw):
        nonlocal failures
        failures += 1
        raise RuntimeError("down")

    monkeypatch.setattr(geo, "pois_many", down)
    far = {**ROW, "id": "far", "lat": 48.0, "lng": 2.0}
    await environs.build(far)
    await environs.build(far)
    assert failures == 2


async def test_without_coordinates_only_the_commune_tables_are_read(sources):
    out = await environs.build({"id": "x", "lat": None, "lng": None,
                                "insee_code": "13028", "city": "La Ciotat"})

    assert {r["kind"] for r in out["risks"]} == set(dossier.RISK_KINDS) - dossier.RISK_BY_POINT
    assert out["transports"] == out["schools"] == out["health"] == out["shops"] == []
    by_name = {s["name"]: s for s in out["sources"]}
    assert by_name["places"] == {"name": "places", "ok": False,
                                 "error": "annonce sans coordonnées"}
    assert by_name["rga"]["error"] == "annonce sans coordonnées"
    assert not any(c[0] == "pois" for c in sources)


async def test_with_nothing_to_locate_every_block_is_empty(sources):
    out = await environs.build({"id": "x", "lat": 0.0, "lng": 0.0, "insee_code": None})

    assert out["risks"] == [] and out["transports"] == []
    assert out["location"]["lat"] is None
    assert all(not s["ok"] for s in out["sources"])
    assert {s["error"] for s in out["sources"]} == {
        "annonce sans coordonnées", "code INSEE de la commune inconnu"}
    assert sources == []


@pytest.mark.parametrize("lat,lng", [("abc", 5.0), (91.0, 5.0), (43.0, float("nan")), (None, 5.0)])
def test_unusable_coordinates_read_as_none(lat, lng):
    assert environs._coords({"lat": lat, "lng": lng}) == (None, None)
    assert environs._coords({}) == (None, None)


async def test_a_point_family_needs_a_point(sources):
    with pytest.raises(ValueError, match="sans coordonnées"):
        await environs._risk("rga", "13028", None, None)


async def test_the_demo_world_answers_every_block_offline(monkeypatch):
    """The e2e server swaps Géorisques and Overpass for e2e/demo_world: its
    fixed answers must fill every block, through the real summaries."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "demo_world_env", Path(__file__).resolve().parent.parent / "e2e" / "demo_world.py")
    assert spec and spec.loader
    demo_world = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo_world)

    async def no_network(*a, **kw):  # pragma: no cover — reached only on a regression
        raise AssertionError("network")

    monkeypatch.setattr(dossier, "od_georisques", demo_world.georisques)
    monkeypatch.setattr(environs, "local_places", demo_world.local_places)
    monkeypatch.setattr(geo, "pois_many", no_network)
    monkeypatch.setattr(geo, "_overpass", no_network)
    out = await environs.build(ROW)

    assert all(s["ok"] for s in out["sources"])
    assert {r["status"] for r in out["risks"]} >= {"high", "low", "none"}
    for group in ("transports", "schools", "health", "shops"):
        assert any(c["count"] for c in out[group]), group
    assert out["transports"][0]["nearest"] == [{"name": "Gare centrale", "distance_m": 1450}]
    assert await demo_world.georisques("sis") == {"results": 0, "data": []}
    # The Overpass stand-in, for what still calls it, answers the same places.
    assert await demo_world.places({"bakery": 1000}, LAT, LNG) == demo_world.local_places(
        {"bakery": 1000}, LAT, LNG)


# ------------------------------------------------------- reference tables

def _north(metres: float) -> tuple[float, float]:
    return LAT + math.degrees(metres / geo.EARTH_RADIUS_M), LNG


@pytest.fixture
def reference(monkeypatch, tmp_path):
    """A DVF file with the three reference tables around (LAT, LNG), each place
    due north at a known distance; `environs.query` reads it."""
    from .pois_world import _load

    build_pois, build_places = _load("build_pois"), _load("build_places")
    con = duckdb.connect(str(tmp_path / "dvf.duckdb"))
    build_pois.write_stations(con, [("1", "Gare de La Ciotat", "B", "13028", *_north(2900))])
    build_pois.write_schools(con, [
        ("A", "École Jean Jaurès", "maternelle", True, "13028", "La Ciotat", *_north(400)),
        ("A", "École Jean Jaurès", "elementaire", True, "13028", "La Ciotat", *_north(400)),
        ("B", "Lycée Lumière", "lycee", True, "13028", "La Ciotat", *_north(3100)),
    ])
    build_places.write(con, "bpe", [
        ("bpe", "bakery", "Boulangerie du Port", *_north(150)),
        ("bpe", "bakery", "Fournil", *_north(900)),
        ("bpe", "pharmacy", "Pharmacie", *_north(260)),
        ("bpe", "doctor", None, *_north(1200)),           # past the 1 km radius
    ])
    build_places.write(con, "osm", [
        ("osm", "bus_stop", "Mairie", *_north(180)),
        ("osm", "tram_stop", "Tram", *_north(700)),
        ("osm", "bus_stop", "Loin", 44.0, 6.0),
    ])

    monkeypatch.setattr(environs, "query", reference_query(con))
    yield con
    con.close()


def reference_query(con):
    """`duck.query` over this connection."""
    def query(sql, params=()):
        cur = con.execute(sql, list(params))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    return query


def _named(found):
    return {cat: [(p.name, round(p.distance_m)) for p in pois] for cat, pois in found.items()}


def test_local_places_read_each_category_within_its_radius(reference):
    radii = {cat: radius for group in environs.POI_GROUPS.values() for cat, _, radius in group}
    found = environs.local_places(radii, LAT, LNG)
    assert _named(found) == {
        "rail_station": [("Gare de La Ciotat", 2900)],
        "metro_station": [],
        "tram_stop": [("Tram", 700)],
        "bus_stop": [("Mairie", 180)],
        "nursery_school": [("École Jean Jaurès", 400)],
        "primary_school": [("École Jean Jaurès", 400)],
        "middle_school": [],
        "high_school": [],                      # 3.1 km: past the lycée's 3 km
        "doctor": [],
        "pharmacy": [("Pharmacie", 260)],
        "supermarket": [],
        "bakery": [("Boulangerie du Port", 150), ("Fournil", 900)],
    }


def test_local_places_leave_out_what_they_do_not_know(reference):
    found = environs.local_places({"bakery": 100, "cinema": 500}, LAT, LNG)
    assert _named(found) == {"bakery": []}


def test_a_table_the_file_lacks_leaves_its_categories_out(reference):
    reference.execute("DROP TABLE ref_places")
    found = environs.local_places({"bakery": 1000, "rail_station": 3000}, LAT, LNG)
    assert set(found) == {"rail_station"}


def test_a_place_right_on_the_circle_is_kept(reference):
    radius = geo.haversine_m(LAT, LNG, *_north(150))
    found = environs.local_places({"bakery": radius}, LAT, LNG)
    assert _named(found) == {"bakery": [("Boulangerie du Port", 150)]}


def test_a_missing_table_is_logged_with_its_error(reference, caplog):
    reference.execute("DROP TABLE ref_places")
    with caplog.at_level(logging.INFO, logger=environs.log.name):
        environs.local_places({"bakery": 1000}, LAT, LNG)
    [record] = caplog.records
    assert re.fullmatch(r"environs: ref_places unavailable \(.*ref_places.*\), Overpass instead",
                        record.getMessage(), re.S)


def test_no_file_at_all_leaves_every_category_out(monkeypatch):
    def unreadable(sql, params=()):
        raise OSError("no DVF file")

    monkeypatch.setattr(environs, "query", unreadable)
    assert environs.local_places({"bakery": 1000, "rail_station": 3000}, LAT, LNG) == {}


async def test_with_every_table_overpass_is_never_asked(reference, monkeypatch):
    calls: list = []

    async def risk_query(kind, *a, **kw):
        return PAYLOADS[kind]

    async def pois_many(*a, **kw):  # pragma: no cover — reached only on a regression
        calls.append(a)
        raise AssertionError("Overpass")

    monkeypatch.setattr(dossier, "risk_query", risk_query)
    monkeypatch.setattr(geo, "pois_many", pois_many)
    out = await environs.build(ROW)
    assert calls == []
    assert next(s for s in out["sources"] if s["name"] == "places")["ok"] is True
    bakery = next(c for c in out["shops"] if c["key"] == "bakery")
    assert bakery["count"] == 2 and bakery["nearest"][0] == {
        "name": "Boulangerie du Port", "distance_m": 150}


async def test_overpass_is_asked_only_for_what_the_tables_lack(reference, monkeypatch):
    reference.execute("DROP TABLE ref_places")
    asked: list = []

    async def risk_query(kind, *a, **kw):
        return PAYLOADS[kind]

    async def pois_many(categories, lat, lng, limit=200, timeout_s=45.0):
        asked.append((sorted(categories), lat, lng))
        return {cat: [poi("OSM", 50.0)] for cat in categories}

    monkeypatch.setattr(dossier, "risk_query", risk_query)
    monkeypatch.setattr(geo, "pois_many", pois_many)
    out = await environs.build(ROW)
    assert asked == [(sorted(cat for cat, (table, _) in environs.LOCAL_SOURCES.items()
                             if table == "ref_places"), LAT, LNG)]
    by_key = {c["key"]: c for group in ("transports", "schools", "health", "shops")
              for c in out[group]}
    assert by_key["rail_station"]["nearest"] == [{"name": "Gare de La Ciotat", "distance_m": 2900}]
    assert by_key["bakery"]["nearest"] == [{"name": "OSM", "distance_m": 50}]

