"""The explorer's « near a station / a school » filters, sorts and cards, the
map's « Gares et écoles » layer, and the MCP tool — over the explorer's world.

The distances are written straight into listings.db: how they are computed is
tests/test_proximity.py's business, how they are searched is this file's.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from arpent import duck
from arpent.api import main
from arpent.tools import cache_search, map_pois
from arpent.tools.cache_search import CacheFilters, CacheQuery

from .pois_world import STATION_ROWS, write_reference
from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_web import world  # noqa: F401 — explorer depends on it

# id → (station_m, station_name, ecole_m, maternelle_m, elementaire_m, college_m, lycee_m)
DISTANCES = {
    "seaview": (450, "Nancy-Ville", 200, 200, 350, 900, 2000),
    "commerce": (1200, "Nancy-Ville", 600, 600, 700, 400, 1500),
    "pro-flat": (300, "Nancy-Ville", None, None, None, 1800, 800),
    "bad-images": (5000, "Pompey", 2500, 2600, 2500, 3000, 6000),
    # far-away: no reference within reach — every column NULL.
}


@pytest.fixture
def near(explorer):  # noqa: F811
    conn = sqlite3.connect(explorer / "listings.db")
    for lid, d in DISTANCES.items():
        conn.execute(
            "UPDATE listings SET station_m=?, station_name=?, ecole_m=?, maternelle_m=?, "
            "elementaire_m=?, college_m=?, lycee_m=?, proximity_at=1 WHERE id=?", (*d, lid))
    conn.commit()
    conn.close()
    return explorer


@pytest.fixture
def api(near):
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def ids(result):
    return [listing["id"] for listing in result["listings"]]


def search(**kw):
    return cache_search.search(CacheQuery(**kw))


# ------------------------------------------------------------- filters

def test_station_filter(near):
    assert set(ids(search(station_max_m=500))) == {"seaview", "pro-flat"}
    assert set(ids(search(station_max_m=1200))) == {"seaview", "pro-flat", "commerce"}


def test_school_filter_reads_the_level_asked(near):
    # « École »: maternelle or élémentaire; pro-flat has none within reach.
    assert set(ids(search(school_max_m=650))) == {"seaview", "commerce"}
    assert set(ids(search(school_max_m=1000, school_level="college"))) == {"seaview", "commerce"}
    assert set(ids(search(school_max_m=1000, school_level="lycee"))) == {"pro-flat"}


def test_both_filters_and_the_others_combine(near):
    assert ids(search(station_max_m=1000, school_max_m=300)) == ["seaview"]
    assert ids(search(station_max_m=1000, q="vue mer", seller_kind="pro")) == ["pro-flat"]


def test_sorted_by_the_nearest_station_then_school(near):
    assert ids(search(sort="station_asc"))[:4] == ["pro-flat", "seaview", "commerce", "bad-images"]
    # Never computed (far-away, and the world's other ads): after them all.
    assert "far-away" in ids(search(sort="station_asc"))[4:]
    assert ids(search(sort="school_asc"))[:3] == ["seaview", "commerce", "bad-images"]
    assert ids(search(sort="school_asc", school_level="lycee"))[:2] == ["pro-flat", "commerce"]


def test_each_card_carries_its_distances(near):
    cards = {c["id"]: c for c in search(page_size=100)["listings"]}
    assert cards["seaview"]["proximity"] == {
        "station_m": 450, "station_name": "Nancy-Ville", "ecole_m": 200, "maternelle_m": 200,
        "elementaire_m": 350, "college_m": 900, "lycee_m": 2000}
    assert cards["far-away"]["proximity"] is None
    assert cache_search.detail("seaview")["listing"]["proximity"]["station_m"] == 450
    assert cache_search.cards(["commerce"])[0]["proximity"]["college_m"] == 400


@pytest.mark.parametrize("bad", [
    {"station_max_m": 0}, {"station_max_m": 49}, {"station_max_m": 25_001},
    {"school_max_m": -1}, {"school_level": "creche"}, {"sort": "metro_asc"},
])
def test_rejects_out_of_contract_distances(bad):
    with pytest.raises(ValidationError):
        CacheQuery(**bad)


def test_the_school_column_is_a_whitelist():
    assert CacheFilters(school_level="college").school_column() == "college_m"
    assert CacheFilters().school_column() == "ecole_m"


# ----------------------------------------------- a cache not migrated yet

def test_a_v6_cache_knows_no_distance(explorer):  # noqa: F811
    """The site reads listings.db without migrating it: until the MCP server
    or the indexer adds the columns, a distance filter matches nothing, a
    distance sort falls back to the newest, and no card claims a distance."""
    with closing(sqlite3.connect(explorer / "listings.db")) as conn:
        # SQLite 3.46 can leave a broken CREATE statement after DROP COLUMN near a comment.
        missing = {*cache_search.PROXIMITY_COLUMNS, "proximity_at"}
        cols = [r[1] for r in conn.execute("PRAGMA table_info(listings)") if r[1] not in missing]
        conn.execute("ALTER TABLE listings RENAME TO source_v7")
        conn.execute(f"CREATE TABLE listings AS SELECT {', '.join(cols)} FROM source_v7")
        conn.execute("PRAGMA user_version = 6")
        conn.commit()
    assert search(station_max_m=1000)["total"] == 0
    assert search(school_max_m=1000)["total"] == 0
    recent = ids(search(sort="recent"))
    assert ids(search(sort="station_asc")) == recent
    assert all(c["proximity"] is None for c in search()["listings"])
    assert cache_search.detail("seaview")["listing"]["proximity"] is None


def test_a_missing_column_is_looked_for_again(explorer, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(duck, "query", lambda sql, params=(): calls.append(params) or [])
    assert cache_search._has_proximity_columns() is False
    assert cache_search._has_proximity_columns() is False   # cached for a while
    assert calls == [("proximity_at",)]
    monkeypatch.setattr(duck, "_RECHECK_S", 0.0)
    assert cache_search._has_proximity_columns() is False
    assert len(calls) == 2


# ------------------------------------------------------------------ API

def test_the_api_filters_and_returns_the_distances(api):
    r = api.get("/api/v1/listings", params={"station_max_m": 500, "sort": "station_asc"})
    assert r.status_code == 200
    body = r.json()
    assert ids(body) == ["pro-flat", "seaview"]
    assert body["listings"][1]["proximity"]["ecole_m"] == 200
    assert api.get("/api/v1/listings", params={"school_level": "creche"}).status_code == 422


def test_the_map_pins_take_the_same_filters(api):
    r = api.get("/api/v1/map/listings", params={"bbox": "6.10,48.62,6.26,48.76",
                                                "station_max_m": 500})
    assert r.status_code == 200
    assert {p["id"] for p in r.json()["listings"]} == {"seaview", "pro-flat"}


def test_the_parse_endpoint_reads_a_distance(api):
    r = api.get("/api/v1/listings/parse", params={"text": "appartement près de la gare à Nancy"})
    assert r.json()["filters"] == {"property_type": "apartment", "city": "Nancy",
                                   "station_max_m": 1000}


# -------------------------------------------------------------- map layer

BOX = (6.10, 48.62, 6.26, 48.80)


def test_the_layer_says_when_the_reference_is_missing(near):
    assert map_pois.pois(BOX) == {"places": [], "too_wide": False, "truncated": False,
                                  "available": False}


def test_the_layer_lists_stations_then_schools(near, monkeypatch):
    duck.close()
    write_reference(near / "dvf.duckdb")
    out = map_pois.pois(BOX)
    assert out["available"] and not out["too_wide"] and not out["truncated"]
    kinds = [p["kind"] for p in out["places"]]
    assert kinds == ["station"] * STATION_ROWS + ["school"] * 4
    primary = next(p for p in out["places"] if p["name"] == "École primaire Jules Ferry")
    assert primary["levels"] == ["elementaire", "maternelle"] and primary["public"] is True
    # Strasbourg's lycée is outside the box.
    assert "Lycée de Strasbourg" not in {p["name"] for p in out["places"]}
    monkeypatch.setattr(map_pois, "LIMIT", 2)
    assert map_pois.pois(BOX)["truncated"] is True


def test_the_layer_refuses_a_whole_region(near):
    assert map_pois.pois((5.0, 47.0, 7.0, 49.0))["too_wide"] is True


def test_the_layer_endpoint(api):
    duck.close()
    write_reference(_dvf_of())
    r = api.get("/api/v1/map/pois", params={"bbox": ",".join(str(v) for v in BOX)})
    assert r.status_code == 200
    assert r.json()["places"][0] == {"kind": "station", "name": "Frouard", "lat": 48.76,
                                     "lng": 6.13, "levels": [], "public": None}
    assert api.get("/api/v1/map/pois", params={"bbox": "nope"}).status_code == 422


def _dvf_of():
    from arpent import opendata

    return opendata.DVF_DB_PATH


# ------------------------------------------------------------------ MCP

async def test_the_mcp_tool_takes_the_distances(near):
    from arpent import server

    out = await server.search_cache(school_max_m=1000, school_level="lycee")
    assert ids(out) == ["pro-flat"]
    assert out["listings"][0]["proximity"]["lycee_m"] == 800
    assert "invalid filters" in (await server.search_cache(station_max_m=10))["error"]
