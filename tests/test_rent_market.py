"""The rents set beside a rental ad (`arpent/rent_market.py`), on the map's
test world: six flats of 60 m² at 700-750 € by Nancy's block, one alone 1.4 km
away, and a nightly let that is no rent."""
from __future__ import annotations

import sqlite3
import time

import pytest

from arpent import duck, rent_market, rents
from arpent.web import data

from .test_api_listings import api  # noqa: F401 — fixture re-export
from .test_cache_search import explorer  # noqa: F401 — api depends on it
from .test_web import LAT, LNG, RENT_COLUMNS, _rent, world  # noqa: F401


def _add(world_dir, *ads: tuple) -> None:
    conn = sqlite3.connect(world_dir / "listings.db")
    conn.executemany(
        f"INSERT INTO listings ({RENT_COLUMNS}) VALUES ({','.join('?' * 18)})", ads)
    conn.commit()
    conn.close()


def _edit(world_dir, sql: str, *params) -> None:
    conn = sqlite3.connect(world_dir / "listings.db")
    conn.execute(sql, params)
    conn.commit()
    conn.close()


def _rents(lid: str = "rent-0") -> dict:
    return data.listing(lid)["rents"]


def _scope(found: dict, scope: str) -> dict:
    return next(s for s in found["summaries"] if s["scope"] == scope)


def _split(furnished: tuple = (0, None), unfurnished: tuple = (0, None)) -> dict:
    return {side: {"n": n, "median": median} for side, (n, median) in
            (("furnished", furnished), ("unfurnished", unfurnished))}


def test_a_rental_is_set_beside_the_rents_around_it(world):  # noqa: F811
    found = _rents()
    # The five other flats (710 to 750 €) fill the first circle. Neither the ad
    # itself nor the nightly let counts.
    assert _scope(found, "nearby") == {
        "scope": "nearby", "radius_m": 1000, "n": 5, "median": 730, "p25": 720, "p75": 740,
        "by_furnishing": _split()}
    assert _scope(found, "commune") == {
        "scope": "commune", "name": "Nancy", "n": 6, "median": 725, "p25": 712, "p75": 738,
        "by_furnishing": _split()}
    assert _scope(found, "department")["name"] == "54"
    assert _scope(found, "department")["n"] == 6
    assert found["surface_band"] == [36, 84]
    assert [r["id"] for r in found["nearby"]] == [f"rent-{i}" for i in range(1, 6)]
    first = found["nearby"][0]
    assert (first["price"], first["surface"], first["rooms"]) == (710, 60.0, 3)
    assert 20 < first["dist_m"] < 35


def test_the_circle_widens_until_it_holds_enough(world):  # noqa: F811
    # Five flats are ~1.3 km away, one more than that is not needed.
    found = _rents("rent-lonely")
    assert _scope(found, "nearby")["radius_m"] == 2000
    assert _scope(found, "nearby")["n"] == 6
    _edit(world, "DELETE FROM listings WHERE id IN ('rent-1', 'rent-2', 'rent-3', 'rent-4')")
    thin = _scope(_rents("rent-lonely"), "nearby")
    # Two rents are two landlords, not a market.
    assert thin == {"scope": "nearby", "radius_m": 5000, "n": 2,
                    "median": None, "p25": None, "p75": None, "by_furnishing": _split()}


@pytest.mark.parametrize("stored,said", [("1", True), ("0", False), ("NULL", None)])
def test_the_market_says_the_state_of_the_ad_and_of_each_rental(world, stored, said):  # noqa: F811
    _edit(world, f"UPDATE listings SET furnished = {stored} WHERE id = 'rent-0'")
    _edit(world, "UPDATE listings SET furnished = 1 WHERE id = 'rent-1'")
    _edit(world, "UPDATE listings SET furnished = 0 WHERE id = 'rent-2'")
    found = _rents()
    assert found["furnished"] is said
    # By `repr`: the 1 and 0 of the file are equal to true and false, and are not them.
    assert [repr(r["furnished"]) for r in found["nearby"]] == ["True", "False", "None", "None", "None"]


