"""Commune choropleth (tools/map_communes.py) and its route, on the map tests'
world plus the explorer's ads (Nancy, INSEE 54395)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mcp_scraper.api import main
from mcp_scraper.tools import map_communes
from mcp_scraper.web import data

from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export

BOX = (LNG - 0.2, LAT - 0.2, LNG + 0.2, LAT + 0.2)


def test_cells_carry_their_communes_value(explorer):  # noqa: F811
    out = map_communes.communes(BOX)
    nancy = next(c for c in out["communes"] if c["code_commune"] == "54395")
    assert nancy["commune"] == "Nancy" and nancy["sales"] > 0 and nancy["median_ppsqm"] > 0
    # The map world's Nancy sales ads plus the explorer's four (Strasbourg is outside).
    assert nancy["ads"] >= 4
    in_nancy = [f for f in out["features"] if f["properties"]["code_commune"] == "54395"]
    assert in_nancy and {f["properties"]["value"] for f in in_nancy} == {nancy["median_ppsqm"]}
    assert in_nancy[0]["geometry"]["type"] == "Polygon"
    assert out["zone"]["ads"] == sum(c["ads"] for c in out["communes"])
    assert out["value_kind"] == "weighted_cell_medians" and not out["too_wide"]


def test_tap_compare_with_the_legacy_grid(explorer):  # noqa: F811
    """Same box, same res-8 cells as the legacy /api/cells: the new map draws
    exactly the grid the old one did, only coloured by commune."""
    new = {f["id"] for f in map_communes.communes(BOX)["features"]}
    old = {f["id"] for f in data.cells(BOX, 8)["features"]}
    assert new == old
    legacy_sales = sum(f["properties"]["n"] for f in data.cells(BOX, 8)["features"])
    assert map_communes.communes(BOX)["zone"]["sales"] == legacy_sales


def test_rent_bubbles_and_wide_boxes(explorer):  # noqa: F811
    assert all(c["ads"] == 0 for c in map_communes.communes(BOX, "for_rent")["communes"])
    wide = map_communes.communes((0, 40, 8, 50))
    assert wide["too_wide"] and wide["features"] == []


def test_no_listings_cache_still_draws_prices(explorer, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_communes, "query", _failing_on_listings(map_communes.query))
    out = map_communes.communes(BOX)
    assert out["features"] and all(c["ads"] == 0 for c in out["communes"])


def _failing_on_listings(real):
    def q(sql, params=()):
        if "lbc.listings" in sql:
            raise RuntimeError("listings.db missing")
        return real(sql, params)
    return q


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


def test_place_centres_the_map_on_a_commune(api):
    r = api.get("/api/v1/map/place", params={"name": "nancy"})
    assert r.status_code == 200
    body = r.json()
    w, s, e, n = body["bbox"]
    assert w <= body["lng"] <= e and s <= body["lat"] <= n
    assert abs(body["lat"] - LAT) < 0.2 and abs(body["lng"] - LNG) < 0.2
    assert api.get("/api/v1/map/place", params={"name": "Atlantide"}).status_code == 404
    assert api.get("/api/v1/map/place", params={"name": ""}).status_code == 422
