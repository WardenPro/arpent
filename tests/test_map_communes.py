"""Commune choropleth (tools/map_communes.py) and its route, on the map tests'
world plus the explorer's ads (Nancy, INSEE 54395)."""
from __future__ import annotations

import sqlite3
import time

import duckdb
import pytest
from fastapi.testclient import TestClient

from arpent import departements
from arpent.api import main
from arpent.insee import department_of
from arpent.tools import cache_search, map_communes
from arpent.tools.cache_search import CacheFilters
from arpent.web import data

from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_web import LAT, LNG, _rentals, world  # noqa: F401 — fixture re-export

BOX = (LNG - 0.2, LAT - 0.2, LNG + 0.2, LAT + 0.2)


def test_cells_carry_their_communes_value(explorer):  # noqa: F811
    out = map_communes.communes(BOX)
    nancy = next(c for c in out["communes"] if c["code_commune"] == "54395")
    assert nancy["commune"] == "Nancy" and nancy["sales"] > 0 and nancy["median_ppsqm"] > 0
    assert isinstance(nancy["median_ppsqm"], int)
    assert not out["truncated"] and out["type"] == "FeatureCollection"
    # The map world's Nancy sales ads plus the explorer's four (Strasbourg is outside).
    assert nancy["ads"] >= 4
    in_nancy = [f for f in out["features"] if f["properties"]["code_commune"] == "54395"]
    assert in_nancy and {f["properties"]["value"] for f in in_nancy} == {nancy["median_ppsqm"]}
    assert in_nancy[0]["geometry"]["type"] == "Polygon"
    assert all(f["properties"]["commune"] == "Nancy" for f in in_nancy)
    assert all("cell_rents" not in f["properties"] for f in in_nancy)
    assert out["zone"]["ads"] == sum(c["ads"] for c in out["communes"])
    assert out["value_kind"] == "weighted_cell_medians" and not out["too_wide"]


def test_the_busiest_communes_are_listed_first(monkeypatch):
    def commune(code, sales):
        return {"code_commune": code, "commune": code, "sales": sales,
                "median_ppsqm": 2000.0, "lat": LAT, "lng": LNG}

    rows = [commune("54001", 3), commune("54003", 90), commune("54004", 12),
            commune("54002", 12)]
    monkeypatch.setattr(map_communes, "query", lambda sql, params=(): rows)
    monkeypatch.setattr(map_communes, "_ads", lambda kind, bbox: [])
    by_code, found = map_communes._sale_communes(BOX, "for_sale")
    # As many sales: by INSEE code.
    assert [c["code_commune"] for c in found] == ["54003", "54002", "54004", "54001"]


def test_reaching_the_cell_cap_warns_the_map(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "CELL_LIMIT", 1)
    result = map_communes.communes(BOX)
    assert len(result["features"]) == 1 and result["truncated"]


def test_tap_compare_with_the_legacy_grid(explorer):  # noqa: F811
    """Same box, same res-8 cells as the legacy /api/cells: the new map draws
    exactly the grid the old one did, only coloured by commune."""
    new = {f["id"] for f in map_communes.communes(BOX)["features"]}
    old = {f["id"] for f in data.cells(BOX, 8)["features"]}
    assert new == old
    legacy_sales = sum(f["properties"]["n"] for f in data.cells(BOX, 8)["features"])
    assert map_communes.communes(BOX)["zone"]["sales"] == legacy_sales


def test_rent_bubbles_and_wide_boxes(explorer):  # noqa: F811
    # Les locations du monde de test sont écrites en `for_rent`, comme par
    # l'indexeur (elles l'étaient en « rental », que rien ne lisait) : toutes à Nancy.
    rents = map_communes.communes(BOX, "for_rent")["communes"]
    assert next(c for c in rents if c["code_commune"] == "54395")["ads"] == len(_rentals())
    assert all(c["ads"] == 0 for c in rents if c["code_commune"] != "54395")
    wide = map_communes.communes((0, 40, 8, 50), "for_rent")
    assert wide["too_wide"] and wide["communes"] == []
    assert {d["code"]: d["ads"] for d in wide["departments"] if d["ads"]} == {"54": len(_rentals())}


