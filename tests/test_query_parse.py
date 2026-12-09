"""Search-box text → filters + chips (tools/query_parse.py)."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from mcp_scraper.tools.cache_search import CacheQuery
from mcp_scraper.tools.query_parse import parse

COMMUNES = {"la ciotat": "La Ciotat", "paris": "Paris", "boulogne billancourt":
            "Boulogne-Billancourt", "nancy": "Nancy", "la": None}


def lookup(phrase):
    return COMMUNES.get(phrase)


def test_the_la_ciotat_capture():
    out = parse("Trouve moi des appartements vus mer à la Ciotat", lookup)
    assert out["filters"] == {"property_type": "apartment", "city": "La Ciotat", "q": "vue mer"}
    assert [c["label"] for c in out["chips"]] == ["Appartement", "La Ciotat", "Vue mer"]


def test_price_surface_rooms_and_rent():
    f = parse("location T3 plus de 60 m2 moins de 1 200 € Nancy", lookup)["filters"]
    assert f == {"kind": "for_rent", "property_type": "apartment", "rooms_min": 3,
                 "surface_min": 60.0, "price_max": 1200.0, "city": "Nancy"}


@pytest.mark.parametrize("text,price", [
    ("maison moins de 300k", 300_000), ("maison budget 1,2 M", 1_200_000),
    ("maison max 250 000 euros", 250_000), ("maison sous 180000€", 180_000),
])
def test_price_units(text, price):
    assert parse(text, lookup)["filters"]["price_max"] == price


def test_a_surface_is_never_read_as_a_price():
    f = parse("appartement moins de 50 m2", lookup)["filters"]
    assert f == {"property_type": "apartment", "surface_max": 50.0}


def test_codes_and_dpe():
    f = parse("maison 54000 dpe c", lookup)["filters"]
    assert f == {"property_type": "house", "zipcode": "54000", "dpe_max": "C"}
    assert parse("terrain departement 74", lookup)["filters"]["department"] == "74"


def test_hyphenated_city_and_paris():
    assert parse("studio Boulogne-Billancourt", lookup)["filters"]["city"] == "Boulogne-Billancourt"
    assert parse("appartement à Paris", lookup)["filters"]["city"] == "Paris"


def test_unknown_words_become_keywords_not_noise():
    f = parse("maison lumineuse avec piscine", lookup)["filters"]
    assert f["q"] == "piscine, lumineuse"


def test_a_stop_word_alone_is_not_a_town():
    assert "city" not in parse("appartement à la plage", lookup)["filters"]


def test_empty_text():
    assert parse("", lookup) == {"filters": {}, "chips": []}


@given(st.text(max_size=400))
@settings(max_examples=300, deadline=None)
def test_any_text_parses_into_a_valid_query(text):
    """Property: whatever is typed, the result is a CacheQuery the API accepts,
    and every filter has a chip to remove it with."""
    out = parse(text, lookup)
    CacheQuery(**out["filters"])
    chip_fields = {c["field"] for c in out["chips"]}
    assert set(out["filters"]) - {"kind"} <= chip_fields
