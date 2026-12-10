"""Section choropleth (tools/map_sections.py) and `GET /api/v1/map/sections`,
on the small Bordeaux of tests/sections_world.py."""
from __future__ import annotations

import duckdb
import pytest
from fastapi.testclient import TestClient

from arpent import duck
from arpent.api import main
from arpent.tools import map_sections

from .sections_world import bordeaux, build_db, build_listings, point_duck  # noqa: F401

BOX = (-0.70, 44.80, -0.50, 44.90)


def test_sections_in_the_box_with_their_medians(bordeaux):  # noqa: F811
    out = map_sections.sections(BOX)
    by_code = {f["id"]: f for f in out["features"]}
    # KI has no sale: never stored, never drawn.
    assert set(by_code) == {"33063000HT", "33063000HU", "33063123AB", "33281000AB"}
    ht = by_code["33063000HT"]["properties"]
    assert ht["sales"] == 24 and ht["p25"] <= ht["value"] <= ht["p75"]
    assert ht["label"] == "Bordeaux · section HT" and ht["code_commune"] == "33063"
    assert by_code["33063123AB"]["properties"]["label"] == "Bordeaux · section 123 AB"
    assert by_code["33281000AB"]["properties"]["value"] == 3000
    assert by_code["33063000HU"]["geometry"]["type"] == "Polygon"
    # Busiest first; the legend is built from the drawn values.
    assert out["features"][0]["id"] == "33063000HT"
    assert out["breaks"] == sorted(out["breaks"]) and out["breaks"]
    assert out["available"] and not out["too_wide"] and not out["truncated"]
    assert out["value_kind"] == "section_median" and out["kind"] == "all"


def test_kind_filters_the_population(bordeaux):  # noqa: F811
    houses = map_sections.sections(BOX, "house")
    assert [f["id"] for f in houses["features"]] == ["33063000HT"]
    assert houses["features"][0]["properties"]["value"] == 3500
    flats = map_sections.sections(BOX, "apartment")
    assert flats["features"][0]["properties"]["sales"] == 21
    with pytest.raises(ValueError):
        map_sections.sections(BOX, "castle")


def test_box_edges_and_wide_boxes(bordeaux):  # noqa: F811
    # A box touching only HU's eastern half.
    only_hu = map_sections.sections((-0.565, 44.835, -0.5649, 44.8351))
    assert [f["id"] for f in only_hu["features"]] == ["33063000HU"]
    assert map_sections.sections((10, 10, 10.1, 10.1))["features"] == []
    wide = map_sections.sections((-1.5, 44.0, -0.5, 45.0))
    assert wide["too_wide"] and wide["features"] == [] and wide["breaks"] == []


def test_the_cap_marks_a_truncated_answer(bordeaux, monkeypatch):  # noqa: F811
    monkeypatch.setattr(map_sections, "SECTION_LIMIT", 2)
    out = map_sections.sections(BOX)
    assert len(out["features"]) == 2 and out["truncated"]


def test_a_dvf_file_without_sections_says_so(tmp_path, monkeypatch):
    dvf = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    point_duck(monkeypatch, dvf, build_listings(tmp_path / "listings.db"))
    try:
        out = map_sections.sections(BOX)
    finally:
        duck.close()
    assert out["available"] is False and out["features"] == []


def test_labels():
    assert map_sections.section_label(None, None, None) == "Commune inconnue · section ?"
    assert map_sections.section_label("Nancy", "AB", "000") == "Nancy · section AB"


@pytest.fixture
def api(bordeaux):  # noqa: F811
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def test_route(api):
    bbox = ",".join(str(v) for v in BOX)
    r = api.get("/api/v1/map/sections", params={"bbox": bbox, "kind": "apartment"})
    assert r.status_code == 200
    body = r.json()
    assert body["type"] == "FeatureCollection" and body["kind"] == "apartment"
    assert body["features"][0]["properties"]["code"] == "33063000HT"
    for bad in ("1,2,3", "a,b,c,d"):
        assert api.get("/api/v1/map/sections", params={"bbox": bad}).status_code == 422
    assert api.get("/api/v1/map/sections",
                   params={"bbox": bbox, "kind": "castle"}).status_code == 422
    assert api.get("/api/v1/map/sections",
                   params={"bbox": "-2,40,2,50"}).json()["too_wide"] is True


def test_route_without_a_database(api, monkeypatch):
    def broken(*a, **kw):
        raise duckdb.IOException("no file")

    monkeypatch.setattr(map_sections, "query", broken)
    r = api.get("/api/v1/map/sections", params={"bbox": ",".join(str(v) for v in BOX)})
    assert r.status_code == 503