def test_rents_use_monthly_asking_prices_at_every_scale(api):
    for box, key in [(BOX, "communes"), ((0, 40, 8, 50), "departments")]:
        result = api.get("/api/v1/map/communes", params={
            "kind": "for_rent", "bbox": ",".join(map(str, box))}).json()
        assert result["value_kind"] == "median_asking_rent"
        assert result["zone"][key] == 1
        if key == "departments":
            assert result["zone"]["communes"] == 0
            assert all(d["rents"] == 0 for d in result[key] if not d["ads"])
        area = next(c for c in result[key] if c["ads"])
        for stats in (area, result["zone"]):
            # The holiday let contributes to the count but not to a monthly rate.
            assert stats["ads"] == 8 and stats["rents"] == 7 and stats["sales"] == 0
            assert stats["median_ppsqm"] == 12
        drawn = [f["properties"] for f in result["features"]]
        assert {p["value"] for p in drawn if p["value"] is not None} == {12}
        if key == "communes":
            assert all(11 < p["cell_value"] < 13 and not p["cell_sales"] for p in drawn)
            assert sum(p["cell_rents"] for p in drawn) == 7


def test_rent_decimals_survive_from_the_cell_to_the_department(explorer):  # noqa: F811
    _add_ads(explorer, [_map_ad("rent68", 47.75, 7.33, price=787, kind="for_rent",
                               insee="68224", city="Mulhouse")])
    city = map_communes.communes((7.32, 47.74, 7.34, 47.76), "for_rent")
    assert city["features"][0]["properties"]["cell_value"] == 15.74
    assert city["communes"][0]["median_ppsqm"] == 15.74
    wide = map_communes.communes(FRANCE, "for_rent")
    area = next(d for d in wide["departments"] if d["code"] == "68")
    assert area["median_ppsqm"] == 15.74 and area["rents"] == 1


def test_rent_zone_is_over_ads_not_commune_medians(explorer):  # noqa: F811
    _add_ads(explorer, [_map_ad("expensive", *LONELY, kind="for_rent", price=2000,
                               insee="54001", city="Example")])
    result = map_communes.communes(BOX, "for_rent")
    assert result["zone"]["median_ppsqm"] == 12.08
    assert result["zone"]["rents"] == 8 and result["zone"]["communes"] == 2
    assert [c["median_ppsqm"] for c in result["communes"]] == [12, 40]


def test_no_monthly_reference_never_falls_back_to_sales(explorer):  # noqa: F811
    _add_ads(explorer, [_map_ad("only-holiday", *LONELY, price=8000, kind="for_rent")])
    result = map_communes.communes(ZOOMED, "for_rent")
    assert result["zone"]["ads"] == 1 and not result["zone"]["rents"]
    assert not result["zone"]["communes"]
    assert result["zone"]["median_ppsqm"] is None
    assert not result["breaks"] and not result["features"]


def test_no_listings_cache_still_draws_prices(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query))
    out = map_communes.communes(BOX)
    assert out["features"] and all(c["ads"] == 0 for c in out["communes"])
    assert map_communes.place("Nancy") is not None


def _failing_on_listings(real, error=RuntimeError):
    def q(sql, params=()):
        if "lbc.listings" in sql:
            raise error("listings.db missing")
        return real(sql, params)
    return q


@pytest.mark.parametrize("read", [
    lambda: map_communes.communes(BOX)["communes"],
    lambda: map_communes.communes(FRANCE)["features"],
    lambda: [map_communes.listings(BOX)],
], ids=["bubbles", "overview", "pins"])
@pytest.mark.parametrize(("error", "logged"), [
    # A failure would pass for a town without an ad: the log tells them apart.
    (duckdb.IOException, ["map: ads not read: IOException"]),
    # No ads table yet: a fresh install, asked again at every move of the map.
    (duckdb.CatalogException, []),
])
def test_ads_that_cannot_be_read_are_logged(explorer, monkeypatch, caplog, read, error, logged):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query, error))
    assert read()  # the prices, or the empty street, all the same
    assert [r.getMessage() for r in caplog.records if r.name == map_communes.__name__] == logged


