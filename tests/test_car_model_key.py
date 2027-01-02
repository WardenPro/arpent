"""One key for a car's (brand, model): `hedonic.model_key`.

The price model groups in Python; the site's ranking, cockpit and filters read
the same ads through SQL. Whatever spelling an ad carries, both must put it in
the same group."""
from __future__ import annotations

import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing

import duckdb
import pytest
from hypothesis import HealthCheck, example, given, settings, strategies as st

from arpent import duck, filters, freshness, hedonic, store
from arpent.hedonic import car_fold
from arpent.schemas import Listing
from arpent.text import fold
from arpent.web import data

from .conftest import require_h3
from .hypothesis_profiles import examples

_LABELS = ("brand", "model", "fuel", "gearbox", "vehicle_type")

# `write` empties the table first, so one database serves every example.
_PROPERTY = settings(max_examples=examples(50),
                     suppress_health_check=[HealthCheck.function_scoped_fixture])


@pytest.fixture
def ads(tmp_path, monkeypatch) -> Iterator:
    """An empty listings.db read through the site's connection, cars on."""
    require_h3()
    dvf, listings = tmp_path / "dvf.duckdb", tmp_path / "listings.db"
    duckdb.connect(str(dvf)).close()
    monkeypatch.setenv("ARPENT_CARS", "1")
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    with closing(sqlite3.connect(listings)) as conn:
        conn.executescript(store._SCHEMA)
    duck.connect()  # opened here: not part of the first example's time

    def write(cars: list[tuple]) -> list[dict]:
        """One ad per tuple: brand, model, then fuel, gearbox and vehicle type."""
        now = int(time.time())
        rows = [{"id": f"c{i}", "price": 5000 + i, "year": 2018, "mileage_km": 60_000,
                 **dict.fromkeys(_LABELS), **dict(zip(_LABELS, car, strict=False))}
                for i, car in enumerate(cars)]
        # Closed after each write: a connection left open beside the site's reads is
        # the two SQLite libraries on one file (arpent/dblock.py).
        with closing(sqlite3.connect(listings)) as conn, conn:
            conn.execute("PRAGMA synchronous=OFF")  # a throwaway file, written at every example
            conn.execute("DELETE FROM listings")
            duck._spellings_kept.clear()
            conn.executemany(
                f"INSERT INTO listings (id, site, kind, {', '.join(_LABELS)}, price, year,"
                " mileage_km, lat, lng, url, first_seen_at, last_seen_at) VALUES"
                f" (:id, 'leboncoin', 'car', {', '.join(':' + c for c in _LABELS)},"
                f" :price, :year, :mileage_km, 48.7, 6.2, :id, {now}, {now})", rows)
        return rows

    yield write  # the site's connection is closed by conftest


# What makes Python and SQL disagree about two strings: every kind of space,
# hyphen and apostrophe, ligatures, full width, ß, the Turkish i, loose accents.
_TRICKY = ("aAbBeEfiIs -'’.,_%é É\u0301\u0327çÇœŒæﬁﬂßẞıİǅΣςＡａ１½²™①ﬀ"
           "\t\n\r\x0b\x0c\x1c\x1f\x85\xa0\u1680\u2002\u2007\u2009\u200b\u2028\u202f\u205f\u3000"
           "\ufeff\u2010\u2011\u2013\u2212")
_ANY = st.characters(exclude_categories=("Cs",), exclude_characters="\x00")
_WORD = st.text(st.sampled_from(_TRICKY) | _ANY, max_size=8)


@st.composite
def _spelled(draw, word: str) -> str:
    """The same word, as another ad could write it."""
    space = draw(st.sampled_from([" ", "  ", "\xa0", "\u202f", "\t", "\u3000"]))
    edge = draw(st.sampled_from(["", " ", "\xa0"]))
    case = draw(st.sampled_from([str, str.upper, str.lower, str.title]))
    return edge + case(word).replace(" ", space) + draw(st.sampled_from(["", " ", "\xa0"]))


