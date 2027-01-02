"""« Votre ville est-elle suivie ? » (arpent/coverage.py) and its two routes.

The world: DVF sales in Nancy (one postcode), two towns named
« Saint-Denis », Lyon by arrondissement and a town with two
postcodes; the ads and the readings are each test's own.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing

import duckdb
import pytest
from fastapi.testclient import TestClient

from arpent import coverage, duck, freshness, insee, opendata, store
from arpent.api import main
from arpent.api.routers import listings as routes

NOW = 1_800_000_000
DAY, HOUR = 86400, 3600
NANCY, ANNECY = "54395", "74010"
SALES = [  # code, name, postcode, sales
    (NANCY, "Nancy", "54000", 40),
    (ANNECY, "Annecy", "74000", 10),
    (ANNECY, "Annecy", "74940", 5),
    ("93066", "Saint-Denis", "93200", 3),
    ("97411", "Saint-Denis", "97400", 2),
    ("69383", "Lyon 3e Arrondissement", "69003", 7),
    ("69387", "Lyon 7e Arrondissement", "69007", 6),
]


@pytest.fixture
def world(tmp_path, monkeypatch):
    dvf, ads = tmp_path / "dvf.duckdb", tmp_path / "listings.db"
    con = duckdb.connect(str(dvf))
    con.execute("CREATE TABLE dvf (code_postal VARCHAR, code_commune VARCHAR, nom_commune VARCHAR, "
                "latitude DOUBLE, longitude DOUBLE)")
    con.execute("CREATE TABLE dvf_h3 (res INTEGER, code_commune VARCHAR, commune VARCHAR, n BIGINT)")
    for code, name, postcode, n in SALES:
        con.execute("INSERT INTO dvf VALUES (?, ?, ?, 48.0, 6.0)", [postcode, code, name])
        # Every cell exists at several resolutions: only one may be counted.
        con.execute("INSERT INTO dvf_h3 VALUES (8, ?, ?, ?), (7, ?, ?, ?)", [code, name, n] * 2)
    # Every DVF file dates its sales; the dates do not matter here.
    con.execute("ALTER TABLE dvf ADD COLUMN date_mutation DATE")
    # And every cell of the grid has its id.
    con.execute("ALTER TABLE dvf_h3 ADD COLUMN cell UBIGINT DEFAULT 1")
    con.close()
    with store._connect(ads):
        pass
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", ads)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(store, "_DEFAULT_PATH", ads)
    monkeypatch.setattr(duck, "_con", None)
    monkeypatch.setattr(duck, "_columns_seen", {})
    monkeypatch.setattr(insee, "_cached", (None, None))
    yield ads
    duck.close()


def ad(path, lid, *, code=NANCY, city="Nancy", kind="for_sale", site="leboncoin", first=0.0,
       last=0.0, posted=None, removed=False, price=100_000, surface=50.0):
    """An ad first and last seen that many days ago."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO listings (id, site, kind, price, surface, title, url, city, insee_code, "
            "first_seen_at, last_seen_at, posted_at, removed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (lid, site, kind, price, surface, lid, f"https://x/{lid}", city, code,
             NOW - int(first * DAY), NOW - int(last * DAY),
             None if posted is None else NOW - int(posted * DAY),
             NOW - int(last * DAY) if removed else None))


def read(path, area_kind, value, *, site="leboncoin", days=0.0, complete=True, kind="for_sale", scope="{}",
         query="", total=40, scanned=40):
    store.sweep_record(site=site, kind=kind, area_kind=area_kind, area_value=value,
                       scope=scope, query=query, total=total, scanned=scanned, complete=complete,
                       source="search", swept_at=NOW - days * DAY, path=path)


def nancy(kind="for_sale"):
    return coverage.of(coverage.by_code(NANCY), kind, NOW)


def test_a_town_nobody_reads(world):
    out = nancy()
    assert out == {
        "name": "Nancy", "kind": "for_sale", "status": "none", "missing": ["full_read", "fresh"],
        "ads": 0, "new_ads": 0, "sources": [], "read_at": None, "full_read": None,
        "delay_hours": None, "comparables": 40, "caveats": [coverage.CAVEAT]}