def test_furnished_and_unfurnished_rents_are_told_apart(world):  # noqa: F811
    # 710, 720 and 751 € furnished, 740 and 750 € unfurnished, 700 € unsaid.
    _edit(world, "UPDATE listings SET furnished = 1 WHERE id IN ('rent-1', 'rent-2', 'rent-3')")
    _edit(world, "UPDATE listings SET price = 751 WHERE id = 'rent-3'")
    _edit(world, "UPDATE listings SET furnished = 0 WHERE id IN ('rent-4', 'rent-5')")
    found = _rents()
    # Two rents are no market: their count, no median.
    for scope, n, median in (("nearby", 5, 740), ("commune", 6, 730), ("department", 6, 730)):
        one = _scope(found, scope)
        assert one["by_furnishing"] == _split((3, 720), (2, None))
        # The headline stays that of every rental.
        assert (one["n"], one["median"]) == (n, median)
    _edit(world, "UPDATE listings SET furnished = 0 WHERE id = 'rent-lonely'")
    assert _scope(_rents(), "commune")["by_furnishing"] == _split((3, 720), (3, 740))


def test_a_file_without_the_column_keeps_its_rents(world):  # noqa: F811
    """The site opens listings.db read-only: it may run before the migration."""
    duck.close()
    _edit(world, "ALTER TABLE listings DROP COLUMN furnished")
    found = _rents()
    assert found["furnished"] is None
    assert (_scope(found, "nearby")["n"], _scope(found, "nearby")["median"]) == (5, 730)
    assert _scope(found, "nearby")["by_furnishing"] == _split()
    assert {r["furnished"] for r in found["nearby"]} == {None}


def test_only_comparable_rentals_count(world):  # noqa: F811
    gone = int(time.time()) - 400 * 86400
    _add(world, _rent("studio", 400, 20.0), _rent("house", 900, 60.0, ptype="house"),
         _rent("old", 5, 60.0), _rent("long-gone", 700, 60.0), _rent("just-gone", 700, 60.0))
    _edit(world, "UPDATE listings SET removed_at = ? WHERE id = 'long-gone'", gone)
    _edit(world, "UPDATE listings SET removed_at = ? WHERE id = 'just-gone'", gone + 380 * 86400)
    found = _rents()
    assert _scope(found, "nearby")["n"] == 6
    shown = {r["id"]: r["removed_at"] for r in found["nearby"]}
    assert shown["just-gone"] == gone + 380 * 86400
    assert not {"studio", "house", "old", "long-gone"} & set(shown)


def test_the_commune_and_the_department_are_told_apart(world):  # noqa: F811
    _add(world, _rent("toul", 500, 60.0, offset=0.2), _rent("metz", 500, 60.0, offset=0.003))
    _edit(world, "UPDATE listings SET city = 'Toul' WHERE id = 'toul'")
    _edit(world, "UPDATE listings SET city = 'Nancy', department = '57' WHERE id = 'metz'")
    found = _rents()
    # « metz » is next door in another department: around, but in neither.
    assert (_scope(found, "nearby")["n"], _scope(found, "commune")["n"],
            _scope(found, "department")["n"]) == (6, 6, 7)


def test_an_ad_without_a_position_keeps_its_commune_and_department(world):  # noqa: F811
    _edit(world, "UPDATE listings SET lat = NULL WHERE id = 'rent-0'")
    found = _rents()
    assert [s["scope"] for s in found["summaries"]] == ["commune", "department"]
    assert _scope(found, "commune")["n"] == 6 and found["nearby"] == []


def test_an_ad_placed_nowhere_has_no_scale_but_its_circle(world):  # noqa: F811
    _edit(world, "UPDATE listings SET city = NULL, department = NULL WHERE id = 'rent-0'")
    assert [s["scope"] for s in _rents()["summaries"]] == ["nearby"]


def test_an_ad_without_surface_or_type_is_compared_with_every_home(world):  # noqa: F811
    _add(world, _rent("studio", 400, 20.0), _rent("garage", 60, 12.0, ptype="parking"))
    _edit(world, "UPDATE listings SET surface = NULL, property_type = NULL WHERE id = 'rent-0'")
    found = _rents()
    assert found["surface_band"] is None and found["reference"] is None
    shown = {r["id"] for r in found["nearby"]}
    assert "studio" in shown and not {"garage", "rent-holiday"} & shown


def test_a_parking_is_compared_with_parkings_whatever_their_rent_per_m2(world):  # noqa: F811
    _add(world, *(_rent(f"garage-{i}", 40 + i, 14.0, ptype="parking") for i in range(4)))
    found = _rents("garage-0")
    assert _scope(found, "nearby")["median"] == 42
    assert found["reference"] is None


def test_at_most_fifteen_rentals_are_listed(world):  # noqa: F811
    _add(world, *(_rent(f"more-{i}", 700, 60.0) for i in range(20)))
    found = _rents()
    assert len(found["nearby"]) == 15 and _scope(found, "nearby")["n"] == 25


