"""Offline tests for the map endpoints.

A real DuckDB is built in a temp dir — synthetic `dvf` rows, the H3 grid
produced by the actual builder, and a SQLite listings file with the real
schema — so the SQL, the H3 aggregation and the scoring glue are exercised
rather than mocked. No network, no dependency on the developer's data.
"""
from __future__ import annotations

import importlib.util
import math
import sqlite3
import sys
import time
from pathlib import Path
from typing import Optional

import duckdb
import pytest
from starlette.testclient import TestClient

from arpent import duck, market, opendata, store
from arpent.web import app as web_app, data

from .conftest import require_h3

_SPEC = importlib.util.spec_from_file_location(
    "build_h3", Path(__file__).resolve().parent.parent / "docker" / "dvf" / "build_h3.py"
)
build_h3 = importlib.util.module_from_spec(_SPEC)
sys.modules["build_h3"] = build_h3
_SPEC.loader.exec_module(build_h3)

# The columns the real builder writes, in its order (docker/dvf/build_dvf.py),
# trimmed to what the map reads. `surface_terrain` and `nature_mutation` are in
# here because land is priced on them.
DVF_COLUMNS = """date_mutation, year, nature_mutation, valeur_fonciere,
                 code_commune, nom_commune, adresse_nom_voie, adresse_numero,
                 type_local, surface_reelle_bati, surface_terrain,
                 longitude, latitude, price_per_sqm"""

DVF_DDL = """
CREATE TABLE dvf (
    date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
    valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
    adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
    type_local VARCHAR, surface_reelle_bati DOUBLE, surface_terrain DOUBLE,
    longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
);
"""

LAT, LNG = 48.690, 6.180
BBOX = "6.10,48.62,6.26,48.76"

# 17 Citroëns (thin cohort → median reference) + 32 Peugeots (fitted).
CARS_CITROEN = 17
CARS_TOTAL = 49


def _sales() -> list[tuple]:
    """A 12x12 block of flats at ~2000 €/m². Every row gets its own street
    number: the builder drops multi-lot mutations, and rows sharing an address
    and a price would be read as one building sold in lots."""
    rows = []
    for i in range(12):
        for j in range(12):
            ppsqm = 2000.0 + (i - 6) * 20.0
            surface = 60.0 + j
            rows.append((
                "2024-06-01", 2024, "Vente", ppsqm * surface, "54395", "Nancy",
                "RUE TEST", str(len(rows) + 1), "Appartement", surface, None,
                LNG + j * 0.0012, LAT + i * 0.0009, ppsqm,
            ))
    return rows


def _land_and_parking_sales() -> list[tuple]:
    """What DVF records for the two populations dwellings hide.

    A plot sale carries no `type_local` and no bâti, only `surface_terrain`;
    `nature_mutation` is what separates a building plot from a field, and the
    two differ by a factor of 40 here — as they do in reality. A garage is a
    `Dépendance` with a price and, usually, no usable surface at all.
    """
    rows = []
    n = 10_000                                   # street numbers of their own

    # 8 building plots at 120 €/m², surfaces inside a band around 700 m².
    for i in range(8):
        surface = 520.0 + i * 55.0
        rows.append((
            "2024-05-01", 2024, "Vente terrain à bâtir", 120.0 * surface,
            "54395", "Nancy", "RUE DES TERRAINS", str(n + i), None, None,
            surface, LNG + 0.0015 + i * 0.0002, LAT + 0.0015, None,
        ))
    # 10 fields at 3 €/m², deliberately the SAME surfaces: they pass the band,
    # so only `nature_mutation` can keep them out of a plot's cohort — and they
    # outnumber the plots, so a cohort that let them in would price a building
    # plot at 3 €/m².
    for i in range(10):
        surface = 520.0 + i * 45.0
        rows.append((
            "2024-05-01", 2024, "Vente", 3.0 * surface,
            "54395", "Nancy", "CHEMIN DES PRES", str(n + 100 + i), None, None,
            surface, LNG + 0.0016 + i * 0.0002, LAT + 0.0016, None,
        ))
    # 8 garages around 15 000 €, no surface — the case that made a €/m²
    # impossible in the first place.
    for i in range(8):
        rows.append((
            "2024-04-01", 2024, "Vente", 14_000.0 + i * 250.0,
            "54395", "Nancy", "RUE DES GARAGES", str(n + 200 + i),
            "Dépendance", None, None,
            LNG + 0.0018 + i * 0.0002, LAT + 0.0018, None,
        ))
    return rows


def _listing(lid: str, price: float, *, title: str, desc: str = "") -> tuple:
    now = int(time.time())
    return (
        lid, "leboncoin", "for_sale", "apartment", 65.0, 3, "D",
        price, "particulier", title, f"https://example.test/{lid}",
        LAT + 0.002, LNG + 0.002, "54000", "Nancy", "54", "54395",
        now - 86400 * 5, now, desc,
    )


CAR_COLUMNS = """id, site, kind, brand, model, year, mileage_km, fuel, gearbox,
                 vehicle_type, price, seller_kind, title, url, lat, lng,
                 zipcode, city, department, insee_code, first_seen_at,
                 last_seen_at, description"""


