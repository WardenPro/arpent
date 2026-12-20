"""Offline tests for the open-data calls behind the map's panels: ADEME's DPE
counts and per-address certificates (opendata.py), the RNB and the BDNB
(buildings.py). `httpx.MockTransport` answers; what is asserted is the request
sent and how the answer is read.
"""
from __future__ import annotations

import httpx
import pytest

from arpent import buildings, opendata

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def stub(monkeypatch, module, handler, seen: list | None = None) -> None:
    def wrapped(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    def build(*a, **kw):
        kw["transport"] = httpx.MockTransport(wrapped)
        return _REAL_ASYNC_CLIENT(*a, **kw)

    monkeypatch.setattr(module.httpx, "AsyncClient", build)


# ----------------------------------------------------------------- DPE


AGGS = {"total": 120, "aggs": [
    {"value": "C", "total": 50}, {"value": "D", "total": 30}, {"value": "F", "total": 12},
    {"value": "G", "total": 8}, {"value": "b", "total": 20}, {"value": "N", "total": 99},
]}


async def test_distribution_of_a_commune(monkeypatch):
    seen: list = []
    stub(monkeypatch, opendata, lambda r: httpx.Response(200, json=AGGS), seen)
    out = await opendata.dpe_distribution(code_insee="33063")
    assert out["counts"] == {"A": 0, "B": 20, "C": 50, "D": 30, "E": 0, "F": 12, "G": 8}
    assert out["total"] == 120 and out["passoires_pct"] == round(100 * 20 / 120, 1)
    url = seen[0].url
    assert url.path.endswith("/values_agg")
    assert url.params["field"] == "etiquette_dpe"
    assert url.params["qs"] == 'code_insee_ban:"33063"'


async def test_distribution_of_a_box_and_of_nothing(monkeypatch):
    seen: list = []
    stub(monkeypatch, opendata, lambda r: httpx.Response(200, json={"aggs": []}), seen)
    out = await opendata.dpe_distribution(bbox=(-0.58, 44.83, -0.57, 44.84))
    assert out == {"counts": dict.fromkeys("ABCDEFG", 0), "total": 0, "passoires_pct": None}
    assert seen[0].url.params["bbox"] == "-0.580000,44.830000,-0.570000,44.840000"
    with pytest.raises(ValueError):
        await opendata.dpe_distribution()


@pytest.mark.parametrize("search_first", [False, True])
async def test_a_moved_dataset_is_found_again(monkeypatch, search_first):
    monkeypatch.setattr(opendata, "_DPE_DATASET", "old-id")
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/old-id/" in path:
            return httpx.Response(404)
        if path.endswith("/datasets"):
            return httpx.Response(200, json={"results": [
                {"id": "new-id", "title": "DPE Logements existants (depuis juillet 2021)"}]})
        if path.endswith("/lines"):
            return httpx.Response(200, json=LINES)
        return httpx.Response(200, json=AGGS)

    stub(monkeypatch, opendata, handler, seen)
    if search_first:
        records = await opendata.dpe_search(commune="Bordeaux", surface_min=25, etiquettes=["d"])
        assert [(r.surface, r.etiquette_dpe) for r in records] == [(25, "D")]
        assert seen[0].url.path.endswith("/old-id/lines")
        assert seen[2].url.path.endswith("/new-id/lines")
    out = await opendata.dpe_distribution(code_insee="33063")
    assert out["total"] == 120 and opendata._DPE_DATASET == "new-id"
    assert seen[0].url.params == seen[2].url.params
    assert seen[-1].url.path.endswith("/new-id/values_agg")
    assert len(seen) == (4 if search_first else 3)
    assert seen[-1].url.params["qs"] == 'code_insee_ban:"33063"'


async def test_a_vanished_dataset_raises(monkeypatch):
    monkeypatch.setattr(opendata, "_DPE_DATASET", "old-id")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/datasets"):
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)

    stub(monkeypatch, opendata, handler)
    with pytest.raises(httpx.HTTPStatusError):
        await opendata.dpe_distribution(code_insee="33063")


LINES = {"results": [
    {"numero_dpe": "1", "etiquette_dpe": "d", "etiquette_ges": "B",
     "surface_habitable_logement": "25", "conso_5_usages_par_m2_ep": 277,
     "type_energie_principale_chauffage": "Électricité", "date_etablissement_dpe": "2025-08-01",
     "numero_etage_appartement": 0, "complement_adresse_logement": " Apt 3 ",
     "adresse_ban": "84 Rue du Loup 33000 Bordeaux", "identifiant_ban": "33063_5705_00084"},
    {"numero_dpe": "2", "etiquette_dpe": "", "numero_etage_appartement": None},
]}


async def test_certificates_of_the_building_addresses(monkeypatch):
    seen: list = []
    stub(monkeypatch, opendata, lambda r: httpx.Response(200, json=LINES), seen)
    out = await opendata.dpe_at_address(ban_ids=["33063_5705_00084", "", "33063_2055_00042"])
    assert out[0] == {
        "numero_dpe": "1", "etiquette_dpe": "D", "etiquette_ges": "B", "surface": 25.0,
        "conso_kwh_m2": 277.0, "energie": "Électricité", "date": "2025-08-01", "etage": 0,
        "complement": "Apt 3", "type_batiment": None,
        "adresse": "84 Rue du Loup 33000 Bordeaux", "identifiant_ban": "33063_5705_00084"}
    assert out[1]["etiquette_dpe"] is None and out[1]["etage"] is None
    params = seen[0].url.params
    assert params["qs"] == 'identifiant_ban:("33063_5705_00084" OR "33063_2055_00042")'
    assert params["sort"] == "-date_etablissement_dpe"


