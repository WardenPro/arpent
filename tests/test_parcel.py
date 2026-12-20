"""Offline tests for the parcel and zoning client.

API Carto is never called: `httpx.MockTransport` answers each endpoint, the same
way `tests/test_geo.py` stubs Overpass. What is asserted is the request (the
point's order, the endpoint, the INSEE hand-off) and how the answer is read.
"""
from __future__ import annotations

import json

import httpx
import pytest

from arpent import parcel

# Captured once: stubbing twice in one test would wrap an already-stubbed client.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def stub_apicarto(monkeypatch, handler) -> None:
    def build(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return _REAL_ASYNC_CLIENT(*a, **kw)

    monkeypatch.setattr(parcel.httpx, "AsyncClient", build)


def record(seen: list, handler):
    """Keep every request the client sends, for the assertions."""
    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)
    return wrapped


def fc(*features: dict) -> dict:
    """A GeoJSON FeatureCollection, as API Carto returns it."""
    return {"type": "FeatureCollection", "features": list(features)}


def feat(properties: dict) -> dict:
    return {"type": "Feature", "properties": properties, "geometry": None}


def answer_by_endpoint(*, parcels=(), zone=(), secteur=(), municipality=None):
    """A fake API Carto with one canned answer per endpoint, chosen by path."""
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/cadastre/parcelle"):
            body = fc(*parcels)
        elif path.endswith("/gpu/zone-urba"):
            body = fc(*zone)
        elif path.endswith("/gpu/secteur-cc"):
            body = fc(*secteur)
        elif path.endswith("/gpu/municipality"):
            body = fc(feat(municipality)) if municipality is not None else fc()
        else:
            body = fc()
        return httpx.Response(200, json=body)
    return handler


PARCEL_PROPS = {
    "idu": "74119000AB0123", "code_insee": "74119", "nom_com": "Fessy",
    "section": "AB", "numero": "0123", "contenance": 900,
}
PLU_PROPS = {
    "libelle": "1AUh", "libelong": "Zone à urbaniser ouverte", "typezone": "AUc",
    "datappro": "20190512", "destdomi": "habitat",
}


# ---------- the cadastral parcel ----------

async def test_parcel_at_returns_the_normalised_record(monkeypatch):
    stub_apicarto(monkeypatch, answer_by_endpoint(parcels=[feat(PARCEL_PROPS)]))

    out = await parcel.parcel_at(46.31, 6.44)

    assert out == {
        "idu": "74119000AB0123", "code_insee": "74119", "commune": "Fessy",
        "section": "AB", "numero": "0123", "contenance_m2": 900,
    }


async def test_the_point_goes_out_longitude_first(monkeypatch):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, answer_by_endpoint()))

    await parcel.parcel_at(46.31, 6.44)

    [request] = seen
    assert request.url.host == "apicarto.ign.fr"
    assert request.url.path.endswith("/cadastre/parcelle")
    assert json.loads(request.url.params["geom"]) == {
        "type": "Point", "coordinates": [6.44, 46.31],
    }


async def test_no_parcel_under_the_point_is_none(monkeypatch):
    stub_apicarto(monkeypatch, answer_by_endpoint())
    assert await parcel.parcel_at(46.31, 6.44) is None


@pytest.mark.parametrize("raw", [None, 0, ""])
async def test_an_absent_or_zero_area_is_none_never_a_zero_to_divide_by(monkeypatch, raw):
    props = {**PARCEL_PROPS, "contenance": raw}
    stub_apicarto(monkeypatch, answer_by_endpoint(parcels=[feat(props)]))

    assert (await parcel.parcel_at(46.31, 6.44))["contenance_m2"] is None


@pytest.mark.parametrize("lat, lng", [(float("nan"), 6.44), (46.31, 200.0), (91.0, 6.44)])
async def test_an_out_of_range_point_is_refused_before_any_request(monkeypatch, lat, lng):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, answer_by_endpoint()))

    with pytest.raises(ValueError):
        await parcel.parcel_at(lat, lng)
    assert seen == []


# ---------- dates ----------

@pytest.mark.parametrize("raw, iso", [
    ("20190512", "2019-05-12"),
    ("20191340", None),   # month 13: not a date
    ("2019", None),
    (None, None),
])
def test_approval_dates_are_iso_or_none(raw, iso):
    assert parcel._iso_date(raw) == iso


# ---------- zoning ----------