@pytest.fixture
def api(explorer):  # noqa: F811
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def test_route(api):
    bbox = ",".join(str(v) for v in BOX)
    r = api.get("/api/v1/map/communes", params={"bbox": bbox})
    assert r.status_code == 200 and r.json()["communes"][0]["code_commune"]
    for bad in ("1,2,3", "a,b,c,d", "1,2,3,4,5"):
        assert api.get("/api/v1/map/communes", params={"bbox": bad}).status_code == 422, bad
    for empty in ("0,0,0,0", "10,50,5,45", "0,95,1,96"):
        assert api.get("/api/v1/map/communes", params={"bbox": empty}).json()["communes"] == []
    assert api.get("/api/v1/map/communes", params={"bbox": bbox, "kind": "boat"}).status_code == 422


def test_cells_keep_their_own_median_for_street_level(explorer):  # noqa: F811
    old = {f["id"]: f["properties"] for f in data.cells(BOX, 8)["features"]}
    for f in map_communes.communes(BOX)["features"]:
        props = f["properties"]
        assert props["cell_sales"] == old[f["id"]]["n"]
        legacy = old[f["id"]]["median_ppsqm"]
        assert props["cell_value"] == (round(legacy) if legacy is not None else None)
        assert props["cell_value"] is None or isinstance(props["cell_value"], int)


def test_place_centres_the_map_on_a_commune(api):
    r = api.get("/api/v1/map/place", params={"name": "nancy"})
    assert r.status_code == 200
    body = r.json()
    w, s, e, n = body["bbox"]
    assert w <= body["lng"] <= e and s <= body["lat"] <= n
    assert abs(body["lat"] - LAT) < 0.2 and abs(body["lng"] - LNG) < 0.2
    assert api.get("/api/v1/map/place", params={"name": "Atlantide"}).status_code == 404
    assert api.get("/api/v1/map/place", params={"name": ""}).status_code == 422


# ------------------------------------------------- zoomed in: ads stay on the map
#
# Signalé : « quand je zoome, la carte n'affiche plus les biens en base ». Les
# bulles n'étaient gardées que pour les communes dont une maille DVF res-8 a
# son centre dans la boîte : zoomé entre deux mailles, ou pour une annonce dont
# le code INSEE n'est pas celui des ventes (Paris 75056 contre 751xx), les
# annonces bien présentes dans la boîte disparaissaient.

_AD_COLUMNS = """id, site, kind, property_type, surface, rooms, price, title, url,
                 lat, lng, zipcode, city, department, insee_code, first_seen_at,
                 last_seen_at, removed_at"""

# North-east of the Nancy sales block (48.690–48.700, 6.180–6.193): no res-8
# cell centre anywhere near.
LONELY = (48.75, 6.25)
ZOOMED = (6.245, 48.745, 6.255, 48.755)


def _map_ad(lid, lat, lng, *, kind="for_sale", insee="54395", city="Nancy", price=100_000,
            removed=None, first_seen=None):
    now = int(time.time())
    return (lid, "leboncoin", kind, "apartment", 50.0, 2, price, f"Annonce {lid}",
            f"https://www.leboncoin.fr/ad/{lid}", lat, lng, "54000", city, "54", insee,
            first_seen or now - 86400, now, removed)


def _add_ads(world_dir, ads):
    conn = sqlite3.connect(world_dir / "listings.db")
    conn.executemany(f"INSERT INTO listings ({_AD_COLUMNS}) VALUES ({','.join('?' * 18)})", ads)
    conn.commit()
    conn.close()


def test_place_outside_dvf_uses_only_active_housing_in_that_town(explorer):  # noqa: F811
    _add_ads(explorer, [
        _map_ad("flat68", 47.74, 7.32, city="Mulhouse"),
        _map_ad("rent68", 47.76, 7.34, city="Mulhouse", kind="for_rent"),
        _map_ad("other68", 47.9, 7.42, city="Mulhouse-sur-Test"),
        _map_ad("removed68", 47.5, 7.11, city="Mulhouse", removed=123),
        _map_ad("auto68", 47.4, 7.22, city="Mulhouse", kind="car"),
    ])
    point = map_communes.place("MULHOUSE")
    assert point["bbox"] == pytest.approx([7.32, 47.74, 7.34, 47.76])
    assert (point["lat"], point["lng"]) == pytest.approx((47.75, 7.33))


