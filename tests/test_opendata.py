"""Offline tests for the OpenDataSoft DVF query builder — no network.

The three regressions these lock down were all silent: `ods_market_stats`
returned None and the caller could not tell "no data" from "malformed
query". Verified against the live endpoint when written.
"""
from __future__ import annotations

import httpx
import pytest
import tenacity

from arpent import opendata
from arpent.opendata import _ods_commune_where

# Captured once: stubbing twice in one test would wrap an already-stubbed client.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def test_matching_is_case_insensitive_and_keeps_compound_names():
    # `.title()` used to turn this into "Aix-En-Provence", which matches
    # zero rows because com_name comparison is case-sensitive.
    where = _ods_commune_where("Aix-en-Provence", None)
    assert 'lower(com_name)="aix-en-provence"' in where
    assert "Aix-En-Provence" not in where


def test_uppercase_input_normalizes_to_the_same_clause():
    assert _ods_commune_where("NANCY", None) == _ods_commune_where("nancy", None)


def test_apostrophe_uses_double_quoted_literal():
    # ODSQL has no escape for a quote inside a literal, so a single-quoted
    # form 400s on this commune and the error was swallowed as "no data".
    where = _ods_commune_where("L'Haÿ-les-Roses", None)
    assert '"l\'haÿ-les-roses"' in where
    assert "'l'haÿ-les-roses'" not in where


def test_arrondissement_cities_match_their_prefix():
    # Paris/Lyon/Marseille are stored per arrondissement, so an exact
    # match alone returns nothing for the three largest French cities.
    for city in ("Lyon", "Paris", "Marseille"):
        where = _ods_commune_where(city, None)
        assert f'startswith(com_name,"{city} ")' in where


def test_quote_in_commune_cannot_escape_the_clause():
    where = _ods_commune_where('evil" OR 1=1 OR "x', None)
    # The injected quotes are stripped, so no stray `"` splits the literal.
    assert 'lower(com_name)="evil or 1=1 or x"' in where


def test_property_type_adds_a_type_local_filter():
    assert "type_local='Appartement'" in _ods_commune_where("Nancy", "apartment")
    assert "type_local" not in _ods_commune_where("Nancy", None)
    # Unknown type is ignored rather than producing an impossible filter.
    assert "type_local" not in _ods_commune_where("Nancy", "spaceship")


def test_baseline_quality_filters_always_present():
    where = _ods_commune_where("Nancy", None)
    for clause in ("surface_reelle_bati>9", "valeur_fonciere>5000",
                   "nature_mutation='Vente'"):
        assert clause in where


async def test_tariff_filters_power_and_year_and_reads_french_decimals(monkeypatch):
    csv = """Date_debut;P_souscrite;Part_fixe_ttc;Part_variable_ht
31/12/2023;6;100;0,10
31/12/2024;6;105,50;0,12
01/01/2025;6;110;
01/02/2025;9;150;0,14
inconnue;6;110;0,12
01/03/2025;6;120"""
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text=csv))
    monkeypatch.setattr(opendata.httpx, "AsyncClient",
                        lambda **kw: _REAL_ASYNC_CLIENT(transport=transport, **kw))
    rows = await opendata.electricity_tariff("BASE", puissance_kva=6, year_min=2024)
    assert rows == [
        {"date_debut": "01/01/2025", "p_souscrite": 6, "part_fixe_ttc": 110,
         "part_variable_ht": None, "option": "base"},
        {"date_debut": "31/12/2024", "p_souscrite": 6, "part_fixe_ttc": 105.5,
         "part_variable_ht": 0.12, "option": "base"},
    ]


# ====================================================================
# Régression : Géorisques sur réponses enregistrées, zéro réseau.
# ====================================================================

# Captures abrégées de l'API v1 (forme réelle : pagination + `data`).
GASPAR_REPLY = {
    "results": 2, "page": 1, "total_pages": 1, "response_code": 200,
    "message": "OK", "next": None, "previous": None,
    "data": [
        {"code_insee": "54395", "libelle_commune": "Nancy",
         "risques_detail": [{"num_risque": "11", "libelle_risque_long": "Inondation"}]},
        {"code_insee": "54395", "libelle_commune": "Nancy",
         "risques_detail": [{"num_risque": "13", "libelle_risque_long": "Mouvement de terrain"}]},
    ],
}
RGA_REPLY = {"codeExposition": "2", "exposition": "Exposition moyenne"}


def stub_georisques(monkeypatch, handler) -> list[httpx.Request]:
    """Every request the client sends, answered by `handler`; no backoff wait."""
    seen: list[httpx.Request] = []

    def build(*a, **kw):
        def wrapped(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)
        kw["transport"] = httpx.MockTransport(wrapped)
        return _REAL_ASYNC_CLIENT(*a, **kw)

    monkeypatch.setattr(opendata.httpx, "AsyncClient", build)
    monkeypatch.setattr(opendata.georisques.retry, "wait", tenacity.wait_none())
    return seen