def test_followed_takes_a_whole_reading_and_a_fresh_one(world):
    read(world, "department", "54", days=30, total=1200, scanned=1196)
    ad(world, "a", first=30, last=2)
    out = nancy()
    assert (out["status"], out["missing"]) == ("followed", [])
    assert out["read_at"] == NOW - 2 * DAY
    assert out["full_read"] == {"at": NOW - 30 * DAY, "area": "department", "area_value": "54",
                                "read": 1196, "announced": 1200}


@pytest.mark.parametrize("full,last,status,missing", [
    (30.01, 0, "partial", ["full_read"]),
    (10, 2.0002, "partial", ["fresh"]),  # seventeen seconds too old
    (31, 3, "partial", ["full_read", "fresh"]),
])
def test_what_a_partial_lacks(world, full, last, status, missing):
    read(world, "zipcode", "54000", days=full)
    ad(world, "a", first=40, last=last)
    out = nancy()
    assert (out["status"], out["missing"]) == (status, missing)
    assert out["full_read"]["area"] == "zipcode"  # said, however old


def test_ads_gone_and_old_readings_follow_nothing(world):
    ad(world, "gone", first=90, last=31, removed=True)
    assert nancy()["status"] == "none" and nancy()["read_at"] == NOW - 31 * DAY
    ad(world, "gone-lately", first=90, last=30, removed=True)
    assert nancy()["status"] == "partial" and nancy()["ads"] == 0


def test_one_ad_still_listed_is_enough_to_know_the_town(world):
    ad(world, "alone", first=90, last=31)
    out = nancy()
    assert (out["status"], out["ads"]) == ("partial", 1)


def test_an_empty_reading_counts(world):
    """A village without an ad is followed all the same when it was read."""
    read(world, "city", "nancy", total=0, scanned=0)
    out = nancy()
    assert (out["status"], out["ads"], out["read_at"]) == ("followed", 0, NOW)


def test_the_newest_whole_reading_is_the_one_told(world):
    read(world, "department", "54", days=20)
    read(world, "city", "nancy", days=5, total=57, scanned=57)
    read(world, "zipcode", "54000", days=1, complete=False, scanned=35, total=57)
    out = nancy()
    assert out["full_read"]["at"] == NOW - 5 * DAY and out["full_read"]["announced"] == 57
    assert out["read_at"] == NOW - DAY


def test_the_daily_page_of_an_alert_does_not_undo_the_proof(world):
    read(world, "city", "nancy", days=5, total=57, scanned=57)
    read(world, "city", "nancy", days=0, total=60, scanned=35, complete=False)
    out = nancy()
    assert out["status"] == "followed" and out["read_at"] == NOW
    assert out["full_read"] == {"at": NOW - 5 * DAY, "area": "city", "area_value": "nancy",
                                "read": 57, "announced": 57}


def test_the_first_page_of_a_department_is_no_reading_of_the_town(world):
    read(world, "department", "54", days=5)
    read(world, "department", "54", days=0, complete=False)
    out = nancy()
    assert out["read_at"] == out["full_read"]["at"] == NOW - 5 * DAY
    assert out["missing"] == ["fresh"]


def test_a_file_not_migrated_yet(world):
    """The site opens it read-only: the columns come when another program does."""
    read(world, "city", "nancy")
    with closing(sqlite3.connect(world)) as conn, conn:
        for column in ("full_at", "full_total", "full_scanned"):
            conn.execute(f"ALTER TABLE area_sweeps DROP COLUMN {column}")
    out = nancy()
    assert (out["status"], out["read_at"], out["full_read"]) == ("partial", NOW, None)


@pytest.mark.parametrize("reading", [
    {"scope": '{"price_max": 200000.0}'},  # a filter leaves ads out
    {"query": "balcon"},
    {"kind": "for_rent"},
    {"site": "seloger"},
])
def test_a_narrower_reading_proves_nothing(world, reading):
    read(world, "city", "nancy", **reading)
    assert nancy()["read_at"] is None


def test_nor_does_one_that_may_have_missed_the_town(world):
    read(world, "department", "54", complete=False)  # its first page
    read(world, "department", "57")
    read(world, "zipcode", "54100")
    read(world, "city", "metz")
    read(world, "near", "48.69,6.18,20000")
    assert nancy()["read_at"] is None