def _active_in_box(world_dir, box, kind):
    w, s, e, n = box
    conn = sqlite3.connect(world_dir / "listings.db")
    (count,) = conn.execute(
        "SELECT count(*) FROM listings WHERE removed_at IS NULL AND kind = ? "
        "AND insee_code IS NOT NULL AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?",
        (kind, s, n, w, e)).fetchone()
    conn.close()
    return count


def test_zoomed_on_ads_without_a_visible_sales_cell(explorer):  # noqa: F811
    _add_ads(explorer, [_map_ad("lonely-1", *LONELY), _map_ad("lonely-2", LONELY[0] + 0.001,
                                                             LONELY[1] + 0.002)])
    out = map_communes.communes(ZOOMED)
    assert out["features"] == []  # no sales cell in so small a box
    [nancy] = out["communes"]
    assert nancy["code_commune"] == "54395" and nancy["ads"] == 2
    assert nancy["commune"] == "Nancy" and nancy["sales"] == 0 and nancy["median_ppsqm"] is None
    # Placed at the ads' own barycentre, inside the box.
    assert nancy["lat"] == pytest.approx(LONELY[0] + 0.0005)
    assert nancy["lng"] == pytest.approx(LONELY[1] + 0.001)
    assert out["zone"]["ads"] == 2 and out["zone"]["sales"] == 0


def test_ads_whose_code_is_not_the_sales_one_still_count(explorer):  # noqa: F811
    """Paris: leboncoin says 75056, DVF records the arrondissement (751xx). The
    ad keeps its own bubble, next to the communes that have sales."""
    _add_ads(explorer, [_map_ad("paris-1", LAT + 0.004, LNG + 0.004, insee="75056", city="Paris"),
                        _map_ad("paris-2", LAT + 0.006, LNG + 0.006, insee="75056", city="Paris")])
    out = map_communes.communes(BOX)
    paris = next(c for c in out["communes"] if c["code_commune"] == "75056")
    assert paris["commune"] == "Paris" and paris["ads"] == 2 and paris["sales"] == 0
    assert paris["lat"] == pytest.approx(LAT + 0.005) and paris["lng"] == pytest.approx(LNG + 0.005)
    # Communes with sales come first; the legend's classes ignore the price-less one.
    assert out["communes"][0]["sales"] > 0
    assert out["breaks"] == data.quantile_breaks(
        [c["median_ppsqm"] for c in out["communes"] if c["sales"]])
    assert out["zone"]["communes"] == sum(1 for c in out["communes"] if c["sales"])


@pytest.mark.parametrize("kind", ["for_sale", "for_rent"])
def test_every_active_ad_in_the_box_is_counted(explorer, kind):  # noqa: F811
    _add_ads(explorer, [
        _map_ad("z-sale", *LONELY), _map_ad("z-rent", *LONELY, kind="for_rent"),
        _map_ad("z-paris", LAT + 0.004, LNG + 0.004, insee="75056", city="Paris", kind=kind),
        # Sold or withdrawn: off the map.
        _map_ad("z-gone", LAT + 0.004, LNG + 0.004, kind=kind, removed=int(time.time())),
    ])
    for box in (BOX, ZOOMED, (LNG - 0.01, LAT - 0.01, LNG + 0.01, LAT + 0.01)):
        out = map_communes.communes(box, kind)
        assert out["zone"]["ads"] == sum(c["ads"] for c in out["communes"])
        assert out["zone"]["ads"] == _active_in_box(explorer, box, kind), box
    assert map_communes.communes(ZOOMED, kind)["zone"]["ads"] == 1


def test_an_empty_zoomed_box_has_no_bubble(explorer):  # noqa: F811
    out = map_communes.communes((1.0, 45.0, 1.01, 45.01))
    assert out["communes"] == [] and out["features"] == [] and out["zone"]["ads"] == 0


def test_no_listings_cache_while_zoomed(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query))
    assert map_communes.communes(ZOOMED)["communes"] == []


# ------------------------------------------- too wide for communes: the overview
#
# Signalé : « trop dézoomé, on ne voit aucune alvéole ni bulle, on ne sait pas
# où zoomer ». La page s'ouvre sur toute la France, plus large que les 3° des
# communes : elle était vide. Elle montre désormais les départements, leurs
# contours colorés par leur €/m², avec leur nombre d'annonces à l'intérieur.

FRANCE = (-5.2, 41.3, 9.6, 51.1)