async def test_a_recorded_reply_is_returned_verbatim(monkeypatch):
    stub_georisques(monkeypatch, lambda r: httpx.Response(200, json=GASPAR_REPLY))
    assert await opendata.georisques("gaspar", code_insee="54395") == GASPAR_REPLY


async def test_an_insee_query_sends_the_code_and_a_first_page(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json=GASPAR_REPLY))
    await opendata.georisques("gaspar", code_insee="54395", limit=20)
    url = seen[0].url
    assert str(url).startswith("https://www.georisques.gouv.fr/api/v1/gaspar/risques?")
    assert dict(url.params) == {"page": "1", "page_size": "20", "code_insee": "54395"}
    assert seen[0].headers["User-Agent"].startswith("arpent/")


async def test_a_point_query_sends_longitude_first(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json=RGA_REPLY))
    out = await opendata.georisques("rga", lat=48.69, lng=6.18, rayon_m=500)
    assert out == RGA_REPLY
    params = seen[0].url.params
    assert params["latlon"] == "6.18,48.69"          # lon,lat : l'ordre de l'API
    assert params["rayon"] == "500"
    assert "code_insee" not in params


async def test_a_latitude_alone_is_not_a_point(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json={}))
    await opendata.georisques("rga", code_insee="54395", lat=48.69)
    assert "latlon" not in seen[0].url.params and "rayon" not in seen[0].url.params


@pytest.mark.parametrize("limit,page_size", [(1, "1"), (50, "50"), (100, "100"), (500, "100")])
async def test_page_size_is_capped_at_100(monkeypatch, limit, page_size):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json={}))
    await opendata.georisques("catnat", code_insee="54395", limit=limit)
    assert seen[0].url.params["page_size"] == page_size


@pytest.mark.parametrize("kind,path", [
    ("gaspar", "/gaspar/risques"), ("ppr", "/gaspar/ppr"), ("catnat", "/gaspar/catnat"),
    ("tri", "/gaspar/tri"), ("azi", "/gaspar/azi"), ("sismicite", "/zonage_sismique"),
    ("rga", "/rga"), ("icpe", "/installations_classees"), ("sis", "/sis"),
    ("radon", "/radon"), ("mvt", "/mvt"), ("cavites", "/cavites"),
])
async def test_each_kind_reaches_its_endpoint(monkeypatch, kind, path):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json={}))
    await opendata.georisques(kind, code_insee="54395")
    assert seen[0].url.path == "/api/v1" + path


def test_the_kinds_list_is_sorted_and_covers_the_dossier():
    from arpent import dossier
    kinds = opendata.georisques_kinds()
    assert kinds == sorted(kinds) and len(kinds) == 12
    assert set(dossier.RISK_KINDS) <= set(kinds)


async def test_an_unknown_kind_sends_nothing(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, json={}))
    with pytest.raises(ValueError, match="unknown georisques kind: inondation"):
        await opendata.georisques("inondation", code_insee="54395")
    assert seen == []


@pytest.mark.parametrize("status", [400, 404, 422])
async def test_a_client_error_is_an_answer_not_retried(monkeypatch, status):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(status, json={"message": "x"}))
    with pytest.raises(httpx.HTTPStatusError):
        await opendata.georisques("gaspar", code_insee="00000")
    assert len(seen) == 1


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_a_transient_error_is_retried_then_succeeds(monkeypatch, status):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status) if len(seen) == 1 else httpx.Response(200, json=RGA_REPLY)

    seen = stub_georisques(monkeypatch, handler)
    assert await opendata.georisques("rga", code_insee="54395") == RGA_REPLY
    assert len(seen) == 2


async def test_three_failures_raise_the_original_http_error(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(503, text="maintenance"))
    with pytest.raises(httpx.HTTPStatusError) as exc:
        await opendata.georisques("rga", code_insee="54395")
    assert exc.value.response.status_code == 503
    assert len(seen) == 3


async def test_a_timeout_is_retried(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if len(seen) < 3:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json=GASPAR_REPLY)

    seen = stub_georisques(monkeypatch, handler)
    assert (await opendata.georisques("gaspar", code_insee="54395"))["results"] == 2
    assert len(seen) == 3


async def test_a_malformed_body_raises_without_retrying(monkeypatch):
    seen = stub_georisques(monkeypatch, lambda r: httpx.Response(200, text="<html>oops</html>"))
    with pytest.raises(ValueError):
        await opendata.georisques("gaspar", code_insee="54395")
    assert len(seen) == 1
