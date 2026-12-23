"""« Zones comparables » (tools/map_zones.py) and `GET /api/v1/map/zones/compare`.

DVF and the rentals come from tests/sections_world.py; ADEME and Overpass are
replaced by stubs that record their calls — nothing reaches the network.
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from arpent import duck, geo, living, opendata
from arpent.api import main
from arpent.tools import map_sources, map_zones

from .sections_world import bordeaux, build_db, build_listings, point_duck  # noqa: F401

LIVING = {
    "code_commune": "33063", "population": 267991, "score": 49, "rank": 23, "rank_of": 39,
    "criteria": [], "safety": {"from_year": 2023, "to_year": 2025, "indicators": [], "caveats": []},
    "health": {}, "caveats": [],
}

DPE = {"counts": {"A": 1, "B": 2, "C": 3, "D": 4, "E": 2, "F": 2, "G": 1},
       "total": 15, "passoires_pct": 20.0}


@pytest.fixture
def sources(monkeypatch):
    """ADEME, Overpass and living conditions stubs; `calls` records what each was asked."""
    calls: dict[str, list] = {"dpe": [], "pois": [], "living": []}

    async def dpe_distribution(*, code_insee=None, bbox=None):
        calls["dpe"].append({"code_insee": code_insee, "bbox": bbox})
        return DPE

    async def pois(category, lat, lng, radius_m, limit=200):
        calls["pois"].append((category, round(lat, 3), round(lng, 3), radius_m))
        return [object()] * 7

    monkeypatch.setattr(opendata, "dpe_distribution", dpe_distribution)
    monkeypatch.setattr(geo, "pois", pois)
    monkeypatch.setattr(living, "commune", lambda *a: calls["living"].append(a) or LIVING)
    return calls


# ----------------------------------------------------------- the codes


def test_codes_are_parsed_deduplicated_and_bounded():
    assert map_zones.parse_codes(" 33063000ht,33063,33063 ,, 2A004") == [
        "33063000HT", "33063", "2A004"]
    for bad in ("", ",", "3306", "33063000H", "ABCDE", "33063000HT1", "33063,X"):
        with pytest.raises(ValueError):
            map_zones.parse_codes(bad)
    with pytest.raises(ValueError):
        map_zones.parse_codes("33063,33281,54395,75115,13028")


def test_tabs_only_switch_on_what_a_dataset_backs():
    tabs = map_zones.tabs()
    assert [t["label"] for t in tabs] == [
        "Prix", "Évolution", "Loyers", "Rendement", "Cadre de vie", "Sécurité", "Santé",
        "Négociation", "Tension", "DPE", "Vacance", "Revenus", "Taxe foncière"]
    on = {t["key"] for t in tabs if t["available"]}
    assert on == {"prix", "evolution", "loyers", "rendement", "dpe", "cadre_de_vie", "securite",
                  "sante"}
    for t in tabs:
        assert (t["reason"] is None) == t["available"]
        assert t["reason"] in (None, "donnée non disponible")


# ----------------------------------------------------------- the zones


async def test_a_section_and_a_commune_side_by_side(bordeaux, sources):  # noqa: F811
    out = await map_zones.compare(["33063000HT", "33281"])
    ht, merignac = out["zones"]
    assert out["kind"] == "all" and len(out["tabs"]) == 13

    assert ht["type"] == "section" and ht["found"] and ht["label"] == "Bordeaux · section HT"
    assert ht["bbox"] == [-0.58, 44.83, -0.57, 44.84]
    assert ht["prices"]["n"] == 24
    assert ht["prices"]["p25"] <= ht["prices"]["median"] <= ht["prices"]["p75"]
    evo = ht["evolution"]
    assert [y["year"] for y in evo["years"]] == [2021, 2022, 2023, 2024, 2025]
    # 2025 holds one sale: listed, but the trend runs 2021 → 2024 (4 000 → 4 425).
    assert (evo["from_year"], evo["to_year"]) == (2021, 2024)
    assert evo["change_pct"] == pytest.approx(10.6, abs=0.1)
    assert ht["dpe"] == {"scope": "section_bbox", **DPE}
    assert ht["doctors"]["n"] == 7 and ht["errors"] == {}

    assert merignac["type"] == "commune" and merignac["label"] == "Mérignac"
    assert merignac["prices"] == {"n": 3, "p25": 3000, "median": 3000, "p75": 3000}
    assert merignac["dpe"]["scope"] == "commune"
    assert merignac["evolution"]["change_pct"] is None  # a single year
    assert {"code_insee": "33281", "bbox": None} in sources["dpe"]
    assert {"code_insee": None, "bbox": (-0.58, 44.83, -0.57, 44.84)} in sources["dpe"]


async def test_rents_and_yield_are_the_communes(bordeaux, sources):  # noqa: F811
    ht = await map_zones.zone("33063000HT")
    assert ht["rents"]["scope"] == "commune" and ht["rents"]["n"] == 5
    assert ht["rents"]["median_ppsqm"] == 16.0  # 640 € / 40 m²
    y = ht["yield"]
    assert y["scope"] == "commune" and y["n_rents"] == 5 and y["gross_yield_pct"] > 0
    merignac = await map_zones.zone("33281")
    assert merignac["rents"]["n"] == 0 and merignac["yield"]["gross_yield_pct"] is None


async def test_living_conditions_are_the_communes_from_the_sections_centre(
        bordeaux, sources):  # noqa: F811
    ht = await map_zones.zone("33063000HT")
    assert ht["living"] == LIVING
    await map_zones.zone("33063")
    # The hospitals: from the section itself, or from the middle of the commune.
    (code, lat, lng), commune = sources["living"]
    assert (code, round(lat, 3), round(lng, 3)) == ("33063", 44.835, -0.575)
    assert commune == ("33063",)


async def test_missing_living_tables_cost_only_their_block(bordeaux, monkeypatch, sources):  # noqa: F811
    def missing(*a):
        raise RuntimeError(living.MISSING)

    monkeypatch.setattr(living, "commune", missing)
    z = await map_zones.zone("33063")
    assert z["errors"] == {"living": "source indisponible"} and z["living"] is None
    assert z["prices"]["n"] > 0 and z["doctors"]["n"] == 7


async def test_the_kind_restricts_prices(bordeaux, sources):  # noqa: F811
    flats = await map_zones.zone("33063000HT", "apartment")
    assert flats["prices"]["n"] == 21
    assert flats["evolution"]["change_pct"] == pytest.approx(12.5)
    houses = await map_zones.zone("33063", "house")
    assert houses["prices"] == {"n": 3, "p25": 3500, "median": 3500, "p75": 3500}
    none = await map_zones.zone("33281", "house")
    assert none["found"] and none["prices"] is None and none["evolution"] is None


async def test_unknown_zones_cost_no_request(bordeaux, sources):  # noqa: F811
    out = await map_zones.compare(["99999", "33063000ZZ"])
    assert [z["found"] for z in out["zones"]] == [False, False]
    assert out["zones"][1]["label"] == "33063000ZZ"
    assert sources == {"dpe": [], "pois": [], "living": []}


async def test_a_section_without_an_outline_falls_back_on_the_commune_dpe(
        bordeaux, sources):  # noqa: F811
    duck.query("SELECT 1")  # open the shared connection
    duck.close()
    import duckdb

    con = duckdb.connect(str(bordeaux / "dvf.duckdb"))
    con.execute("DELETE FROM cadastre_sections WHERE code = '33063000HU'")
    con.close()
    hu = await map_zones.zone("33063000HU")
    assert hu["found"] and hu["bbox"] is None and hu["lat"] is None
    assert hu["label"] == "Bordeaux · section HU"
    assert hu["dpe"]["scope"] == "commune" and hu["doctors"] is None


async def test_a_failing_source_costs_only_its_block(bordeaux, monkeypatch, sources):  # noqa: F811
    async def down(**kw):
        raise RuntimeError("ADEME 503")

    async def slow(*a, **kw):
        await asyncio.sleep(1)

    monkeypatch.setattr(opendata, "dpe_distribution", down)
    monkeypatch.setattr(geo, "pois", slow)
    real = map_sources.guard

    def quick(name, aw, timeout=map_sources.TIMEOUT_S):
        return real(name, aw, timeout=0.05 if name == "medecins" else timeout)

    monkeypatch.setattr(map_zones, "guard", quick)
    z = await map_zones.zone("33063")
    assert z["errors"] == {"dpe": "source indisponible", "medecins": "délai dépassé"}
    assert z["dpe"] is None and z["doctors"] is None
    assert z["prices"]["n"] > 0 and z["rents"]["n"] == 5


async def test_missing_listings_cache_empties_rents_only(bordeaux, monkeypatch, sources):  # noqa: F811
    from arpent import yields

    def broken(**kw):
        raise RuntimeError("listings.db missing")

    monkeypatch.setattr(yields, "commune_yield", broken)
    z = await map_zones.zone("33063")
    assert z["errors"] == {"loyers": "source indisponible"}
    assert z["rents"] is None and z["yield"] is None and z["dpe"]


async def test_a_dvf_without_sections(tmp_path, monkeypatch, sources):
    dvf = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    point_duck(monkeypatch, dvf, build_listings(tmp_path / "listings.db"))
    map_zones._memo.clear()
    try:
        section = await map_zones.zone("33063000HT")
        commune = await map_zones.zone("33063")
    finally:
        duck.close()
        map_zones._memo.clear()
    assert not section["found"] and section["errors"] == {"dvf": "source indisponible"}
    assert commune["found"] and commune["prices"]["n"] > 0


async def test_answers_are_remembered(bordeaux, sources):  # noqa: F811
    first = await map_zones.zone("33281")
    again = await map_zones.zone("33281")
    assert first == again
    assert len(sources["dpe"]) == 1 and len(sources["pois"]) == 1


def test_evolution_edge_cases():
    assert map_zones.evolution([]) is None
    thin = map_zones.evolution([{"year": 2023, "n": 2, "median_ppsqm": 3000},
                                {"year": 2024, "n": 9, "median_ppsqm": 3300}])
    assert thin["change_pct"] is None and thin["from_year"] is None
    assert [y["n"] for y in thin["years"]] == [2, 9]


def test_doctor_radius_covers_the_zone_within_bounds():
    assert map_zones.doctor_radius(None, 45.0) == 1000
    tiny = [0.0, 45.0, 0.0001, 45.0001]
    assert map_zones.doctor_radius(tiny, 45.0) == map_zones.DOCTOR_RADIUS_MIN_M
    huge = [0.0, 45.0, 1.0, 46.0]
    assert map_zones.doctor_radius(huge, 45.0) == map_zones.DOCTOR_RADIUS_MAX_M
    section = [-0.58, 44.83, -0.57, 44.84]  # ~790 × 1 110 m
    assert 600 <= map_zones.doctor_radius(section, 44.835) <= 700


# ----------------------------------------------------------- the route


@pytest.fixture
def api(bordeaux, sources):  # noqa: F811
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def test_route(api):
    r = api.get("/api/v1/map/zones/compare", params={"codes": "33063000HT,33281"})
    assert r.status_code == 200
    body = r.json()
    assert [z["code"] for z in body["zones"]] == ["33063000HT", "33281"]
    assert body["zones"][0]["yield"]["scope"] == "commune"
    assert body["zones"][0]["living"]["rank"] == 23
    assert body["tabs"][7] == {"key": "negociation", "label": "Négociation", "available": False,
                               "source": None, "reason": "donnée non disponible"}
    flats = api.get("/api/v1/map/zones/compare", params={"codes": "33063", "kind": "apartment"})
    assert flats.json()["kind"] == "apartment"


@pytest.mark.parametrize("codes", [
    "", "3306", "33063000ht", "33063,,33281", "33063000HT1",
    "33063,33281,54395,75115,13028", "x" * 70,
])
def test_route_refuses_invalid_codes(api, codes):
    assert api.get("/api/v1/map/zones/compare", params={"codes": codes}).status_code == 422


def test_route_refuses_unknown_kind_and_missing_codes(api):
    assert api.get("/api/v1/map/zones/compare").status_code == 422
    assert api.get("/api/v1/map/zones/compare",
                   params={"codes": "33063", "kind": "boat"}).status_code == 422