def test_one_postcode_of_two_is_not_the_town(world):
    annecy = coverage.by_code(ANNECY)
    read(world, "zipcode", "74000")
    assert coverage.of(annecy, "for_sale", NOW)["read_at"] is None
    read(world, "city", "annecy")
    assert coverage.of(annecy, "for_sale", NOW)["status"] == "followed"


def test_a_name_two_towns_bear(world):
    """« Saint-Denis » may have read the other one; a department cannot."""
    read(world, "city", "saint-denis")
    assert coverage.of(coverage.by_code("93066"), "for_sale", NOW)["read_at"] is None
    assert coverage.of(coverage.by_name("Saint-Denis"), "for_sale", NOW)["read_at"] is None
    read(world, "department", "93")
    assert coverage.of(coverage.by_code("93066"), "for_sale", NOW)["status"] == "followed"
    assert coverage.of(coverage.by_name("Saint-Denis"), "for_sale", NOW)["read_at"] is None


def test_lyon_is_one_town_of_several_codes(world):
    read(world, "city", "lyon")
    ad(world, "l3", code="69383", city="Lyon")
    ad(world, "l7", code="69387", city="Lyon")
    whole = coverage.of(coverage.by_name("Lyon"), "for_sale", NOW)
    assert (whole["status"], whole["ads"], whole["comparables"]) == ("followed", 2, 13)
    third = coverage.of(coverage.by_code("69383"), "for_sale", NOW)
    assert (third["name"], third["status"], third["ads"], third["comparables"]) == (
        "Lyon 3e Arrondissement", "followed", 1, 7)


def test_ads_by_site_and_of_the_week(world):
    ad(world, "a", first=7, last=1)
    ad(world, "b", first=7.01, last=0.5)
    ad(world, "c", first=1, last=1, removed=True)
    ad(world, "d", site="seloger", first=0)
    ad(world, "e", site="bienici", first=10)
    ad(world, "rent", kind="for_rent")
    ad(world, "away", code=ANNECY, city="Annecy")
    out = nancy()
    assert (out["ads"], out["new_ads"], out["read_at"]) == (4, 2, NOW)
    assert out["sources"] == [
        {"site": "leboncoin", "label": "Leboncoin", "ads": 2},
        {"site": "bienici", "label": "bienici", "ads": 1},
        {"site": "seloger", "label": "SeLoger", "ads": 1}]


def test_a_site_whose_ads_are_all_gone_is_not_a_source(world):
    ad(world, "gone", site="seloger", last=1, removed=True)
    assert nancy()["sources"] == []


def test_rents_compare_with_a_year_of_rents(world):
    ad(world, "now", kind="for_rent", price=700)
    ad(world, "let", kind="for_rent", price=700, first=370, last=365, removed=True)
    ad(world, "old", kind="for_rent", price=700, first=370, last=365.01, removed=True)
    ad(world, "unpriced", kind="for_rent", price=0)
    ad(world, "no-surface", kind="for_rent", price=700, surface=None)
    out = nancy("for_rent")
    assert (out["kind"], out["ads"], out["comparables"]) == ("for_rent", 3, 2)


def test_how_long_an_ad_takes_to_be_seen(world):
    for i, hours in enumerate((2, 4, 6, 30)):
        ad(world, f"p{i}", first=10 - hours / 24, posted=10)
    assert nancy()["delay_hours"] is None  # four ads: chance
    # Seen before its publication date (a clock): no delay, not a negative one.
    ad(world, "p4", first=10, posted=9)
    assert nancy()["delay_hours"] == 4.0
    ad(world, "older", first=1, posted=30.01)
    ad(world, "elsewhere", first=1, posted=20, code=ANNECY, city="Annecy")
    ad(world, "undated", first=1)
    assert nancy()["delay_hours"] == 4.0
    ad(world, "oldest", first=1, posted=30)
    assert nancy()["delay_hours"] == 5.0


def test_the_delay_is_given_to_a_tenth_of_an_hour(world):
    for i in range(5):
        ad(world, f"p{i}", first=10 - 4500.5 / 86400, posted=10)  # 1.2503 h
    assert nancy()["delay_hours"] == 1.3