def _department_prices():
    """Each département's sales and weighted €/m², from the legacy res-8 grid."""
    sums: dict[str, tuple[int, float]] = {}
    for f in data.cells((-180, -90, 180, 90), 8)["features"]:
        props = f["properties"]
        code = department_of(props["code_commune"])
        sales, total = sums.get(code, (0, 0.0))
        sums[code] = (sales + props["n"], total + props["n"] * props["median_ppsqm"])
    return {code: (sales, round(total / sales)) for code, (sales, total) in sums.items()}


def _active_in_departement(world_dir, code, kind="for_sale"):
    conn = sqlite3.connect(world_dir / "listings.db")
    rows = conn.execute("SELECT insee_code FROM listings WHERE removed_at IS NULL AND kind = ? "
                        "AND insee_code IS NOT NULL AND lat IS NOT NULL AND lng IS NOT NULL",
                        (kind,)).fetchall()
    conn.close()
    return sum(1 for (insee,) in rows if department_of(insee) == code)


def test_a_wide_box_draws_the_departements_it_touches(explorer):  # noqa: F811
    out = map_communes.communes(FRANCE)
    outlines = departements.outlines()
    codes = [d["code"] for d in out["departments"]]
    assert out["type"] == "FeatureCollection" and out["too_wide"] and out["communes"] == []
    assert out["value_kind"] == "weighted_cell_medians" and not out["truncated"]
    # Metropolitan France, Corsica included, and nothing overseas.
    assert {"29", "54", "2A", "2B", "06", "59"} <= set(codes) and "974" not in codes
    assert codes == sorted(codes)
    prices = _department_prices()
    assert set(prices) == {"54"}  # the test world sells in Nancy only
    for dep, f in zip(out["departments"], out["features"], strict=True):
        outline = outlines[dep["code"]]
        sales, ppsqm = prices.get(dep["code"], (0, None))
        assert dep == {"code": dep["code"], "nom": outline.nom, "sales": sales, "median_ppsqm": ppsqm,
                       "ads": dep["ads"], "lng": outline.label[0], "lat": outline.label[1],
                       "bbox": list(outline.bbox)}
        assert f == {"type": "Feature", "id": dep["code"], "geometry": outline.geometry,
                     "properties": {"departement": dep["code"], "nom": outline.nom,
                                    "value": ppsqm, "ads": dep["ads"]}}
    nancy = out["departments"][codes.index("54")]
    assert nancy["nom"] == "Meurthe-et-Moselle" and nancy["ads"] == _active_in_departement(explorer, "54")
    # One priced département: a single class, and the zone is its own.
    assert out["breaks"] == [] and out["zone"] == {
        "communes": 0, "departments": 1, "sales": nancy["sales"], "ads": nancy["ads"],
        "median_ppsqm": nancy["median_ppsqm"]}


def test_a_departement_counts_all_its_ads_and_prices(explorer):  # noqa: F811
    _add_ads(explorer, [
        _map_ad("ov-dom-1", -21.10, 55.50, insee="97411", city="Saint-Denis"),
        _map_ad("ov-dom-2", -21.30, 55.40, insee="97411", city="Saint-Denis"),
        _map_ad("ov-paris", 48.86, 2.35, insee="75056", city="Paris"),
        _map_ad("ov-gone", 48.86, 2.35, insee="75056", city="Paris", removed=int(time.time())),
        _map_ad("ov-rent", 48.86, 2.35, insee="75056", city="Paris", kind="for_rent"),
        _map_ad("ov-nowhere", None, None, insee="75056", city="Paris"),
    ])
    globe = map_communes.communes((-180, -60, 180, 60))
    ads = {d["code"]: d["ads"] for d in globe["departments"] if d["ads"]}
    # Three characters overseas; a sold ad, a rental, an ad with no position do not count.
    assert ads == {"54": _active_in_departement(explorer, "54"), "974": 2, "75": 1}
    assert len(globe["departments"]) == len(departements.outlines())
    assert globe["zone"]["ads"] == sum(ads.values())
    # A box over Nancy's corner of Lorraine still counts every ad of the
    # département and prices all of its sales, not only those in the box.
    corner = map_communes.communes((6.5, 46.0, 10.0, 49.0))
    nancy = next(d for d in corner["departments"] if d["code"] == "54")
    assert nancy["ads"] == ads["54"] and nancy["sales"] == _department_prices()["54"][0]
    assert {d["code"] for d in corner["departments"]} >= {"54", "67", "88", "68", "90"}
    assert "75" not in {d["code"] for d in corner["departments"]}