def _car(
    lid: str,
    price: float,
    *,
    brand: str = "Citroën",
    model: str = "C3",
    year: int = 2016,
    km: int = 120_000,
    fuel: str = "Essence",
    title: str = "",
    desc: str = "",
    offset: float = 0.002,
) -> tuple:
    now = int(time.time())
    return (
        lid, "leboncoin", "car", brand, model, year, km, fuel, "Manuelle",
        "citadine", price, "particulier", title or f"{brand} {model} {year}",
        f"https://example.test/{lid}", LAT + offset, LNG + offset,
        "54000", "Nancy", "54", "54395", now - 86400 * 5, now, desc,
    )


PLOT_COLUMNS = """id, site, kind, property_type, surface, price, seller_kind,
                  title, url, lat, lng, zipcode, city, department, insee_code,
                  first_seen_at, last_seen_at, description"""


def _plot(
    lid: str, price: float, surface: Optional[float], *,
    ptype: str = "land", title: str = "", desc: str = "",
) -> tuple:
    now = int(time.time())
    return (
        lid, "leboncoin", "for_sale", ptype, surface, price, "particulier",
        title, f"https://example.test/{lid}", LAT + 0.0015, LNG + 0.0015,
        "54000", "Nancy", "54", "54395", now - 86400 * 9, now, desc,
    )


def _plots() -> list[tuple]:
    """The 8 % of the cache that used to score `null`: plots and a garage."""
    return [
        # 700 m² at 78,6 €/m² against a 120 €/m² plot market: a real discount,
        # and one that only exists if the cohort is plots.
        _plot("plot-bargain", 55_000, 700.0,
              title="Terrain constructible 700 m² viabilisé"),
        # Same €/m², but the ad says why it is cheap.
        _plot("plot-agricole", 55_000, 700.0,
              title="Terrain 700 m²",
              desc="Terrain non constructible, zone agricole, hors réseaux."),
        # A garage: no surface at all, which is exactly why €/m² cannot be the
        # unit here.
        _plot("parking-bargain", 9_000, None, ptype="parking",
              title="Garage fermé en centre-ville"),
    ]


def _hedonic_probes() -> list[tuple]:
    """The two cars the price model is supposed to judge differently from a
    median: one priced exactly right for its very high mileage, one genuinely
    cheap for its low mileage."""
    fair_high_km = 12_000 * math.exp(0.09 * (2018 - 2018) - 0.25 * (230_000 / 100_000))
    deal_low_km = 12_000 * math.exp(0.09 * (2018 - 2018) - 0.25 * (60_000 / 100_000))
    return [
        _car("p208-fair-highkm", round(fair_high_km), brand="Peugeot",
             model="208", year=2018, km=230_000, offset=0.0042),
        _car("p208-deal", round(deal_low_km * 0.70), brand="Peugeot",
             model="208", year=2018, km=60_000, offset=0.0044),
    ]


RENT_COLUMNS = """id, site, kind, property_type, surface, rooms, price,
                  seller_kind, title, url, lat, lng, zipcode, city, department,
                  insee_code, first_seen_at, last_seen_at"""


def _rent(
    lid: str, price: float, surface: float, *, offset: float = 0.002,
    ptype: str = "apartment",
) -> tuple:
    now = int(time.time())
    return (
        lid, "leboncoin", "for_rent", ptype, surface, 3, price, "particulier",
        f"Location {surface:.0f} m²", f"https://example.test/{lid}",
        LAT + offset, LNG + offset, "54000", "Nancy", "54", "54395",
        now - 86400 * 3, now,
    )


def _rentals() -> list[tuple]:
    """Six flats at ~11,7 €/m² next to the sales block — against a 2 000 €/m²
    sale median that is a 7 % gross yield — plus the two rows the guards are
    about: one lonely rental far enough away to own its own cell, and a
    holiday let priced by the night."""
    rents = [
        _rent(f"rent-{i}", 700 + i * 10, 60.0, offset=0.002 + i * 0.0002)
        for i in range(6)
    ]
    rents += [
        # ~1,4 km east: its own res-8 cell, and alone in it.
        _rent("rent-lonely", 700, 60.0, offset=0.012),
        # 150 €/m²: a nightly rate billed monthly, outside the sanity band.
        _rent("rent-holiday", 3_000, 20.0),
    ]
    return rents


def _hedonic_fleet() -> list[tuple]:
    """30 Peugeot 208s drawn from a known depreciation curve — enough rows for
    `hedonic.fit_cohort` to fit, where the 16 C3s above stay on the median.

    Deterministic pseudo-noise rather than a seeded RNG: a perfectly clean
    cohort fits with σ ≈ 0, which the fit refuses (rightly — that is the
    signature of the same car posted twice, not of a market).
    """
    fleet = []
    for i in range(30):
        year = 2014 + i % 8
        km = 20_000 + (i * 37) % 22 * 10_000
        wobble = (i % 5 - 2) * 0.02
        price = 12_000 * math.exp(
            0.09 * (year - 2018) - 0.25 * (km / 100_000) + wobble)
        fleet.append(_car(
            f"p208-{i}", round(price), brand="Peugeot", model="208",
            year=year, km=km, offset=0.003 + i * 0.0003,
        ))
    return fleet