def test_a_file_without_publication_dates(world, monkeypatch):
    for i in range(5):
        ad(world, f"p{i}", first=1, posted=2)
    monkeypatch.setattr(coverage, "has_listing_column", lambda column: column != "posted_at")
    assert nancy()["delay_hours"] is None


def test_a_town_dvf_does_not_know(world):
    """Alsace-Moselle: no sale, so neither code nor postcode, but its ads and its name."""
    ad(world, "s", code="67482", city="Strasbourg", last=1)
    read(world, "city", "strasbourg", days=3)
    for commune in (coverage.by_name("strasbourg"), coverage.by_code("67482")):
        out = coverage.of(commune, "for_sale", NOW)
        assert (out["status"], out["ads"], out["comparables"]) == ("followed", 1, 0)
    assert coverage.by_code("67482").name == "Strasbourg"
    assert coverage.by_code("57001").name == "57001"


def test_without_dvf_names_the_town_is_still_answered(world, monkeypatch):
    monkeypatch.setattr(insee, "index", lambda: None)
    read(world, "department", "54")
    read(world, "zipcode", "54000")
    assert coverage.of(coverage.by_code(NANCY), "for_sale", NOW)["status"] == "followed"
    assert coverage.of(coverage.by_name("Nancy"), "for_sale", NOW)["status"] == "none"


def test_it_reads_what_a_search_records(world):
    """The rows of `freshness.record`, not ones made up here."""
    from arpent.filters import SearchFilters
    from arpent.schemas import SearchResult

    req = freshness.request_of("leboncoin", None, SearchFilters(kind="for_sale", city="Nancy"), 1, 35)
    freshness.record(req, SearchResult(site="leboncoin", query={}, total=0, page=1, listings=[]))
    out = coverage.of(coverage.by_code(NANCY))
    assert out["status"] == "followed" and time.time() - out["read_at"] < 60


# --------------------------------------------------------------- routes

@pytest.fixture
def api(world):
    with TestClient(main.create_app(require_auth=False)) as client:
        yield client


def test_routes_by_name_and_by_code(api, world, monkeypatch):
    monkeypatch.setattr(routes.brd_secrets, "search_ready", lambda: False)
    ad(world, "a", kind="for_rent", price=700)
    by_name = api.get("/api/v1/listings/coverage", params={"city": "nancy", "kind": "for_rent"})
    by_code = api.get(f"/api/v1/map/coverage/{NANCY}", params={"kind": "for_rent"})
    assert by_name.status_code == by_code.status_code == 200
    assert by_name.json()["name"] == "nancy" and by_code.json()["name"] == "Nancy"
    assert {**by_name.json(), "name": "Nancy"} == by_code.json()
    assert by_code.json()["ads"] == 1 and by_code.json()["daily_reading"] is False
    assert api.get(f"/api/v1/map/coverage/{NANCY}").json()["kind"] == "for_sale"
    assert api.get("/api/v1/listings/coverage", params={"city": "nancy"}).json()["ads"] == 0


@pytest.mark.parametrize("ready,ceiling,per_user,daily", [
    (True, "0.10", "20", True), (False, "0.10", "20", False), (True, "0", "20", False),
    (True, "abc", "20", False), (True, "0.10", "0", False), (True, "0.10", "1", True),
])
def test_daily_reading_is_promised_only_when_it_runs(api, monkeypatch, ready, ceiling, per_user, daily):
    monkeypatch.setattr(routes.brd_secrets, "search_ready", lambda: ready)
    monkeypatch.setenv("ARPENT_PRICE_WATCH_USD_PER_DAY", ceiling)
    monkeypatch.setenv("ARPENT_PRICE_WATCH_PER_USER", per_user)
    assert api.get(f"/api/v1/map/coverage/{NANCY}").json()["daily_reading"] is daily


def test_no_database_is_said(api, monkeypatch):
    monkeypatch.setattr(coverage, "query", lambda *a: (_ for _ in ()).throw(duckdb.IOException("x")))
    for url in (f"/api/v1/map/coverage/{NANCY}", "/api/v1/listings/coverage?city=Nancy"):
        assert api.get(url).status_code == 503