@st.composite
def _fleets(draw) -> list[tuple]:
    """A few cars, most of them spellings of the same two brands and models."""
    names = [(draw(_WORD), draw(_WORD)) for _ in range(2)]
    labels = [draw(_WORD) for _ in range(2)]
    label = st.none() | st.sampled_from(labels).flatmap(_spelled)
    cars = []
    for _ in range(draw(st.integers(1, 6))):
        brand, model = draw(st.sampled_from(names))
        cars.append((draw(_spelled(brand)), draw(st.none() | _spelled(model)),
                     draw(label), draw(label), draw(label)))
    return cars


_SPLIT = [
    [("Land Rover", "Defender"), ("Land  Rover", "Defender")],
    [("Land Rover", "Range Rover"), ("Land Rover", "Range\xa0Rover")],
    [("Peugeot", "208"), ("Peugeot ", "208")],
    [("Mercedes-Benz", "Classe A"), ("Mercedes\u2011Benz", "Classe A")],
]
# Fuel, gearbox and vehicle type, each written two ways.
_LABELLED = [("Peugeot", "208", "Hybride rechargeable", "Boîte manuelle", "4x4 SUV"),
             ("Peugeot", "208", "Hybride\xa0 rechargeable", "Boîte\u202fmanuelle", "４ｘ４  SUV")]


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[1])
@example(cars=_SPLIT[2])
@example(cars=_SPLIT[3])
def test_the_cockpit_groups_cars_as_the_price_model_does(ads, cars):
    rows = ads(cars)
    summary = data.car_summary((5.0, 48.0, 7.0, 49.0))

    expected = Counter(hedonic.model_key(r) for r in rows if r["brand"] is not None)
    assert Counter({hedonic.model_key(m): m["n"] for m in summary["models"]}) == expected
    assert len(summary["models"]) == len(expected)
    assert summary["cars"]["brands"] == len({brand for brand, _ in expected})


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[1])
@example(cars=_SPLIT[2])
@example(cars=_SPLIT[3])
def test_the_ranking_reads_the_cars_of_the_same_key(ads, cars):
    rows = ads(cars)
    brand, model = hedonic.model_key(rows[0])

    pool = data.car_pool([brand] if brand else [])
    assert {c["id"] for c in pool} == {
        r["id"] for r in rows if brand and hedonic.model_key(r)[0] == brand}

    comparables = data.comparable_cars(rows[0])
    assert {c["id"] for c in comparables} == {
        r["id"] for r in rows[1:]
        if brand and hedonic.model_key(r)[0] == brand
        and (not model or hedonic.model_key(r)[1] == model)}


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[1])
@example(cars=_SPLIT[2])
@example(cars=_SPLIT[3])
@example(cars=_LABELLED)
def test_the_car_filters_read_as_the_search_does(ads, cars):
    """The cockpit's rows are clicked to filter on their spelling: every car
    counted in one must come back."""
    rows = ads(cars)
    for key in _LABELS:
        wanted = rows[0][key]
        if not wanted:
            continue
        folded = car_fold if key in ("brand", "model") else fold
        stem = 4 if key == "gearbox" else None  # the search's rule (`filters.py`)
        sql, params = data.filter_sql({key: wanted}, kind="car")
        found = duck.query(f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}",
                           tuple(params))
        assert {c["id"] for c in found} == {
            r["id"] for r in rows
            if r[key] is not None and folded(wanted)[:stem] in folded(r[key])}


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[2])
@example(cars=_SPLIT[3])
@example(cars=[("Audi", "e_tron"), ("Audi", "e-tron"), ("Audi", "eXtron")])
@example(cars=[("Fiat", "500 %"), ("Fiat", "500"), ("Fiat", "Panda", "a_b%")])
@example(cars=[("Fiat", "500", "%"), ("Fiat", "500", "Diesel")])
def test_the_sqlite_cohort_reads_the_cars_of_the_same_key(ads, cars):
    """The price model's cohort: the brand's key, then the model and the fuel asked
    for as words to find, `%` and `_` included."""
    rows = ads(cars)
    brand, model, fuel = (rows[0][key] for key in ("brand", "model", "fuel"))

    def same_brand(row: dict) -> bool:
        return hedonic.model_key(row)[0] == car_fold(brand)

    for asked in ({}, {"model": model}, {"fuel": fuel}):
        cohort = store.query_cohort_cars(brand=brand, path=duck.LISTINGS_DB, **asked)
        assert {c["id"] for c in cohort} == {
            r["id"] for r in rows if same_brand(r)
            and (not asked.get("model") or car_fold(model) in car_fold(r["model"]))
            and (not asked.get("fuel") or fold(fuel) in fold(r["fuel"]))}