async def test_certificates_around_a_point(monkeypatch):
    seen: list = []
    stub(monkeypatch, opendata, lambda r: httpx.Response(200, json={"results": []}), seen)
    assert await opendata.dpe_at_address(lat=44.8378, lng=-0.5755, radius_m=15) == []
    assert seen[0].url.params["geo_distance"] == "-0.575500,44.837800,15m"
    with pytest.raises(ValueError):
        await opendata.dpe_at_address()


# ----------------------------------------------------------------- RNB


RNB = {"results": [{
    "rnb_id": "HVGQ9N7XQHN5", "distance": 0.86, "status": "constructed",
    "addresses": [
        {"id": "33063_2055_00042", "street_number": "42", "street_rep": None,
         "street": "Rue de Cheverus", "city_name": "Bordeaux", "city_zipcode": "33000",
         "city_insee_code": "33063"},
        {"id": None, "street": None},
    ],
    "ext_ids": [{"id": "bdnb-bc-5AK9-SVJP-S69S", "source": "bdnb"},
                {"id": "BATIMENT0000000248453375", "source": "bdtopo"}],
}]}


async def test_rnb_closest_building(monkeypatch):
    seen: list = []
    stub(monkeypatch, buildings, lambda r: httpx.Response(200, json=RNB), seen)
    out = await buildings.rnb_closest(44.8378, -0.5755)
    assert out == {
        "rnb_id": "HVGQ9N7XQHN5", "status": "constructed", "distance_m": 0.86,
        "addresses": [
            {"ban_id": "33063_2055_00042", "label": "42 Rue de Cheverus, 33000 Bordeaux",
             "insee": "33063"},
            {"ban_id": None, "label": None, "insee": None}],
        "bdnb_ids": ["bdnb-bc-5AK9-SVJP-S69S"]}
    # Latitude first: the RNB's `point` is « lat,lng ».
    assert seen[0].url.params["point"] == "44.837800,-0.575500"


async def test_rnb_nothing_there_and_bad_points(monkeypatch):
    stub(monkeypatch, buildings, lambda r: httpx.Response(200, json={"results": []}))
    assert await buildings.rnb_closest(44.0, -0.5) is None
    with pytest.raises(ValueError):
        await buildings.rnb_closest(95.0, 0.0)


async def test_rnb_errors_are_raised(monkeypatch):
    stub(monkeypatch, buildings, lambda r: httpx.Response(400))
    with pytest.raises(httpx.HTTPStatusError):
        await buildings.rnb_closest(44.0, -0.5)


# ---------------------------------------------------------------- BDNB


def bdnb_handler(groups: list, complet: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/batiment_construction"):
            return httpx.Response(200, json=groups)
        return httpx.Response(200, json=complet)
    return handler


async def test_bdnb_through_the_rnb_bdnb_id(monkeypatch):
    seen: list = []
    complet = [{"batiment_groupe_id": "bdnb-bg-X", "nb_log": 5, "nb_niveau": "4",
                "annee_construction": 1800, "usage_principal_bdnb_open": "Résidentiel collectif",
                "l_parcelle_id": ["33063000KI0255"]}]
    stub(monkeypatch, buildings,
         bdnb_handler([{"batiment_groupe_id": "bdnb-bg-X"}], complet), seen)
    out = await buildings.bdnb_building(rnb_id="R", bdnb_ids=["bdnb-bc-1", "other"])
    assert out == {"batiment_groupe_id": "bdnb-bg-X", "logements": 5, "niveaux": 4,
                   "annee_construction": 1800, "periode": "avant 1948",
                   "usage": "Résidentiel collectif", "parcelles": ["33063000KI0255"]}
    assert seen[0].url.params["batiment_construction_id"] == "in.(bdnb-bc-1)"
    assert seen[1].url.params["batiment_groupe_id"] == "eq.bdnb-bg-X"


async def test_bdnb_falls_back_on_the_rnb_id(monkeypatch):
    seen: list = []
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/batiment_construction"):
            calls["n"] += 1
            body = [] if calls["n"] == 1 else [{"batiment_groupe_id": "bdnb-bg-Y"}]
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=[{"nb_log": None, "nb_niveau": "x",
                                          "annee_construction": None}])

    stub(monkeypatch, buildings, handler, seen)
    out = await buildings.bdnb_building(rnb_id="RNB1", bdnb_ids=["bdnb-bc-2"])
    assert out["logements"] is None and out["niveaux"] is None and out["periode"] is None
    assert seen[1].url.params["rnb_id"] == "eq.RNB1"


async def test_bdnb_unknown_building(monkeypatch):
    stub(monkeypatch, buildings, bdnb_handler([], []))
    assert await buildings.bdnb_building(rnb_id="R") is None
    assert await buildings.bdnb_building() is None
    stub(monkeypatch, buildings, bdnb_handler([{"batiment_groupe_id": "G"}], []))
    assert await buildings.bdnb_building(bdnb_ids=["bdnb-bc-3"]) is None


@pytest.mark.parametrize("year,period", [
    (None, None), (0, None), (1900, "avant 1948"), (1948, "1948-1974"), (1975, "1975-1977"),
    (1980, "1978-1982"), (1985, "1983-1988"), (1999, "1989-2000"), (2003, "2001-2005"),
    (2010, "2006-2012"), (2021, "2013-2021"), (2024, "après 2021"),
])
def test_construction_periods_follow_the_dpe(year, period):
    assert buildings.construction_period(year) == period