def test_the_departements_of_a_box_are_those_its_edges_touch(explorer):  # noqa: F811
    w, s, e, n = departements.outlines()["2A"].bbox
    # Each box 4° across, wide enough for the overview, on one side of Corse-du-Sud.
    for box in ((w - 4, s, w, n), (e, s, e + 4, n), (w, n, e, n + 4), (w, s - 4, e, s)):
        assert "2A" in {d["code"] for d in map_communes.communes(box)["departments"]}, box
    for box in ((w - 4, s, w - 0.001, n), (e + 0.001, s, e + 4, n), (w, n + 0.001, e, n + 4),
                (w, s - 4, e, s - 0.001)):
        assert "2A" not in {d["code"] for d in map_communes.communes(box)["departments"]}, box


def test_departements_are_priced_and_classed_together(explorer, monkeypatch):  # noqa: F811
    real = map_communes.query

    def priced(sql, params=()):
        if "dvf_h3" in sql and "GROUP BY 1" in sql:
            return [{"code": "54", "sales": 100, "median_ppsqm": 2000.4},
                    {"code": "57", "sales": 300, "median_ppsqm": 3000.0},
                    {"code": "88", "sales": 0, "median_ppsqm": None}]
        return real(sql, params)
    monkeypatch.setattr(map_communes, "query", priced)
    out = map_communes.communes((5.5, 48.0, 9.0, 49.5))
    deps = {d["code"]: d for d in out["departments"]}
    assert deps["54"]["median_ppsqm"] == 2000 and deps["57"]["median_ppsqm"] == 3000
    assert deps["88"]["median_ppsqm"] is None and deps["67"]["sales"] == 0
    assert out["breaks"] == data.quantile_breaks([2000, 3000])
    assert out["zone"]["departments"] == 2 and out["zone"]["sales"] == 400
    assert out["zone"]["median_ppsqm"] == round((100 * 2000.4 + 300 * 3000) / 400)


def test_a_wide_box_without_listings_cache_still_draws_prices(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query))
    out = map_communes.communes(FRANCE)
    assert out["features"] and all(d["ads"] == 0 for d in out["departments"])
    assert out["zone"]["ads"] == 0 and out["zone"]["sales"] > 0


def test_a_wide_box_over_the_sea_has_nothing(explorer):  # noqa: F811
    out = map_communes.communes((-60, -60, -50, -50))
    assert out["features"] == [] and out["departments"] == [] and out["breaks"] == []
    assert out["zone"] == {"communes": 0, "departments": 0, "sales": 0, "ads": 0, "median_ppsqm": None}


def test_the_overview_through_the_route(api):
    body = api.get("/api/v1/map/communes", params={"bbox": ",".join(map(str, FRANCE))}).json()
    nancy = next(d for d in body["departments"] if d["code"] == "54")
    assert body["too_wide"] and body["features"] and nancy["nom"] == "Meurthe-et-Moselle"
    assert body["zone"]["departments"] == 1


# ------------------------------------------- street level: one pin per ad

STREET = (LNG - 0.01, LAT - 0.01, LNG + 0.01, LAT + 0.01)