@pytest.mark.parametrize("stored", ["0", "NULL"])
def test_the_reference_estimates_this_dwelling(world, monkeypatch, stored):  # noqa: F811
    asked = {}

    def estimate(**kw):
        asked.update(kw)
        return {"commune": "Nancy", "year": 2025, "premium": {"pct": 10.0},
                "estimate": {"surface": 60.0, "rent_monthly": 690, "low": 520, "high": 900}}

    monkeypatch.setattr(rents, "estimate", estimate)
    _edit(world, f"UPDATE listings SET furnished = {stored} WHERE id = 'rent-0'")
    assert _rents()["reference"] == {
        "commune": "Nancy", "year": 2025, "rent": 690, "low": 520, "high": 900,
        "furnished": False, "premium_pct": None}
    assert asked == {"insee": "54395", "city": "Nancy", "department": "54",
                     "property_type": "apartment", "rooms": 3, "surface": 60.0,
                     "furnished": False}


def test_a_furnished_ad_is_set_beside_a_furnished_estimate(world, monkeypatch):  # noqa: F811
    """Through the real `rents.estimate`, on a reference of 10 €/m²."""
    row = {"segment": "apartment_3", "rent_ppsqm": 10.0, "low_ppsqm": 8.0, "high_ppsqm": 12.0,
           "scope": "commune", "n_obs_commune": 500, "n_obs_maille": 500, "r2_adj": 0.8,
           "year": 2025, "code_commune": "54395", "commune": "Nancy", "n_arrondissements": None}
    monkeypatch.setattr(rents, "_available", lambda _con: True)
    monkeypatch.setattr(rents, "_row", lambda *_a: dict(row))
    plain = {"commune": "Nancy", "year": 2025, "rent": 600, "low": 480, "high": 720,
             "furnished": False, "premium_pct": None}
    assert _rents()["reference"] == plain
    _edit(world, "UPDATE listings SET furnished = 1 WHERE id = 'rent-0'")
    # Too few ads of either state here: the national premium.
    assert _rents()["reference"] == {**plain, "rent": 660, "low": None, "high": None,
                                     "furnished": True, "premium_pct": 10.0}


def test_a_rental_across_the_department_border_is_still_around(world):  # noqa: F811
    _edit(world, "DELETE FROM listings WHERE kind = 'for_rent' AND id <> 'rent-0'")
    _add(world, _rent("border", 700, 60.0, offset=0.027))  # ~3.4 km away
    _edit(world, "UPDATE listings SET department = '57' WHERE id = 'border'")
    found = _rents()
    assert [r["id"] for r in found["nearby"]] == ["border"]
    assert _scope(found, "department")["n"] == 0


def test_an_ad_gone_from_the_file_has_no_department(world):  # noqa: F811
    found = rent_market.around({"id": "ghost", "property_type": "apartment", "surface": 60.0,
                                "lat": LAT, "lng": LNG})
    assert [s["scope"] for s in found["summaries"]] == ["nearby"]


@pytest.mark.parametrize("change", ["property_type = 'parking'", "surface = NULL"])
def test_the_reference_is_asked_only_for_a_home_of_known_surface(world, monkeypatch, change):  # noqa: F811
    monkeypatch.setattr(rents, "estimate", lambda **_kw: pytest.fail("asked"))
    _edit(world, f"UPDATE listings SET {change} WHERE id = 'rent-0'")
    assert _rents()["reference"] is None


@pytest.mark.parametrize("answer", [{"error": "commune inconnue"}, RuntimeError("no file")])
def test_no_reference_is_no_error(world, monkeypatch, caplog, answer):  # noqa: F811
    def estimate(**_kw):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(rents, "estimate", estimate)
    found = rent_market.around({"id": "rent-0", "property_type": "house", "surface": 60.0,
                                "lat": LAT, "lng": LNG, "city": "Nancy"})
    assert found["reference"] is None and found["summaries"]
    assert [r.getMessage() for r in caplog.records if r.name == "arpent.rent_market"] == (
        ["rents reference failed: RuntimeError: no file"] if isinstance(answer, Exception) else [])


def test_the_api_serves_rents_and_sales_for_a_rental_and_no_rents_for_a_sale(api):  # noqa: F811
    rental = api.get("/api/v1/listings/rent-0").json()
    assert rental["sales"] and rental["cells"]
    assert rental["rents"]["summaries"][0]["median"] == 730
    assert rental["rents"]["summaries"][0]["by_furnishing"] == _split()
    assert api.get("/api/v1/listings/seaview").json()["rents"] is None
