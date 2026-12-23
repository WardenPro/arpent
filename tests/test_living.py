"""Living conditions as they are read (arpent/living.py) and served."""
from __future__ import annotations

import duckdb
import pytest
from fastapi.testclient import TestClient

from arpent import duck, living
from arpent.api import main

from .living_world import ARRONDISSEMENT, VILLAGE, A, B, D, build_db, write_mafrance
from .sections_world import build_listings, point_duck

SCORES = {A: (103, 145), B: (307, 217), D: (171, 90), VILLAGE: (4, 4)}


@pytest.fixture
def world(tmp_path, monkeypatch):
    db = build_db(tmp_path)
    write_mafrance(db, SCORES)
    point_duck(monkeypatch, db, build_listings(tmp_path / "listings.db"))
    yield db
    duck.close()


def test_a_ranked_commune_beside_those_of_its_size(world):
    out = living.commune(B)
    assert (out["code_commune"], out["population"]) == (B, 120_000)
    assert out["peers"] == "communes de plus de 100 000 habitants"
    assert (out["score"], out["rank"], out["rank_of"], out["unranked"]) == (50, 2, 4, None)
    assert [(c["key"], c["label"], c["score"]) for c in out["criteria"]] == [
        ("safety", "Sécurité", 67), ("health", "Santé", 67),
        ("shops", "Commerces et restaurants", 33), ("leisure", "Sport, culture et loisirs", 67),
        ("station", "Gare", 17)]
    assert (out["safety"]["from_year"], out["safety"]["to_year"]) == (2023, 2025)
    assert out["safety"]["indicators"][0] == {
        "key": "burglary", "label": "Cambriolages de logement", "unit": "pour 1 000 logements",
        "rate": 2.0, "published": True, "peers_rate": 2.5}
    assert {i["unit"] for i in out["safety"]["indicators"][1:]} == {"pour 1 000 habitants"}
    assert out["health"] == {
        "emergency": {"name": "Centre Hospitalier Général d'Aubagne", "distance_km": 11.1},
        "maternity": {"name": "Clinique La Croix", "distance_km": 11.1},
        "doctors_10k": 20.0, "peers_doctors_10k": 15.0}
    assert out["caveats"] == [living.SCORE_CAVEAT, living.EQUIPMENT_CAVEAT]
    assert out["safety"]["caveats"] == [living.SAFETY_CAVEAT]


def test_the_hospital_is_the_nearest_to_the_point_asked(world):
    near = living.commune(D, 45.01, 5.0)
    assert near["health"]["emergency"]["distance_km"] == 1.1
    # Half a point is none: from the middle of the commune.
    assert living.commune(D, 45.01)["health"]["emergency"]["distance_km"] == 33.4


def test_a_village_says_why_it_has_no_rank_and_what_is_estimated(world):
    out = living.commune(VILLAGE)
    assert out["score"] is None and out["peers"] is None and out["criteria"] == []
    assert out["unranked"] == living.UNRANKED
    violence = out["safety"]["indicators"][1]
    assert not violence["published"] and violence["peers_rate"] is None
    assert out["caveats"] == []
    counted, estimated = out["safety"]["caveats"]
    assert counted == living.SAFETY_CAVEAT
    assert estimated == (
        "non publié pour cette commune (violences physiques hors famille) : trop peu de faits. "
        "Le chiffre est la moyenne des communes non publiées du département")
    assert out["mafrance"] is None  # no size to rank it in


def test_the_estimated_rates_are_named_one_after_the_other():
    assert "(cambriolages de logement, vols sans violence) :" in living._estimated_caveat(
        ["Cambriolages de logement", "Vols sans violence"])


def test_a_commune_lacking_a_criterion_says_so(world):
    out = living.commune(ARRONDISSEMENT)
    assert out["peers"] == "arrondissements de Paris, Lyon et Marseille"
    assert out["score"] is None and out["unranked"] == living.UNRANKED_DATA


def test_mafrance_ranks_the_lowest_score_first_among_the_same_size(world):
    out = living.commune(B)["mafrance"]
    assert out["source"] == "mafrance.app" and out["url"] == living.MAFRANCE_URL
    assert len(out["fetched_on"]) == 10 and out["caveats"] == [living.MAFRANCE_CAVEAT]
    assert out["rankings"] == [
        {"key": "safety", "label": "Sécurité", "score": 307, "rank": 3, "rank_of": 3},
        {"key": "environment", "label": "Environnement", "score": 217,
         "rank": 3, "rank_of": 3}]
    assert [r["rank"] for r in living.commune(D)["mafrance"]["rankings"]] == [2, 1]
    assert living.commune("10003")["mafrance"] is None  # not in its answer


def test_a_file_without_mafrance_only_lacks_its_block(tmp_path, monkeypatch):
    db = build_db(tmp_path)
    point_duck(monkeypatch, db, build_listings(tmp_path / "listings.db"))
    try:
        out = living.commune(B)
    finally:
        duck.close()
    assert out["mafrance"] is None and out["score"] == 50


def test_no_hospital_of_a_kind(world):
    duck.close()
    con = duckdb.connect(str(world))
    con.execute("DELETE FROM ref_hospitals WHERE kind = 'maternity'")
    con.execute("UPDATE ref_living SET lat = NULL WHERE code_commune = ?", [A])
    con.close()
    assert living.commune(B)["health"]["maternity"] is None
    assert living.commune(A)["health"]["emergency"] is None


# -------------------------------------------------------------- the route


@pytest.fixture
def api(world):
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


def test_route(api):
    body = api.get(f"/api/v1/map/living/{B}").json()
    assert body["rank"] == 2 and body["mafrance"]["rankings"][0]["rank"] == 3
    unknown = api.get("/api/v1/map/living/99999")
    assert unknown.status_code == 404 and unknown.json()["detail"] == "commune inconnue"
    for bad in ("5439", "543950", "2C004", "abcde"):
        assert api.get(f"/api/v1/map/living/{bad}").status_code == 422


def test_route_without_the_tables(tmp_path, monkeypatch):
    db = tmp_path / "bare.duckdb"
    duckdb.connect(str(db)).close()
    point_duck(monkeypatch, db, build_listings(tmp_path / "listings.db"))
    try:
        with pytest.raises(RuntimeError, match="build_living.py"):
            living.commune(B)
        with TestClient(main.create_app(require_auth=False)) as c:
            assert c.get(f"/api/v1/map/living/{B}").status_code == 503
    finally:
        duck.close()