@pytest.mark.parametrize("typezone, expected", [
    ("U", "constructible"),
    ("AUc", "à urbaniser"),
    ("AUs", "à urbaniser"),
    ("A", "non constructible"),
    ("Nh", "non constructible"),
])
async def test_a_plu_zone_is_read_by_its_type(monkeypatch, typezone, expected):
    zone = {**PLU_PROPS, "typezone": typezone}
    stub_apicarto(monkeypatch, answer_by_endpoint(zone=[feat(zone)]))

    out = await parcel.zoning_at(46.31, 6.44)

    assert out["document"] == "PLU"
    assert out["zone_type"] == typezone
    assert out["constructibility"] == expected
    assert out["explanation"]


async def test_a_plu_zone_keeps_its_label_and_approval_date(monkeypatch):
    stub_apicarto(monkeypatch, answer_by_endpoint(zone=[feat(PLU_PROPS)]))

    out = await parcel.zoning_at(46.31, 6.44)

    assert out["zone"] == "1AUh"
    assert out["label_long"] == "Zone à urbaniser ouverte"
    assert out["approved"] == "2019-05-12"


@pytest.mark.parametrize("typesect, expected", [
    ("01", "constructible"),
    ("02", "constructible"),        # reserved for activities
    ("03", "non constructible"),    # live answer: "Secteur non ouvert à la construction"
])
async def test_a_carte_communale_sector_is_read_by_its_type(monkeypatch, typesect, expected):
    sector = {"libelle": "Bourg", "typesect": typesect, "datappro": "20200101"}
    stub_apicarto(monkeypatch, answer_by_endpoint(secteur=[feat(sector)]))

    out = await parcel.zoning_at(46.31, 6.44)

    assert out["document"] == "CC"
    assert out["zone_type"] == typesect
    assert out["constructibility"] == expected


async def test_a_commune_with_no_plan_is_read_as_rnu_when_the_insee_is_known(monkeypatch):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, answer_by_endpoint(municipality={"is_rnu": True})))

    out = await parcel.zoning_at(46.31, 6.44, insee="74119")

    assert out["document"] == "RNU"
    assert out["constructibility"] == "limitée (RNU)"
    [municipality] = [r for r in seen if r.url.path.endswith("/gpu/municipality")]
    assert municipality.url.params["insee"] == "74119"


async def test_nothing_found_is_unknown_never_non_constructible(monkeypatch):
    stub_apicarto(monkeypatch, answer_by_endpoint(municipality={"is_rnu": False}))

    out = await parcel.zoning_at(46.31, 6.44, insee="74119")

    assert out["document"] is None
    assert out["constructibility"] == "inconnue"


async def test_without_an_insee_the_rnu_is_not_assumed_and_not_asked(monkeypatch):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, answer_by_endpoint()))

    out = await parcel.zoning_at(46.31, 6.44)

    assert out["constructibility"] == "inconnue"
    assert "RNU" in out["explanation"]
    assert not any(r.url.path.endswith("/gpu/municipality") for r in seen)


async def test_an_http_error_is_raised_once_the_retries_are_spent(monkeypatch):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, lambda request: httpx.Response(500, text="boom")))

    with pytest.raises(httpx.HTTPStatusError):
        await parcel.zoning_at(46.31, 6.44)
    # Two endpoints, three attempts each (opendata.with_retry).
    assert len(seen) == 6


@pytest.mark.parametrize("both_fail", [True, False])
async def test_land_report_waits_for_both_sources_and_raises_in_order(monkeypatch, both_fail):
    import asyncio

    finished = []

    async def cadastre(lat, lng):
        await asyncio.sleep(0)
        finished.append("cadastre")
        if both_fail:
            raise RuntimeError("cadastre")

    async def zoning(lat, lng):
        finished.append("zoning")
        raise RuntimeError("zoning")

    monkeypatch.setattr(parcel, "parcel_at", cadastre)
    monkeypatch.setattr(parcel, "_zone_layers", zoning)
    with pytest.raises(RuntimeError, match="cadastre" if both_fail else "zoning"):
        await parcel.land_report(46.31, 6.44)
    assert finished == ["zoning", "cadastre"]


# ---------- surface check ----------

@pytest.mark.parametrize("announced, cadastral, verdict", [
    (880, 900, "cohérente"),
    (1000, 900, "cohérente"),
    (700, 900, "annonce plus petite que la parcelle"),
    (150, 900, "annonce plus petite que la parcelle"),
    (1050, 900, "annonce plus grande que la parcelle"),
    (1200, 900, "annonce plus grande que la parcelle"),
])
def test_the_announced_area_is_compared_with_the_cadastral_one(announced, cadastral, verdict):
    assert parcel.surface_check(announced, cadastral)["verdict"] == verdict