def _fleet() -> list[tuple]:
    """A cohort of 14 comparable C3s around 8 000 €, plus the three cars the
    tests are actually about: a real bargain, a wreck priced like one, and a
    different model that must not end up in the C3 cohort."""
    fleet = [
        _car(f"c3-{i}", 8_000 + i * 120, year=2016 + i % 3,
             km=110_000 + i * 4_000, offset=0.002 + i * 0.0004)
        for i in range(14)
    ]
    fleet += [
        _car("bargain-car", 4_000, title="Citroën C3 2016 à saisir"),
        _car("epave-car", 4_000, title="Citroën C3 2016",
             desc="Vendue pour pièces, moteur HS, ne démarre plus."),
        _car("other-model", 26_000, model="C5 Aircross", year=2021, km=30_000,
             fuel="Diesel"),
    ]
    return fleet


@pytest.fixture
def world(tmp_path, monkeypatch):
    require_h3()
    dvf_path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(dvf_path))
    con.execute(DVF_DDL)
    con.executemany(
        f"INSERT INTO dvf ({DVF_COLUMNS}) VALUES ({','.join('?' * 14)})",
        _sales() + _land_and_parking_sales(),
    )
    con.close()
    assert build_h3.build(dvf_path) == 0

    listings_path = tmp_path / "listings.db"
    conn = sqlite3.connect(listings_path)
    conn.executescript(store._SCHEMA)
    conn.executemany(
        """INSERT INTO listings (id, site, kind, property_type, surface, rooms, dpe,
                                 price, seller_kind, title, url, lat, lng, zipcode,
                                 city, department, insee_code, first_seen_at,
                                 last_seen_at, description)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            # ~1000 €/m² against a 2000 €/m² market: a real discount.
            _listing("bargain", 65_000, title="Appartement 3 pièces 65 m²"),
            # Same price, but the wording explains it — must rank below.
            _listing("viager", 65_000, title="Appartement en viager",
                     desc="Vente en viager occupé, bouquet et rente."),
            # At market: no discount to report.
            _listing("market", 130_000, title="Appartement 3 pièces lumineux"),
        ],
    )
    conn.executemany(
        f"""INSERT INTO listings ({CAR_COLUMNS})
            VALUES ({','.join('?' * 23)})""",
        _fleet() + _hedonic_fleet() + _hedonic_probes(),
    )
    conn.executemany(
        f"""INSERT INTO listings ({RENT_COLUMNS})
            VALUES ({','.join('?' * 18)})""",
        _rentals(),
    )
    conn.executemany(
        f"""INSERT INTO listings ({PLOT_COLUMNS})
            VALUES ({','.join('?' * 18)})""",
        _plots(),
    )
    conn.commit()
    conn.close()

    # The joined read model lives in `duck`; the map, the yield module and the
    # MCP tool all read through it, so pointing it at the temp world is enough
    # for every one of them.
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf_path))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings_path)
    # market.local_markets_sync opens its own connection through opendata.
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(dvf_path))
    monkeypatch.setattr(duck, "_con", None)
    yield tmp_path
    duck.close()


@pytest.fixture
def client(world):
    with TestClient(web_app.create_app()) as c:
        yield c


def test_res_follows_zoom():
    assert data.res_for_zoom(6) == 5
    assert data.res_for_zoom(9) == 6
    assert data.res_for_zoom(11) == 7
    assert data.res_for_zoom(13) == 8
    assert data.res_for_zoom(15) == 9
    assert data.res_for_zoom(19) == 10


def test_commune_search_returns_the_bounds_of_the_matching_grid(client):
    assert client.get("/api/communes", params={"q": " n "}).json() == []
    town, = client.get("/api/communes", params={"q": " nÀnC "}).json()
    assert (town["commune"], town["code_commune"], town["sales"]) == ("Nancy", "54395", 144)
    assert town["south"] <= town["lat"] <= town["north"]
    assert town["west"] <= town["lng"] <= town["east"]


def test_cells_are_geojson_with_ordered_breaks(client):
    r = client.get(f"/api/cells?bbox={BBOX}&zoom=13")
    assert r.status_code == 200
    fc = r.json()
    assert fc["res"] == 8 and fc["features"]
    assert fc["source"] == "dvf"  # sales, not the grid of the ads
    assert fc["breaks"] == sorted(fc["breaks"])
    feat = fc["features"][0]
    ring = feat["geometry"]["coordinates"][0]
    assert len(ring) >= 6
    # (lng, lat), not the reverse — a swapped axis would put France in Somalia.
    assert 5.0 < ring[0][0] < 8.0 and 47.0 < ring[0][1] < 50.0
    assert feat["properties"]["value"] == feat["properties"]["median_ppsqm"]
    assert isinstance(feat["id"], str)  # 64-bit H3 index, unsafe as a JS number


def test_cell_id_survives_the_round_trip(client):
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13").json()
    cell = fc["features"][0]["id"]
    d = client.get(f"/api/cell/8/{cell}").json()
    assert d["cell"]["cell"] == cell
    assert d["sales"] and d["cell"]["n"] == len(d["sales"])


def test_unknown_cell_is_404_including_at_the_limits(client):
    for source in ("dvf", "listings"):
        for res, cell_id in ((0, 0), (8, 1), (10, 2**64 - 1)):
            r = client.get(f"/api/cell/{res}/{cell_id}?source={source}")
            assert r.status_code == 404 and r.json()["error"] == "unknown cell"


def test_malformed_cell_ids_are_rejected_before_the_database(client):
    for source in ("dvf", "listings"):
        for cell_id in ("zz", "-1", "1.5", "1_2", "1e2", "９", str(2**64), "0" * 100):
            r = client.get(f"/api/cell/8/{cell_id}?source={source}")
            assert r.status_code == 400 and "cell_id" in r.json()["error"]


def test_listing_filters_drop_blanks_and_unrelated_keys_but_keep_zero(client, monkeypatch):
    monkeypatch.setattr(data, "listings", lambda *args, **kw: kw["filters"])
    r = client.get(f"/api/listings?bbox={BBOX}&city=&surface_min=0&zipcode=54000&other=x")
    assert r.json() == {"surface_min": "0", "zipcode": "54000"}


def test_bad_bbox_is_a_400_not_a_traceback(client):
    assert client.get("/api/cells").status_code == 400
    assert client.get("/api/cells?bbox=1,2,3").status_code == 400
    assert client.get("/api/cells?bbox=9,48,6,49").status_code == 400   # unordered
    assert client.get("/api/cells?bbox=-20,30,20,60").status_code == 400  # too wide
    assert client.get("/api/cells?bbox=nan,48,7,49").status_code == 400
    assert client.get(f"/api/cells?bbox={BBOX}&zoom=nan").status_code == 400
    for res in (-1, 11):
        r = client.get(f"/api/cells?bbox={BBOX}&res={res}")
        assert r.status_code == 400 and r.json()["error"] == "res must be 0..10"
    assert client.get("/api/cell/11/1").status_code == 400


def test_unknown_metric_falls_back_instead_of_reaching_sql(client):
    r = client.get(f"/api/cells?bbox={BBOX}&zoom=13&metric=n%3B+DROP+TABLE+dvf")
    assert r.status_code == 200
    assert r.json()["metric"] == "n; DROP TABLE dvf"
    v = r.json()["features"][0]["properties"]
    assert v["value"] == v["median_ppsqm"]


@pytest.mark.parametrize("route, key", [
    ("listings?kind=for_sale", "listings"),
    ("cells?zoom=13&source=listings&kind=for_rent", "features"),
    ("cells?zoom=13&source=yield", "features"),
])
def test_property_maps_also_require_the_whole_city_name(client, route, key):
    path = f"/api/{route}&bbox={BBOX}&city="
    assert client.get(path + "nancy").json()[key]
    assert client.get(path + "nan").json()[key] == []


def test_listings_are_scored_but_a_viager_only_has_a_warning(client, monkeypatch):
    body = client.get(f"/api/listings?bbox={BBOX}&property_type=apartment").json()["listings"]
    by_id = {x["id"]: x for x in body}
    assert set(by_id) == {"bargain", "viager", "market"}
    assert by_id["bargain"]["score"] > 0
    assert by_id["bargain"]["decote_pct"] > 40
    assert by_id["viager"]["price_warning"] == "Viager"
    assert "decote_pct" not in by_id["viager"] and "score" not in by_id["viager"]
    assert by_id["market"]["score"] == 0
    # The body is the bulk of the payload and only the dossier needs it.
    assert "description" not in by_id["bargain"]
    monkeypatch.setattr(data, "neighbourhood_trend", lambda _: pytest.fail("No trend for a viager"))
    detail = client.get("/api/listing/viager").json()
    assert detail["listing"]["price_warning"] == by_id["viager"]["price_warning"]
    assert "scoring" not in detail and "trend" not in detail
    assert detail["sales"] and detail["cells"]


def test_dossier_carries_cohort_sales_and_the_h3_stack(client):
    d = client.get("/api/listing/bargain").json()
    assert d["listing"]["id"] == "bargain"
    assert d["scoring"]["score"] > 0
    assert d["sales"] and d["sales"][0]["dist_m"] <= d["sales"][-1]["dist_m"]
    assert [c["res"] for c in d["cells"]] == [5, 6, 7, 8, 9, 10]
    # A coarse cell is the union of its children, so counts never grow with res.
    counts = [c["n"] for c in d["cells"]]
    assert counts == sorted(counts, reverse=True)


def test_unknown_listing_is_404(client):
    assert client.get("/api/listing/nope").status_code == 404


def test_summary_feeds_the_cockpit(client):
    s = client.get(f"/api/summary?bbox={BBOX}&zoom=13").json()
    assert s["dvf"]["cells"] > 0
    assert s["dvf"]["sales"] == 144
    assert s["communes"][0]["code_commune"] == "54395"


def test_risks_requires_a_point(client):
    assert client.get("/api/risks").status_code == 400
    assert client.get("/api/risks?lat=nan&lng=6").status_code == 400
    assert client.get("/api/risks?lat=49&lng=6&insee=abc").status_code == 400


def test_risks_keeps_the_other_sources_when_one_fails(client, monkeypatch):
    async def fake(kind, **kwargs):
        if kind == "radon":
            raise TimeoutError
        return {"code": kwargs["code_insee"]}

    monkeypatch.setattr(opendata, "georisques", fake)
    result = client.get("/api/risks?lat=49&lng=6&insee=54395")
    assert result.status_code == 200
    assert result.json() == {k: {"code": "54395"} for k in ("rga", "sismicite", "gaspar")}


def test_index_serves_the_map(client):
    r = client.get("/")
    assert r.status_code == 200 and "maplibre" in r.text
    assert "script-src 'self' https://unpkg.com" in r.headers["content-security-policy"]
    assert "onclick=" not in r.text
    for asset in ("app.css", "map.js", "panels.js", "dossier.js", "interactions.js"):
        assert client.get(f"/static/{asset}").status_code == 200


# --------------------------------------------------------------------- cars


@pytest.mark.usefixtures("cars_on")
def test_car_mesh_is_built_from_the_listings_themselves(client):
    """No DVF for cars: the mesh can only be the one the ads make."""
    fc = client.get(
        f"/api/cells?bbox={BBOX}&zoom=13&source=listings&kind=car"
        f"&metric=median_price"
    ).json()
    assert fc["source"] == "listings" and fc["features"]
    props = [f["properties"] for f in fc["features"]]
    assert sum(p["n"] for p in props) == CARS_TOTAL   # the whole fleet, once each
    assert all(p["value"] == p["median_price"] for p in props)
    # A car has no surface, so no €/m² — and a null must stay null rather than
    # colouring the cell as if it were a zero.
    assert all(p["median_ppsqm"] is None for p in props)
    assert all(p["median_mileage"] for p in props)


@pytest.mark.usefixtures("cars_on")
def test_cars_are_scored_against_comparable_ads(client):
    body = client.get(
        f"/api/listings?bbox={BBOX}&kind=car&brand=citroen").json()["listings"]
    by_id = {x["id"]: x for x in body}
    assert len(by_id) == CARS_CITROEN
    bargain = by_id["bargain-car"]
    assert bargain["score"] > 0 and bargain["decote_pct"] > 40
    # Same price, same car, but the body says why it is cheap.
    assert by_id["epave-car"]["score"] < bargain["score"]
    assert any(p["flag"] == "epave_pieces" for p in by_id["epave-car"]["penalties"])
    # The cohort is the model's, not the brand's: a C5 Aircross at 26 000 €
    # would look 200 % overpriced against a pool of C3s.
    assert by_id["other-model"]["market"]["scope"] == "brand"
    assert bargain["market"]["scope"] == "model"
    assert bargain["market"]["n_sales"] >= data.CAR_COHORT_MIN


@pytest.mark.usefixtures("cars_on")
def test_a_car_dossier_lists_its_comparables_not_dvf_sales(client):
    d = client.get("/api/listing/bargain-car").json()
    assert d["listing"]["brand"] == "Citroën"
    assert d["scoring"]["decote_pct"] > 40
    assert "sales" not in d and "cells" not in d
    ids = [c["id"] for c in d["comparables"]]
    assert "bargain-car" not in ids                  # never its own comparable
    assert len(ids) >= data.CAR_COHORT_MIN


@pytest.mark.usefixtures("cars_on")
def test_car_filters_fold_accents_and_bound_the_fleet(client):
    def ids(qs):
        return {
            x["id"] for x in
            client.get(f"/api/listings?bbox={BBOX}&kind=car&{qs}").json()["listings"]
        }

    # "Citroen" typed, "Citroën" stored.
    assert len(ids("brand=citroen")) == CARS_CITROEN
    assert ids("model=aircross") == {"other-model"}
    assert ids("fuel=diesel") == {"other-model"}
    assert "other-model" not in ids("year_max=2020")
    assert ids("price_max=4000") == {"bargain-car", "epave-car"}
    assert ids("brand=citroen&mileage_max=40000") == {"other-model"}
    assert ids("brand=tesla") == set()


@pytest.mark.usefixtures("cars_on")
def test_sorting_happens_in_sql_so_a_truncated_page_is_the_right_one(client):
    def prices(sort):
        body = client.get(
            f"/api/listings?bbox={BBOX}&kind=car&sort={sort}"
        ).json()["listings"]
        return [x["price"] for x in body]

    assert prices("price_asc") == sorted(prices("price_asc"))
    assert prices("price_desc") == sorted(prices("price_desc"), reverse=True)
    # An unknown sort falls back instead of reaching SQL, like the metrics do.
    assert len(prices("last_seen_at; DROP TABLE listings")) == CARS_TOTAL


@pytest.mark.usefixtures("cars_on")
def test_summary_carries_the_fleet_and_its_models(client):
    s = client.get(f"/api/summary?bbox={BBOX}&zoom=13&kind=car").json()
    assert s["cars"]["cars"] == CARS_TOTAL
    assert s["cars"]["median_year"] and s["cars"]["median_mileage"]
    # The facet list the brand box is built from, busiest model first.
    models = s["models"]
    assert models[0]["model"] == "208" and models[0]["n"] == 32
    assert {m["model"] for m in models} == {"C3", "208", "C5 Aircross"}
    # The DVF block still ships: it describes the view, whatever layer is on.
    assert s["dvf"]["sales"] == 144


def test_summary_stays_immo_only_without_a_car_kind(client):
    s = client.get(f"/api/summary?bbox={BBOX}&zoom=13").json()
    assert "cars" not in s and "models" not in s


@pytest.mark.usefixtures("cars_on")
def test_a_car_cell_dossier_agrees_with_the_mesh_it_came_from(client):
    fc = client.get(
        f"/api/cells?bbox={BBOX}&zoom=13&source=listings&kind=car"
    ).json()
    feat = max(fc["features"], key=lambda f: f["properties"]["n"])
    d = client.get(
        f"/api/cell/{fc['res']}/{feat['id']}?source=listings&kind=car"
    ).json()
    assert d["source"] == "listings"
    assert d["cell"]["n"] == feat["properties"]["n"] == len(d["listings"])
    assert all(x["kind"] == "car" for x in d["listings"])


def test_a_car_cell_id_that_is_not_one_is_a_404(client):
    r = client.get("/api/cell/8/1?source=listings&kind=car")
    assert r.status_code == 404


def test_a_dvf_cell_carries_its_yearly_series_for_the_compare_panel(client):
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13").json()
    d = client.get(f"/api/cell/8/{fc['features'][0]['id']}").json()
    assert d["series"] and all(row["year"] == 2024 for row in d["series"])
    assert sum(row["n"] for row in d["series"]) == len(d["sales"])
    # Every kind on the cell, not just the one the map is showing: the three
    # flats sit at its centre, and the fleet parked around them is spread wider
    # than one hexagon.
    assert {"bargain", "viager", "market"} <= {x["id"] for x in d["listings"]}


# ------------------------------------------- modèle de prix des voitures


def _cars(client, qs=""):
    body = client.get(f"/api/listings?bbox={BBOX}&kind=car{qs}").json()["listings"]
    return {x["id"]: x for x in body}


@pytest.mark.usefixtures("cars_on")
def test_a_thick_cohort_is_priced_by_a_fitted_model(client):
    cars = _cars(client, "&brand=peugeot")
    m = cars["p208-0"]["market"]
    assert m["model"] == "hedonic"
    assert m["n"] >= 30 and m["expected_price"] > 0
    assert m["expected_low"] < m["expected_price"] < m["expected_high"]
    # The curve the fixture was generated from: 9 %/an, 25 %/100 000 km, which
    # in percentage terms is 1 - exp(-0.09) and 1 - exp(-0.25).
    assert abs(m["depreciation_per_year_pct"] - 8.6) < 2.5
    assert abs(m["depreciation_per_100k_km_pct"] - 22.1) < 3.5


@pytest.mark.usefixtures("cars_on")
def test_a_thin_cohort_keeps_the_median_reference(client):
    """16 C3s cannot support a regression, and inventing one on 16 rows would
    be worse than the median it replaces."""
    m = _cars(client, "&brand=citroen")["c3-0"]["market"]
    assert m["model"] == "knn_median"
    assert "expected_price" not in m


@pytest.mark.usefixtures("cars_on")
def test_a_high_mileage_car_at_the_right_price_is_not_a_bargain(client):
    """The case the median gets wrong. The 20 nearest ads to a 230 000 km car
    all have far less mileage, so their median is a price no such car sells
    for and the gap it reports is really the mileage."""
    fair = _cars(client)["p208-fair-highkm"]
    assert fair["market"]["model"] == "hedonic"
    assert abs(fair["decote_pct"]) < 8          # priced where the model expects

    # What the median would have said about the very same car.
    pool = data.car_pool(["peugeot"])
    cohort = sorted(
        (c for c in pool if c["id"] != "p208-fair-highkm"),
        key=lambda c: data._car_distance(
            {"year": 2018, "mileage_km": 230_000}, c, pool),
    )[:data.CAR_COHORT_K]
    median_view = data.score_one_car(
        {"id": "x", "price": fair["price"], "year": 2018, "mileage_km": 230_000},
        cohort, "model",
    )
    # The same car, two references. The median reports a double-digit discount
    # that is really the mileage; the fit reports the few percent that are
    # actually there. The score gap is narrower than the décote gap, because
    # the fit is also *more* confident (32 rows, tight residuals) — which is
    # the right trade: it is surer about a smaller number.
    assert median_view["decote_pct"] > 10
    assert median_view["decote_pct"] > 3 * abs(fair["decote_pct"])
    assert median_view["score"] > fair["score"]


@pytest.mark.usefixtures("cars_on")
def test_a_genuinely_cheap_car_still_scores(client):
    """The model has to keep finding what is actually there: 30 % under its
    own expectation, at a mileage the cohort covers."""
    deal = _cars(client)["p208-deal"]
    assert deal["market"]["model"] == "hedonic"
    assert deal["decote_pct"] > 25
    assert deal["robust_z"] > 3 and deal["score"] > 0


# ------------------------------------------------ terrains et parkings


def _by_id(client, qs=""):
    body = client.get(f"/api/listings?bbox={BBOX}{qs}").json()["listings"]
    return {x["id"]: x for x in body}


def test_a_plot_is_priced_against_plots(client):
    """A 557 m² plot has no comparable among dwellings of 334-780 m²
    *habitables*, which is why every one of them used to score null."""
    plot = _by_id(client, "&property_type=land")["plot-bargain"]
    m = plot["market"]
    assert m["basis"] == "land" and m["unit"] == "€/m² de terrain"
    # 55 000 / 700 m² of terrain, not of floor area.
    assert plot["price_per_sqm"] == round(55_000 / 700, 2)
    assert plot["score"] > 0 and 30 < plot["decote_pct"] < 40
    assert m["n_sales"] >= market.MIN_SALES_BY_BASIS[market.LAND]


def test_a_field_does_not_set_the_price_of_a_building_plot(client):
    """The fixture holds 10 fields at 3 €/m² against 8 plots at 120, at the same
    surfaces and the same distance. Mixed, the median is a field."""
    m = _by_id(client, "&property_type=land")["plot-bargain"]["market"]
    assert m["scope"] == "terrain à bâtir"
    assert 100 < m["median_ppsqm"] < 140


def test_a_plot_is_not_penalised_for_being_a_plot(client):
    """`terrain_seul` (x0.05) exists because land used to be priced against
    dwellings. Applying it now would punish the plot twice for the same fact."""
    plots = _by_id(client, "&property_type=land")
    flags = {p["flag"] for p in plots["plot-bargain"]["penalties"]}
    assert "terrain_seul" not in flags and not flags
    # The one that says why it is cheap keeps its own penalty, and ranks below.
    agricole = plots["plot-agricole"]
    assert "non_constructible" in {p["flag"] for p in agricole["penalties"]}
    assert agricole["score"] < plots["plot-bargain"]["score"]


def test_a_garage_is_priced_whole(client):
    """€/m² of a 12 m² box is not a number anyone trades on — and DVF carries
    no surface for most dependencies anyway."""
    parking = _by_id(client, "&property_type=parking")["parking-bargain"]
    m = parking["market"]
    assert m["basis"] == "unit" and m["unit"] == "€"
    assert parking["surface"] is None          # and still scored
    assert parking["price_per_sqm"] == 9_000   # the whole price, per the basis
    assert 14_000 < m["median_ppsqm"] < 16_000
    assert parking["score"] > 0 and 35 < parking["decote_pct"] < 45


def test_a_plot_dossier_lists_the_sales_it_was_priced_against(client):
    d = client.get("/api/listing/plot-bargain").json()
    assert d["scoring"]["market"]["basis"] == "land"
    sales = d["sales"]
    assert sales, "a plot dossier must list plot sales, not flats"
    # Terrain surfaces and DVF's own label for the mutation.
    assert all(300 < s["surface"] < 1100 for s in sales)
    assert {s["type_local"] for s in sales} <= {"Vente terrain à bâtir", "Vente"}


def test_nearby_sales_band_a_dwelling_on_its_surface(world):
    """±40 % around the listing's surface: the flats run 60-71 m², so a 50 m²
    listing keeps those up to 70 m² and drops the 71 m² ones."""
    sales = data.nearby_sales(LAT, LNG, surface=50.0, property_type="apartment",
                              radius_m=3000, limit=500)
    surfaces = {s["surface"] for s in sales}
    assert surfaces == {60.0 + j for j in range(11)}
    larger = data.nearby_sales(LAT, LNG, surface=110.0, property_type="apartment",
                               radius_m=3000, limit=500)
    assert {s["surface"] for s in larger} == set(range(66, 72))  # includes exactly −40 %
    unbanded = data.nearby_sales(LAT, LNG, property_type="apartment",
                                 radius_m=3000, limit=500)
    assert {s["surface"] for s in unbanded} == {60.0 + j for j in range(12)}


def test_nearby_sales_band_a_plot_on_land_area(world):
    sales = data.nearby_sales(LAT, LNG, surface=450, property_type="land")
    assert {s["surface"] for s in sales} == {520, 565, 575, 610, 630}  # includes exactly +40 %


def test_nearby_sales_put_no_surface_band_on_a_parking(world):
    """A garage is priced whole and DVF gives it no surface: a band would keep
    none of them, whatever surface the ad states."""
    sales = data.nearby_sales(LAT, LNG, surface=12.0, property_type="parking",
                              radius_m=3000, limit=500)
    assert len(sales) == 8
    assert {s["type_local"] for s in sales} == {"Dépendance"}


def test_the_dwelling_path_is_untouched(client):
    """The whole point of a basis is that the built path keeps its meaning."""
    flat = _by_id(client, "&property_type=apartment")["bargain"]
    assert flat["market"]["basis"] == "built"
    assert flat["market"]["unit"] == "€/m²"
    assert "scope" not in flat["market"]
    assert flat["price_per_sqm"] == round(65_000 / 65, 2)


# ---------------------------------------------------- rendement locatif


def test_yield_mesh_joins_rents_to_sales(client):
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13&source=yield").json()
    assert fc["source"] == "yield" and fc["features"]
    cells = {f["id"]: f["properties"] for f in fc["features"]}
    rich = max(cells.values(), key=lambda p: p["n_rent"])
    # 6 flats at ~11,7 €/m² against a 2 000 €/m² sale median → ~7 %.
    assert rich["n_rent"] == 6
    assert 6.0 < rich["yield_pct"] < 8.0
    assert rich["value"] == rich["yield_pct"]
    # Priced against the DVF median of the same dwelling type, and saying so.
    assert rich["sale_basis"] == "appartements"
    assert rich["sale_ppsqm"] == rich["median_ppsqm_appart"]


def test_a_lonely_rental_yields_nothing_rather_than_a_number(client):
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13&source=yield").json()
    thin = [f["properties"] for f in fc["features"]
            if f["properties"]["n_rent"] < data.yields.MIN_RENTS]
    assert thin, "the lonely rental should still land in its own cell"
    # The rent side is reported; the ratio is not invented from one landlord.
    assert all(p["rent_ppsqm"] and p["yield_pct"] is None for p in thin)


def test_a_holiday_let_does_not_become_the_rent_median(client):
    """3 000 € for 20 m² is a nightly rate billed monthly. Left in, it would
    double the median rent of its cell and the yield with it."""
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13&source=yield").json()
    rich = max((f["properties"] for f in fc["features"]),
               key=lambda p: p["n_rent"])
    assert rich["rent_ppsqm"] < data.yields.RENT_PPSQM_MAX
    assert rich["n_rent"] == 6          # the holiday let is not one of them


def test_a_dvf_cell_dossier_carries_the_rent_side(client):
    fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13&source=yield").json()
    feat = max(fc["features"], key=lambda f: f["properties"]["n_rent"])
    d = client.get(f"/api/cell/8/{feat['id']}").json()
    rent = d["rent"]
    assert rent["n"] == feat["properties"]["n_rent"]
    assert rent["sale_basis"] == "appartements"
    # The dossier and the mesh compute the same hexagon the same way.
    assert abs(rent["yield_pct"] - feat["properties"]["yield_pct"]) < 0.01


def test_commune_yield_ships_its_ingredients_and_its_caveats(client):
    from arpent import yields

    y = yields.commune_yield(city="nancy")          # accents and case folded
    assert y["commune"] == "Nancy" and y["insee"] == "54395"
    assert 6.0 < y["gross_yield_pct"] < 8.0
    assert y["rents"]["n"] == 7                     # the holiday let excluded
    assert y["sales"]["n_sales"] == 144
    assert y["sales"]["basis"] == "Appartement"     # the rentals' own type
    assert any("BRUT" in c for c in y["caveats"])
    assert y["cells"] and y["cells"][0]["yield_pct"] is not None


def test_commune_yield_needs_a_commune(client):
    from arpent import yields

    with pytest.raises(ValueError):
        yields.commune_yield()


@pytest.mark.asyncio
async def test_the_mcp_tool_answers_with_the_same_number(client):
    from arpent import server, yields

    tool = await server.rental_yield(city="Nancy")
    assert tool["gross_yield_pct"] == yields.commune_yield(city="Nancy")["gross_yield_pct"]
    assert (await server.rental_yield())["error"]


def test_rentals_are_not_priced_against_sales(client):
    """DVF holds sale prices. Scoring a rent against them does not produce a
    rough answer, it produces a 100 % discount on every rental."""
    body = client.get(f"/api/listings?bbox={BBOX}&kind=for_rent").json()["listings"]
    assert len(body) == len(_rentals())
    assert all("score" not in x and "decote_pct" not in x for x in body)
    # The rent per m² is the client's job here — the server declines to price
    # it, but the number itself is not a secret.
    assert all(x["price"] and x["surface"] for x in body)


# ---------- the zone read behind the `dossier` tool ----------


def test_zone_prices_reads_a_point_the_way_the_map_reads_a_cell(client):
    """`dossier` prices a place with no listing to anchor on, so this goes
    straight at a lat/lng — same DVF, same basis logic, no ad involved."""
    z = market.zone_prices(LAT, LNG, property_type="apartment", radius_m=2_000)
    assert z["basis"] == "built" and z["unit"] == "€/m²"
    assert z["usable"] and z["n_sales"] >= market.MIN_SALES_BY_BASIS[market.BUILT]
    assert 1_800 < z["median"] < 2_200                # the fixture's ~2000 €/m²
    assert z["p25"] <= z["median"] <= z["p75"]
    assert z["median_surface"] and z["last_year"]


def test_zone_prices_on_land_picks_building_plots_over_fields(client):
    z = market.zone_prices(LAT, LNG, property_type="land", radius_m=2_000)
    assert z["basis"] == "land" and z["unit"] == "€/m² de terrain"
    assert z["scope"] == "terrain à bâtir"
    assert 100 < z["median"] < 140                    # 120, not the fields' 3
    assert z["usable"]


def test_zone_prices_land_keeps_building_plots_when_the_band_is_thin(client):
    """1 500 m² lies outside the band of every plot in the fixture (520-905 m²).
    The answer must still be the building plots, not the fields' 3 €/m²."""
    z = market.zone_prices(LAT, LNG, property_type="land", radius_m=2_000, surface=1_500)
    assert z["scope"] == "terrain à bâtir"
    assert z["surface_filtered"] is False and z["surface_band"] is None
    assert z["n_sales"] == z["n_sales_unbanded"] == 8
    assert 100 < z["median"] < 140


def test_zone_prices_land_bounds_building_plots_to_the_asked_surface(client):
    """700 m² puts all eight plots and all ten fields in the band. The plot split
    still decides, so the median is the plots' 120 €/m², not a mix with fields."""
    z = market.zone_prices(LAT, LNG, property_type="land", radius_m=2_000, surface=700)
    assert z["scope"] == "terrain à bâtir" and z["surface_filtered"] is True
    assert z["surface_band"] == [420.0, 980.0]
    assert z["median"] == pytest.approx(120.0)
    assert z["n_sales"] == z["n_sales_unbanded"] == 8


def test_zone_prices_far_from_any_sale_says_so(client):
    z = market.zone_prices(0.0, 0.0, property_type="apartment", radius_m=500)
    assert z["n_sales"] == 0 and not z["usable"]
    assert z["median"] is None


def test_seen_days_filter_is_an_epoch_cutoff():
    sql, params = data.filter_sql({"seen_days": "3"})
    assert "last_seen_at >= ?" in sql
    assert abs(params[0] - (time.time() - 3 * 86400)) < 5
