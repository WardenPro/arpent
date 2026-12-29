"""One key for a car's (brand, model): `hedonic.model_key`.

The price model groups in Python; the site's ranking, cockpit and filters read
the same ads through SQL. Whatever spelling an ad carries, both must put it in
the same group."""
from __future__ import annotations

import sqlite3
import time
from collections import Counter
from collections.abc import Iterator

import duckdb
import pytest
from hypothesis import HealthCheck, example, given, settings, strategies as st

from arpent import duck, hedonic, store
from arpent.text import fold
from arpent.web import data

from .conftest import require_h3
from .hypothesis_profiles import examples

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
    monkeypatch.setattr(duck, "_con", None)
    conn = sqlite3.connect(listings)
    conn.executescript(store._SCHEMA)
    conn.execute("PRAGMA synchronous=OFF")  # a throwaway file, written at every example
    duck.connect()  # opened here: not part of the first example's time

    def write(cars: list[tuple]) -> list[dict]:
        now = int(time.time())
        rows = [{"id": f"c{i}", "brand": b, "model": m, "price": 5000 + i,
                 "year": 2018, "mileage_km": 60_000} for i, (b, m) in enumerate(cars)]
        with conn:
            conn.execute("DELETE FROM listings")
            conn.executemany(
                "INSERT INTO listings (id, site, kind, brand, model, price, year,"
                " mileage_km, lat, lng, url, first_seen_at, last_seen_at) VALUES"
                " (:id, 'leboncoin', 'car', :brand, :model, :price, :year, :mileage_km,"
                f" 48.7, 6.2, :id, {now}, {now})", rows)
        return rows

    try:
        yield write
    finally:
        conn.close()
        duck.close()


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
    cars = []
    for _ in range(draw(st.integers(1, 6))):
        brand, model = draw(st.sampled_from(names))
        cars.append((draw(_spelled(brand)), draw(st.none() | _spelled(model))))
    return cars


_SPLIT = [
    [("Land Rover", "Defender"), ("Land  Rover", "Defender")],
    [("Land Rover", "Range Rover"), ("Land Rover", "Range\xa0Rover")],
    [("Peugeot", "208"), ("Peugeot ", "208")],
]


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[1])
@example(cars=_SPLIT[2])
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
def test_the_brand_and_model_filters_read_as_the_search_does(ads, cars):
    """The cockpit's rows are clicked to filter on their spelling: every car
    counted in one must come back."""
    rows = ads(cars)
    for key in ("brand", "model"):
        wanted = rows[0][key]
        if not wanted:
            continue
        sql, params = data.filter_sql({key: wanted}, kind="car")
        found = duck.query(f"SELECT id FROM lbc.listings WHERE kind = 'car'{sql}",
                           tuple(params))
        assert {c["id"] for c in found} == {
            r["id"] for r in rows if r[key] is not None and fold(wanted) in fold(r[key])}


@_PROPERTY
@given(cars=_fleets())
@example(cars=_SPLIT[0])
@example(cars=_SPLIT[2])
def test_the_sqlite_cohort_reads_the_cars_of_the_same_brand(ads, cars):
    rows = ads(cars)
    brand = rows[0]["brand"]

    cohort = store.query_cohort_cars(brand=brand, path=duck.LISTINGS_DB)

    assert {c["id"] for c in cohort} == {
        r["id"] for r in rows if hedonic.model_key(r)[0] == fold(brand)}