@pytest.mark.parametrize("found", ["no file", "empty file", "no listings table"])
def test_a_cache_that_holds_nothing_yet_fails_as_it_did(ads, tmp_path, monkeypatch, found):
    """A machine that never searched: the spellings add no error of their own, and
    DuckDB's query says what it always said."""
    missing = tmp_path / "none.db"
    if found != "no file":
        with closing(sqlite3.connect(missing)) as conn, conn:
            if found == "no listings table":
                conn.execute("CREATE TABLE other (x)")
    duck.close()
    monkeypatch.setattr(duck, "LISTINGS_DB", missing)
    car = {"id": "x", "brand": "Peugeot", "model": "208", "year": 2018,
           "mileage_km": 60_000, "price": 5000}

    data.filter_sql({"brand": "peugeot", "fuel": "diesel"}, kind="car")
    assert data.score_cars_batch([car]) == {}
    for read in (lambda: data.car_pool(["peugeot"]), lambda: data.comparable_cars(car),
                 lambda: data.car_summary((5.0, 48.0, 7.0, 49.0))):
        with pytest.raises(duckdb.Error):
            read()
    assert missing.exists() == (found != "no file")


# The properties above hold both sides to one function: these say what it answers.
_DASHED = ["Mercedes-Benz", "Mercedes\u2011Benz", "Mercedes\u2013Benz", "Mercedes\u2212Benz"]


@pytest.mark.parametrize("dash", "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d")
def test_every_dash_is_a_hyphen(dash):
    row = {"brand": f"Mercedes{dash}Benz", "model": f"e{dash}tron"}
    assert hedonic.model_key(row) == ("mercedes-benz", "e-tron")


def test_a_brand_typed_with_any_dash_is_one_brand_everywhere(ads):
    rows = ads([(brand, "Classe A") for brand in _DASHED]
               + [("Mercedes-Benz", "e\u2011tron")])
    every = {r["id"] for r in rows}

    summary = data.car_summary((5.0, 48.0, 7.0, 49.0))
    assert summary["cars"]["brands"] == 1
    assert sorted(m["n"] for m in summary["models"]) == [1, 4]
    for brand in ("mercedes-benz", "Mercedes\u2013Benz"):
        cohort = store.query_cohort_cars(brand=brand, path=duck.LISTINGS_DB)
        assert {c["id"] for c in cohort} == every
        sql, params = data.filter_sql({"brand": brand}, kind="car")
        found = duck.query(f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}", tuple(params))
        assert {c["id"] for c in found} == every
    assert {c["id"] for c in data.car_pool(["mercedes-benz"])} == every
    assert {c["id"] for c in data.comparable_cars(rows[0])} == {"c1", "c2", "c3"}
    cohort = store.query_cohort_cars(brand="Mercedes-Benz", model="e-tron", path=duck.LISTINGS_DB)
    assert [c["id"] for c in cohort] == ["c4"]


def test_a_file_that_cannot_answer_for_another_reason_is_an_error(ads, tmp_path, monkeypatch):
    """Only « nothing there yet » is silent: a table without the columns is not."""
    broken = tmp_path / "broken.db"
    with closing(sqlite3.connect(broken)) as conn, conn:
        conn.execute("CREATE TABLE listings (id TEXT)")
    monkeypatch.setattr(duck, "LISTINGS_DB", broken)

    with pytest.raises(sqlite3.OperationalError):
        data.filter_sql({"brand": "peugeot"}, kind="car")