def test_the_ratio_is_announced_over_cadastral():
    out = parcel.surface_check(150, 900)
    assert out["ratio"] == 0.167
    assert out["announced_m2"] == 150 and out["cadastral_m2"] == 900


@pytest.mark.parametrize("announced, cadastral", [
    (150, None),
    (150, 0),
    (None, 900),
    (0, 900),
])
def test_a_missing_or_zero_area_is_unknown_without_dividing(announced, cadastral):
    out = parcel.surface_check(announced, cadastral)
    assert out["verdict"] == "inconnue"
    assert out["ratio"] is None
    assert out["explanation"]


# ---------- the report for one point ----------

async def test_the_cadastres_commune_feeds_the_rnu_check_when_none_is_given(monkeypatch):
    seen: list[httpx.Request] = []
    stub_apicarto(monkeypatch, record(seen, answer_by_endpoint(
        parcels=[feat(PARCEL_PROPS)], municipality={"is_rnu": True},
    )))

    report = await parcel.land_report(46.31, 6.44)

    assert report["zoning"]["document"] == "RNU"
    municipality_calls = [r for r in seen if r.url.path.endswith("/gpu/municipality")]
    assert [r.url.params["insee"] for r in municipality_calls] == ["74119"]


async def test_the_surface_is_checked_only_when_one_is_given(monkeypatch):
    stub_apicarto(monkeypatch, answer_by_endpoint(
        parcels=[feat(PARCEL_PROPS)], zone=[feat(PLU_PROPS)],
    ))

    with_surface = await parcel.land_report(46.31, 6.44, surface=150)
    without = await parcel.land_report(46.31, 6.44)

    assert with_surface["surface_check"]["verdict"] == "annonce plus petite que la parcelle"
    assert "surface_check" not in without


# ---------- the MCP tool ----------

async def test_the_parcel_tool_returns_the_report_for_its_point(monkeypatch):
    from arpent import server

    stub_apicarto(monkeypatch, answer_by_endpoint(
        parcels=[feat(PARCEL_PROPS)], zone=[feat(PLU_PROPS)],
    ))

    out = await server.parcel(lat=46.31, lng=6.44, surface=900)

    assert out["parcel"]["idu"] == "74119000AB0123"
    assert out["zoning"]["constructibility"] == "à urbaniser"
    assert out["surface_check"]["verdict"] == "cohérente"


async def test_the_parcel_tool_is_served_with_its_point_warning():
    from arpent import server

    tools = {t.name: t for t in await server.mcp.list_tools()}
    tool = tools["parcel"]

    assert set(tool.inputSchema["properties"]) == {"lat", "lng", "surface"}
    assert tool.inputSchema["required"] == ["lat", "lng"]
    # The description is what routes the model, so the warning has to travel with it.
    assert "exact" in tool.description and "listing" in tool.description


async def test_a_field_under_a_carte_communale_is_not_constructible(monkeypatch):
    """The live answer for a field in the Beauce (Le Gault-Saint-Denis, 28176),
    verbatim: an inverted sector table once read it as constructible."""
    sector = {"gid": 11747, "partition": "DU_28176", "libelle": "ZnC",
              "libelong": "Secteur non ouvert à la construction, sauf exceptions "
                          "prévue par la loi",
              "typesect": "03", "datappro": None, "datvalid": None,
              "idurba": "28176_CC_20080115"}
    stub_apicarto(monkeypatch, answer_by_endpoint(secteur=[feat(sector)]))

    out = await parcel.zoning_at(48.25, 1.5)

    assert out["constructibility"] == "non constructible"
    assert out["label_long"].startswith("Secteur non ouvert")
    assert out["approved"] == "2008-01-15"      # from idurba, datappro is null


async def test_the_approval_date_falls_back_on_the_document_id(monkeypatch):
    """Live PLU answers carry datappro null; idurba ends with the date."""
    zone = {"libelle": "UV", "libelong": "Zone urbaine verte", "typezone": "U",
            "datappro": None, "datvalid": "20260616", "idurba": "75056_PLU_20260616"}
    stub_apicarto(monkeypatch, answer_by_endpoint(zone=[feat(zone)]))

    out = await parcel.zoning_at(48.8584, 2.2945)

    assert out["approved"] == "2026-06-16"