def test_street_level_lists_the_ads_themselves(explorer):  # noqa: F811
    _add_ads(explorer, [
        _map_ad("pin-rent", LAT + 0.004, LNG + 0.004, kind="for_rent", price=800),
        _map_ad("pin-gone", LAT + 0.004, LNG + 0.004, removed=int(time.time())),
        _map_ad("pin-paris", LAT + 0.004, LNG + 0.004, insee="75056", city="Paris"),
        _map_ad("pin-noinsee", LAT + 0.005, LNG + 0.005, insee=None, city=None),
        _map_ad("pin-far", *LONELY),
    ])
    out = map_communes.listings(STREET)
    got = {l["id"] for l in out["listings"]}
    # Every active sale in the box, whatever its INSEE code (or lack of one).
    assert {"pin-paris", "pin-noinsee", "seaview", "commerce", "pro-flat", "bargain"} <= got
    assert not got & {"pin-rent", "pin-gone", "pin-far", "far-away"}
    assert all(l["kind"] == "for_sale" for l in out["listings"])
    assert out["total"] == len(out["listings"]) and not out["truncated"] and not out["too_wide"]
    w, s, e, n = STREET
    assert all(w <= l["lng"] <= e and s <= l["lat"] <= n for l in out["listings"])
    pin = next(l for l in out["listings"] if l["id"] == "pin-paris")
    assert pin == {"id": "pin-paris", "title": "Annonce pin-paris", "price": 100_000.0,
                   "kind": "for_sale", "property_type": "apartment", "surface": 50.0,
                   "rooms": 2, "city": "Paris", "lat": LAT + 0.004, "lng": LNG + 0.004,
                   "furnished": None}
    rents = map_communes.listings(STREET, CacheFilters(kind="for_rent"))["listings"]
    assert "pin-rent" in {l["id"] for l in rents}
    assert all(l["kind"] == "for_rent" for l in rents)


def test_street_level_is_capped_newest_first(explorer, monkeypatch):  # noqa: F811
    now = int(time.time())
    _add_ads(explorer, [_map_ad(f"cap-{i}", LAT + 0.004, LNG + 0.004, first_seen=now - i)
                        for i in range(5)]
             # Same first sighting: the id breaks the tie, the same way every time.
             + [_map_ad(f"tie-{c}", LAT + 0.004, LNG + 0.004, first_seen=now + 10) for c in "ba"])
    monkeypatch.setattr(map_communes, "LISTING_LIMIT", 4)
    out = map_communes.listings(STREET)
    assert [l["id"] for l in out["listings"]] == ["tie-a", "tie-b", "cap-0", "cap-1"]
    assert out["truncated"] and out["total"] > 4
    assert map_communes.listings(STREET) == out


def test_pins_refuse_only_boxes_wider_than_a_country(explorer):  # noqa: F811
    wide = map_communes.listings((-30.0, 30.0, 30.0, 60.0))
    assert wide == {"listings": [], "total": 0, "truncated": False, "too_wide": True}
    empty = map_communes.listings((1.0, 45.0, 1.01, 45.01))
    assert empty == {"listings": [], "total": 0, "truncated": False, "too_wide": False}
    # An inverted box contains nothing, rather than everything.
    assert map_communes.listings((LNG + 0.01, LAT, LNG - 0.01, LAT + 0.01))["listings"] == []


def test_street_level_without_a_listings_cache(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query))
    assert map_communes.listings(STREET) == {
        "listings": [], "total": 0, "truncated": False, "too_wide": False}


def test_listings_route(api):
    bbox = ",".join(str(v) for v in STREET)
    r = api.get("/api/v1/map/listings", params={"bbox": bbox})
    assert r.status_code == 200
    body = r.json()
    assert body["listings"] and body["total"] == len(body["listings"]) and not body["too_wide"]
    rents = api.get("/api/v1/map/listings", params={"bbox": bbox, "kind": "for_rent"}).json()
    assert all(l["kind"] == "for_rent" for l in rents["listings"])
    planisphere = "-30,30,30,60"
    assert api.get("/api/v1/map/listings", params={"bbox": planisphere}).json()["too_wide"]
    for bad in ("1,2,3", "a,b,c,d", "1,2,3,4,5"):
        assert api.get("/api/v1/map/listings", params={"bbox": bad}).status_code == 422, bad
    assert api.get("/api/v1/map/listings", params={"bbox": bbox, "kind": "car"}).status_code == 422
    assert api.get("/api/v1/map/listings").status_code == 422  # no box, no pins


# ------------------------------------- the explorer's map: its search, any zoom
#
# La vue « Carte » de l'explorateur épingle les annonces de la recherche en
# cours dans la zone affichée, à tous les zooms : mêmes filtres que la liste,
# des boîtes aussi larges qu'une région ou la France, un plafond sur le nombre.

def _pins(box=STREET, **filters):
    return {l["id"] for l in map_communes.listings(box, CacheFilters(**filters))["listings"]}