@pytest.mark.parametrize("unseen", "\u00ad\u200b\u200c\u200d\u2060\ufeff\u200e")
def test_what_pasted_text_carries_unseen_is_not_part_of_a_key(ads, unseen):
    """A soft hyphen or a zero-width space shows nothing: « Peu­geot » is Peugeot."""
    rows = ads([("Peugeot", "208"), (f"Peu{unseen}geot{unseen}", f"2{unseen}08"),
                (f"{unseen} Peugeot", f"208 {unseen}")])

    assert {hedonic.model_key(r) for r in rows} == {("peugeot", "208")}
    assert [m["n"] for m in data.car_summary((5.0, 48.0, 7.0, 49.0))["models"]] == [3]
    assert hedonic.model_key({"brand": f"Land {unseen} Rover"})[0] == "land rover"


def _found(rows: list[dict], asked: dict, monkeypatch) -> dict[str, set]:
    """The cars each reader of `asked` returns: the site, the live search's matcher
    and the search answered from the store."""
    sql, params = data.filter_sql(asked, kind="car")
    site = duck.query(f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}", tuple(params))
    sought = filters.SearchFilters(kind="car", department="54", **asked)
    ads_ = [Listing(site="leboncoin", id=r["id"], url=r["id"], title="",
                    attributes={label: r[key] for key, label in
                                (("brand", "Marque"), ("model", "Modèle"),
                                 ("gearbox", "Boîte de vitesse"), ("fuel", "Énergie"),
                                 ("vehicle_type", "Type de véhicule")) if r[key]})
            for r in rows]
    monkeypatch.setattr(store, "_DEFAULT_PATH", duck.LISTINGS_DB)
    request = freshness.request_of("leboncoin", None, sought, 1, 100)
    return {"site": {c["id"] for c in site},
            "search": {a.id for a in ads_ if filters.matches(a, sought)},
            "stored": {c["id"] for c in freshness.stored(request, 0)[1]}}


def _in_nancy(cars: list[dict]) -> None:
    with closing(sqlite3.connect(duck.LISTINGS_DB)) as conn, conn:
        conn.execute("UPDATE listings SET department = '54'")


@pytest.mark.parametrize("asked", [
    {"brand": "Mercedes-Benz"}, {"brand": "mercedes\u2011benz"},
    {"model": "e-tron"}, {"model": "E\u2013TRON"},
])
def test_the_site_the_search_and_the_store_read_a_dash_alike(ads, monkeypatch, asked):
    rows = ads([(brand, model) for brand in _DASHED[:2] for model in ("e-tron", "e\u2212tron")])
    _in_nancy(rows)

    every = {r["id"] for r in rows}
    assert _found(rows, asked, monkeypatch) == dict.fromkeys(("site", "search", "stored"), every)


def test_a_sweep_of_a_brand_covers_it_typed_with_another_dash():
    def scope(**asked):
        return freshness.scope_of(filters.SearchFilters(kind="car", **asked))

    assert scope(brand="Mercedes\u2011Benz", model="e\u2013tron") == scope(
        brand="Mercedes-Benz", model="e-tron")


# What someone types, beside what leboncoin writes: the search compares the first
# four letters (« manu » is « manuelle », « auto » is « automatique »).
@pytest.mark.parametrize("asked, found", [
    ("manuelle", "c0"), ("manu", "c0"), ("Manual", "c0"),
    ("automatique", "c1"), ("automatic", "c1"), ("Automatisée", "c1"),
])
def test_the_site_the_search_and_the_store_read_a_gearbox_alike(ads, monkeypatch, asked, found):
    rows = ads([("Peugeot", "208", None, "Manuelle"), ("Peugeot", "208", None, "Automatique"),
                ("Peugeot", "208")])
    _in_nancy(rows)

    assert _found(rows, {"gearbox": asked}, monkeypatch) == dict.fromkeys(
        ("site", "search", "stored"), {found})


