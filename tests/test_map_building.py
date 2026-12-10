"""« Fiche bâtiment » (tools/map_building.py) and `GET /api/v1/map/building`.

DVF comes from tests/sections_world.py (parcel 33063000HT0012); API Carto,
the RNB, the BDNB and ADEME are stubs — nothing reaches the network.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from arpent import buildings, duck, opendata, parcel
from arpent.api import main
from arpent.tools import map_building

from .sections_world import CENTER, PARCEL, bordeaux, build_db, build_listings, point_duck  # noqa: F401

LAT, LNG = CENTER

PARCEL_ANSWER = {"idu": PARCEL, "code_insee": "33063", "commune": "Bordeaux", "section": "HT",
                 "numero": "0012", "contenance_m2": 412}
ZONING = {"document": "PLU", "zone": "UA", "zone_type": "U", "label_long": "Zone urbaine",
          "approved": None, "constructibility": "constructible", "explanation": "…"}
RNB = {"rnb_id": "HVGQ9N7XQHN5", "status": "constructed", "distance_m": 1.0,
       "addresses": [{"ban_id": "33063_5705_00084", "label": "84 Rue du Loup, 33000 Bordeaux",
                      "insee": "33063"}],
       "bdnb_ids": ["bdnb-bc-1"]}
BDNB = {"batiment_groupe_id": "bdnb-bg-X", "logements": 12, "niveaux": 5,
        "annee_construction": 1930, "periode": "avant 1948", "usage": "Résidentiel collectif",
        "parcelles": [PARCEL]}


def dpe(n, etage, surface, date, label="D", complement=None, ban="33063_5705_00084"):
    return {"numero_dpe": str(n), "etiquette_dpe": label, "etiquette_ges": "B",
            "surface": surface, "conso_kwh_m2": 277.0, "energie": "Électricité", "date": date,
            "etage": etage, "complement": complement, "type_batiment": "appartement",
            "adresse": "84 Rue du Loup", "identifiant_ban": ban}


DPES = [
    dpe(1, 0, 25.0, "2025-08-01"),
    dpe(2, 0, 25.2, "2021-02-01", label="F"),  # same flat, older: dropped
    dpe(3, 0, 40.0, "2024-01-01", label="C"),
    dpe(4, 2, 60.0, "2023-05-01", label="E"),
    dpe(5, None, 30.0, "2022-05-01", label="B"),
    dpe(6, -1, 15.0, "2022-06-01", label="G"),
    dpe(7, 1, 33.0, "2022-07-01", label="A"),
]


@pytest.fixture
def stubs(monkeypatch):
    calls: dict[str, list] = {k: [] for k in ("parcel", "zoning", "rnb", "bdnb", "dpe")}

    def recorder(name, value):
        async def fn(*a, **kw):
            calls[name].append((a, kw))
            if isinstance(value, Exception):
                raise value
            return value
        return fn

    def install(**over):
        answers = {"parcel": PARCEL_ANSWER, "zoning": ZONING, "rnb": RNB, "bdnb": BDNB,
                   "dpe": DPES, **over}
        monkeypatch.setattr(parcel, "parcel_at", recorder("parcel", answers["parcel"]))
        monkeypatch.setattr(parcel, "zoning_at", recorder("zoning", answers["zoning"]))
        monkeypatch.setattr(buildings, "rnb_closest", recorder("rnb", answers["rnb"]))
        monkeypatch.setattr(buildings, "bdnb_building", recorder("bdnb", answers["bdnb"]))
        monkeypatch.setattr(opendata, "dpe_at_address", recorder("dpe", answers["dpe"]))
        map_building._memo.clear()

    install()
    calls["install"] = install  # type: ignore[assignment]
    return calls


async def test_the_full_sheet(bordeaux, stubs):  # noqa: F811
    out = await map_building.building(LAT, LNG)
    assert out["id"] == "HVGQ9N7XQHN5" and out["rnb_id"] == "HVGQ9N7XQHN5"
    assert out["address"] == "84 Rue du Loup, 33000 Bordeaux"
    assert out["parcel"] == {"idu": PARCEL, "section_code": "33063000HT", "code_insee": "33063",
                             "commune": "Bordeaux", "section": "HT", "numero": "0012",
                             "contenance_m2": 412}
    assert out["zoning"] == {"document": "PLU", "zone": "UA", "zone_type": "U",
                             "label_long": "Zone urbaine"}
    assert out["building"] == {"logements": 12, "niveaux": 5, "annee_construction": 1930,
                               "periode": "avant 1948", "usage": "Résidentiel collectif",
                               "source": "BDNB"}
    assert out["section_median"]["code"] == "33063000HT"
    assert out["section_median"]["label"] == "Bordeaux · section HT"
    assert out["section_median"]["n"] == 24
    assert out["commune_median"]["code"] == "33063" and out["commune_median"]["label"] == "Bordeaux"
    assert out["errors"] == {}
    # The DPE were asked by the building's BAN address, BDNB by the RNB's ids.
    assert stubs["dpe"][0][1] == {"ban_ids": ["33063_5705_00084"]}
    assert stubs["bdnb"][0][1] == {"rnb_id": "HVGQ9N7XQHN5", "bdnb_ids": ["bdnb-bc-1"]}


async def test_dpe_one_per_dwelling_grouped_by_floor(bordeaux, stubs):  # noqa: F811
    out = (await map_building.building(LAT, LNG))["dpe"]
    assert out["total"] == 6
    labels = [f["label"] for f in out["floors"]]
    assert labels == ["Sous-sol 1", "Rez-de-chaussée", "1er étage", "2e étage",
                      "Étage non renseigné"]
    ground = out["floors"][1]
    assert [i["etiquette_dpe"] for i in ground["items"]] == ["D", "C"]  # by surface
    assert ground["items"][0] == {"etiquette_dpe": "D", "etiquette_ges": "B", "surface": 25.0,
                                  "conso_kwh_m2": 277.0, "energie": "Électricité",
                                  "date": "2025-08-01", "complement": None}


async def test_parcel_sales_one_line_per_mutation_by_year(bordeaux, stubs):  # noqa: F811
    sales = (await map_building.building(LAT, LNG))["sales"]
    assert sales["available"] and sales["total"] == 9
    years = [y["year"] for y in sales["years"]]
    assert years == [2025, 2024, 2023, 2022, 2021]
    y2025 = sales["years"][0]
    assert y2025["n"] == 1 and y2025["median_ppsqm"] == 4500
    # The flat and its cellar: one sale of two lots, priced on the flat's surface.
    assert y2025["sales"][0] == {"date": "2025-08-20", "price": 117000, "ppsqm": 4500,
                                 "surface": 26.0, "type_local": "Appartement, Dépendance",
                                 "lots": 2}
    assert sales["years"][1]["n"] == 2 and sales["years"][1]["median_ppsqm"] is not None


async def test_nothing_under_the_point(bordeaux, stubs):  # noqa: F811
    stubs["install"](parcel=None, zoning={"document": None}, rnb=None, dpe=[])
    out = await map_building.building(LAT, LNG)
    assert out["id"] == f"{LAT:.5f}, {LNG:.5f}"
    assert out["parcel"] is None and out["zoning"] is None and out["building"] is None
    assert out["section_median"] is None and out["commune_median"] is None
    assert out["dpe"] == {"total": 0, "floors": []}
    assert out["sales"] == {"total": 0, "years": [], "available": True}
    # No RNB: BDNB is not asked, the DPE are looked up around the point.
    assert stubs["bdnb"] == [] and stubs["dpe"][0][1] == {"lat": LAT, "lng": LNG}


async def test_every_source_down_still_answers(bordeaux, stubs):  # noqa: F811
    boom = RuntimeError("down")
    stubs["install"](parcel=boom, zoning=boom, rnb=boom, dpe=boom)
    out = await map_building.building(LAT, LNG)
    assert out["errors"] == dict.fromkeys(("parcelle", "plu", "rnb", "dpe"), "source indisponible")
    assert out["parcel"] is None and out["dpe"]["total"] == 0


async def test_bdnb_down_keeps_the_rest(bordeaux, stubs):  # noqa: F811
    stubs["install"](bdnb=RuntimeError("quota"))
    out = await map_building.building(LAT, LNG)
    assert out["errors"] == {"bdnb": "source indisponible"}
    assert out["building"] is None and out["parcel"]["idu"] == PARCEL
    assert out["sales"]["total"] == 9


async def test_the_commune_comes_from_the_rnb_when_the_cadastre_is_silent(
        bordeaux, stubs):  # noqa: F811
    stubs["install"](parcel=None)
    out = await map_building.building(LAT, LNG)
    assert out["commune_median"]["code"] == "33063"
    assert out["section_median"] is None and out["sales"]["total"] == 0
    assert out["id"] == "HVGQ9N7XQHN5"


async def test_without_rnb_the_parcel_names_the_sheet(bordeaux, stubs):  # noqa: F811
    stubs["install"](rnb=None)
    out = await map_building.building(LAT, LNG)
    assert out["id"] == PARCEL and out["address"] is None and out["building"] is None


async def test_a_dvf_file_without_parcel_ids(tmp_path, monkeypatch, stubs):
    import duckdb

    from .sections_world import COLUMNS, sales

    path = tmp_path / "old.duckdb"
    con = duckdb.connect(str(path))
    cols = [c for c in COLUMNS if c != "id_parcelle"]
    con.execute("CREATE TABLE dvf (date_mutation DATE, year INTEGER, nature_mutation VARCHAR, "
                "valeur_fonciere DOUBLE, adresse_numero VARCHAR, adresse_nom_voie VARCHAR, "
                "code_commune VARCHAR, nom_commune VARCHAR, type_local VARCHAR, "
                "surface_reelle_bati DOUBLE, longitude DOUBLE, latitude DOUBLE, "
                "price_per_sqm DOUBLE)")
    con.executemany(f"INSERT INTO dvf ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [r[:-1] for r in sales()])
    con.close()
    point_duck(monkeypatch, path, build_listings(tmp_path / "listings.db"))
    try:
        out = await map_building.building(LAT, LNG)
    finally:
        duck.close()
        map_building._memo.clear()
    assert out["sales"] == {"total": 0, "years": [], "available": False}
    assert out["section_median"] is None and out["commune_median"]["n"] > 0
    assert out["errors"] == {}


async def test_answers_are_remembered_and_degraded_ones_briefly(bordeaux, stubs):  # noqa: F811
    await map_building.building(LAT, LNG)
    await map_building.building(LAT + 1e-7, LNG)  # same rounded point
    assert len(stubs["parcel"]) == 1
    with pytest.raises(ValueError):
        await map_building.building(91.0, 0.0)


@pytest.mark.parametrize("floor,label", [
    (None, "Étage non renseigné"), (0, "Rez-de-chaussée"), (-2, "Sous-sol 2"),
    (1, "1er étage"), (7, "7e étage"),
])
def test_floor_labels(floor, label):
    assert map_building.floor_label(floor) == label


def test_sales_by_year_without_a_usable_surface():
    out = map_building.sales_by_year([
        {"date": "2024-01-01", "year": 2024, "price": 50_000.0, "surface": None,
         "type_local": "Dépendance", "lots": 1, "dwelling": True},
        {"date": "2024-02-01", "year": 2024, "price": 300_000.0, "surface": 80.0,
         "type_local": "Local industriel. commercial ou assimilé", "lots": 1,
         "dwelling": False},
    ])
    assert out["years"][0]["median_ppsqm"] is None
    assert [s["ppsqm"] for s in out["years"][0]["sales"]] == [None, None]
    two = map_building.sales_by_year([
        {"date": "2024-01-01", "year": 2024, "price": 100_000.0, "surface": 25.0,
         "type_local": "Appartement", "lots": 1, "dwelling": True},
        {"date": "2024-02-01", "year": 2024, "price": 150_000.0, "surface": 30.0,
         "type_local": "Appartement", "lots": 1, "dwelling": True},
    ])
    assert two["years"][0]["median_ppsqm"] == 4500  # (4 000 + 5 000) / 2


@pytest.fixture
def api(bordeaux, stubs):  # noqa: F811
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def test_route(api):
    r = api.get("/api/v1/map/building", params={"lat": LAT, "lng": LNG})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "HVGQ9N7XQHN5" and body["sales"]["years"][0]["year"] == 2025
    assert body["dpe"]["floors"][0]["label"] == "Sous-sol 1"
    for bad in ({"lat": 91, "lng": 0}, {"lat": 0, "lng": 181}, {"lat": "x", "lng": 0},
                {"lat": 45}, {"lat": "nan", "lng": 0}):
        assert api.get("/api/v1/map/building", params=bad).status_code == 422, bad