def test_pins_follow_the_explorers_filters(explorer):  # noqa: F811
    _add_ads(explorer, [_map_ad("cheap-far", *LONELY, price=50_000),
                        _map_ad("dear", LAT + 0.004, LNG + 0.004, price=400_000)])
    every = _pins()
    assert {"seaview", "commerce", "pro-flat", "bargain", "dear"} <= every
    assert "cheap-far" not in every  # outside the box, whatever its price
    assert "dear" not in _pins(price_max=150_000)
    assert {"seaview", "commerce"} <= _pins(price_max=150_000)
    # Keywords, seller, DPE: the explorer's own SQL, not a copy of it.
    assert _pins(q="vue mer") == {"seaview", "pro-flat"}
    assert _pins(seller_kind="pro") == {"pro-flat"}
    assert {"seaview", "pro-flat"} <= _pins(dpe_max="B")
    assert "commerce" not in _pins(dpe_max="B")
    assert _pins(property_type="house") == set()
    assert "seaview" in _pins(city="nancy") and _pins(city="Strasbourg") == set()


def test_pins_match_the_explorers_count_inside_the_box(explorer):  # noqa: F811
    """The pins of a box holding the whole search are the search itself."""
    whole = (LNG - 2, LAT - 2, LNG + 2, LAT + 2)  # Nancy and Strasbourg, ~ a region
    for filters in ({}, {"q": "vue mer"}, {"price_max": 100_000}, {"department": "67"}):
        pins = map_communes.listings(whole, CacheFilters(**filters))
        listed = cache_search.search(cache_search.CacheQuery(**filters, page_size=100))
        located = {l["id"] for l in listed["listings"] if l["lat"] is not None}
        assert listed["total"] <= 100
        assert {l["id"] for l in pins["listings"]} == located, filters
        assert pins["total"] == len(located) and not pins["too_wide"]


def test_a_region_wide_box_is_pinned(explorer):  # noqa: F811
    """Zoomed out to a town (0.4°), a region (4°), France: the pins are still there."""
    near = _pins(BOX)
    assert {"seaview", "pro-flat"} <= near and "far-away" not in near
    region = _pins((LNG - 2, LAT - 2, LNG + 2, LAT + 2))
    assert "far-away" in region and near <= region
    france = map_communes.listings((-5.2, 41.3, 9.6, 51.1))
    assert not france["too_wide"]
    assert {"far-away", "seaview"} <= {l["id"] for l in france["listings"]}


def test_a_capped_search_keeps_the_newest_in_a_fixed_order(explorer, monkeypatch):  # noqa: F811
    now = int(time.time())
    _add_ads(explorer, [_map_ad(f"cap-{i}", LAT + 0.004, LNG + 0.004, first_seen=now - i,
                                price=60_000 + i) for i in range(6)]
             + [_map_ad(f"tie-{c}", LAT + 0.004, LNG + 0.004, first_seen=now + 10, price=61_000)
                for c in "cab"])
    monkeypatch.setattr(map_communes, "LISTING_LIMIT", 5)
    out = map_communes.listings(BOX, CacheFilters(price_min=60_000, price_max=61_000))
    assert [l["id"] for l in out["listings"]] == ["tie-a", "tie-b", "tie-c", "cap-0", "cap-1"]
    # `total` counts the filtered search, not the whole box.
    assert out["total"] == 9 and out["truncated"]
    assert map_communes.listings(BOX, CacheFilters(price_min=60_000, price_max=61_000)) == out


def test_route_takes_the_explorers_filters(api):
    base = {"bbox": ",".join(str(v) for v in BOX)}
    every = api.get("/api/v1/map/listings", params=base).json()
    keyed = api.get("/api/v1/map/listings", params={**base, "q": "vue mer"}).json()
    assert {l["id"] for l in keyed["listings"]} == {"seaview", "pro-flat"}
    assert keyed["total"] == 2 < every["total"]
    cheap = api.get("/api/v1/map/listings",
                    params={**base, "price_max": 92_000, "property_type": "apartment"}).json()
    assert cheap["listings"] and all(l["price"] <= 92_000 for l in cheap["listings"])
    # The explorer's validation, word for word.
    for bad in ({"zipcode": "75"}, {"dpe_max": "Z"}, {"near": "91,2"}, {"price_min": -1},
                {"property_type": "castle"}):
        assert api.get("/api/v1/map/listings", params={**base, **bad}).status_code == 422, bad