def _insert(lid: str, brand: str, path=None) -> None:
    """A car written behind the site's back, as the indexer does."""
    now = int(time.time())
    with closing(sqlite3.connect(path or duck.LISTINGS_DB)) as conn, conn:
        conn.execute(
            "INSERT INTO listings (id, site, kind, brand, url, first_seen_at, last_seen_at)"
            " VALUES (?, 'leboncoin', 'car', ?, ?, ?, ?)", (lid, brand, lid, now, now))


def _peugeots() -> set:
    sql, params = data.filter_sql({"brand": "peugeot"}, kind="car")
    return {c["id"] for c in duck.query(
        f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}", tuple(params))}


def test_a_new_spelling_is_seen_once_the_kept_ones_are_old(ads, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(duck, "_clock", lambda: clock[0])
    ads([("Peugeot", "208")])
    assert _peugeots() == {"c0"}

    _insert("known", "Peugeot")  # a spelling already read: seen at once
    _insert("new", "PEUGEOT ")
    clock[0] += duck.SPELLINGS_TTL_S - 1
    assert _peugeots() == {"c0", "known"}
    clock[0] += 1
    assert _peugeots() == {"c0", "known", "new"}


def test_an_empty_cache_is_read_again_at_once(ads):
    """The first search of a machine fills it: the page that follows shows the cars."""
    ads([])
    assert _peugeots() == set()

    _insert("first", "Peugeot")

    assert _peugeots() == {"first"}


def test_each_file_has_its_own_spellings(ads, tmp_path, monkeypatch):
    ads([("Peugeot", "208")])
    assert _peugeots() == {"c0"}
    other = tmp_path / "other.db"
    with closing(sqlite3.connect(other)) as conn, conn:
        conn.executescript(store._SCHEMA)
    _insert("there", "PEUGEOT", other)
    duck.close()
    monkeypatch.setattr(duck, "LISTINGS_DB", other)

    assert _peugeots() == {"there"}


def test_requests_that_arrive_together_read_the_spellings_once(ads, monkeypatch):
    ads([("Peugeot", "208")])
    reads, inside, release = [], threading.Event(), threading.Event()
    real = duck.reading

    def slow(path):
        reads.append(path)
        inside.set()
        assert release.wait(10)
        return real(path)

    monkeypatch.setattr(duck, "reading", slow)
    first, second = (threading.Thread(target=duck.spellings, args=("brand",)) for _ in range(2))
    first.start()
    assert inside.wait(10)
    second.start()
    second.join(0.5)  # it waits for the first one's read
    release.set()
    first.join(10)
    second.join(10)

    assert len(reads) == 1


def test_a_column_no_car_fills_is_kept_too(ads, monkeypatch):
    """Else each request would read every car again to find nothing."""
    ads([("Peugeot", "208")])
    reads = []
    real = duck.reading
    monkeypatch.setattr(duck, "reading", lambda path: reads.append(path) or real(path))

    assert duck.spellings("vehicle_type") == duck.spellings("vehicle_type") == [{}]
    assert len(reads) == 1


# A part of the label, as someone types it: « mercedes » is « Mercedes-Benz ».
@pytest.mark.parametrize("asked, found", [
    ({"brand": "mercedes"}, {"c0"}),
    ({"brand": "Benz"}, {"c0"}),
    ({"fuel": "hybride"}, {"c0", "c1"}),
    ({"fuel": "essence"}, {"c1"}),
    ({"vehicle_type": "suv"}, {"c0"}),
    ({"brand": "%"}, set()),          # a letter of what is asked, not a joker
    ({"fuel": "_"}, set()),
    ({"brand": " "}, {"c0", "c1"}),   # nothing to look for: any ad that says it
    ({"fuel": "\xa0"}, {"c0", "c1"}),
    ({"vehicle_type": " "}, {"c0", "c1"}),
])
def test_the_store_finds_a_part_of_a_label_as_the_search_does(ads, monkeypatch, asked, found):
    rows = ads([("Mercedes-Benz", "Classe A", "Hybride rechargeable", None, "4x4, SUV"),
                ("Peugeot", "208", "Essence / Hybride", None, "Citadine"),
                (None, None)])
    _in_nancy(rows)

    read = _found(rows, asked, monkeypatch)

    assert (read["search"], read["stored"]) == (found, found)


@pytest.mark.parametrize("key, swept, asked", [
    ("brand", "Mercedes-Benz", "mercedes"),
    ("fuel", "Hybride rechargeable", "hybride"),
    ("vehicle_type", "4x4, SUV", "suv"),
])
def test_a_sweep_does_not_cover_a_wider_label_than_the_one_it_read(key, swept, asked):
    def scope(**filters_):
        return freshness.scope_of(filters.SearchFilters(kind="car", **filters_))

    assert not freshness.covers(scope(**{key: swept}), scope(**{key: asked}))
    assert not freshness.covers(scope(**{key: swept}), scope())
    assert freshness.covers(scope(**{key: swept}), scope(**{key: swept.upper()}))


# Only a brand and a model take one kind of dash: the search compares a fuel or a body
# as `fold` leaves it, and the store and the site answer what the search would.
@pytest.mark.parametrize("key", ["fuel", "vehicle_type"])
def test_a_dash_of_a_fuel_or_a_body_is_the_one_typed(ads, monkeypatch, key):
    column = 2 if key == "fuel" else 4
    cars = [["Peugeot", "208", None, None, None] for _ in range(2)]
    cars[0][column], cars[1][column] = "tout-terrain", "tout\u2011terrain"
    rows = ads([tuple(car) for car in cars])
    _in_nancy(rows)

    read = _found(rows, {key: "tout-terrain"}, monkeypatch)

    assert read == dict.fromkeys(("site", "search", "stored"), {"c0"})

    def scope(label: str) -> dict:
        return freshness.scope_of(filters.SearchFilters(kind="car", **{key: label}))

    assert not freshness.covers(scope("tout-terrain"), scope("tout\u2011terrain"))


def test_the_comparables_of_a_model_take_it_with_any_dash(ads):
    rows = ads([("Audi", "e-tron"), ("Audi", "e\u2011tron"), ("Audi", "e\u2212tron"),
                ("Audi", "A3")])

    assert {c["id"] for c in data.comparable_cars(rows[0])} == {"c1", "c2"}


def test_the_city_of_a_car_search_still_narrows_it(ads):
    ads([("Peugeot", "208"), ("Peugeot", "208")])
    with closing(sqlite3.connect(duck.LISTINGS_DB)) as conn, conn:
        conn.execute("UPDATE listings SET city = CASE id WHEN 'c0' THEN 'Nancy' ELSE 'Metz' END")

    for asked in ({"city": "nancy"}, {"city": "nancy", "brand": "peugeot"}):
        sql, params = data.filter_sql(asked, kind="car")
        found = duck.query(f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}", tuple(params))
        assert [c["id"] for c in found] == ["c0"]


def test_kept_spellings_do_not_wait_for_another_columns_read(ads, monkeypatch):
    """A list filtered on the brand answers while the fuels are being read again."""
    ads([("Peugeot", "208", "Diesel")])
    duck.spellings("brand")
    inside, release = threading.Event(), threading.Event()
    real = duck.reading

    def slow(path):
        inside.set()
        assert release.wait(10)
        return real(path)

    monkeypatch.setattr(duck, "reading", slow)
    fuels = threading.Thread(target=duck.spellings, args=("fuel",))
    fuels.start()
    assert inside.wait(10)
    brands = threading.Thread(target=duck.spellings, args=("brand",))
    brands.start()
    brands.join(5)
    waited = brands.is_alive()
    release.set()
    fuels.join(10)
    brands.join(10)

    assert not waited


def test_the_model_asked_for_leaves_the_other_models_out(ads, monkeypatch):
    rows = ads([("Peugeot", "208"), ("Peugeot", "3008")])
    _in_nancy(rows)

    assert _found(rows, {"model": "208"}, monkeypatch) == dict.fromkeys(
        ("site", "search", "stored"), {"c0"})


def test_the_comparables_of_a_brand_that_left_the_ads_are_none(ads):
    ads([("Peugeot", "208")])

    assert data.comparable_cars({"id": "x", "brand": "Simca", "model": "1000"}) == []
