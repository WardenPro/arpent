"""Offline parser tests — no network, no browser."""
from __future__ import annotations

import json
import math

import pytest
from hypothesis import given, settings, strategies as st

from arpent.adapters.leboncoin import (
    _extract_next_data_from_html,
    _money,
    _next_data_total,
    _walk_for_ads,
    listing_from_ad,
)
from arpent.schemas import Listing
from tests.fixtures import (
    AD_FULL,
    AD_MINIMAL,
    AD_PRO_WITH_STORE,
    NEXT_DATA_DETAIL,
    SEARCH_PAYLOAD,
    SEARCH_PAYLOAD_EMPTY,
)
from tests.hypothesis_profiles import examples
from tests.strategies import (
    a_wrong_type_somewhere,
    changed_anywhere,
    json_values,
    node_paths,
    removed,
    replaced,
)

# ---------- listing_from_ad: full ad ----------

def test_full_ad_returns_listing():
    l = listing_from_ad(AD_FULL)
    assert isinstance(l, Listing)
    assert l.site == "leboncoin"


def test_full_ad_id_is_string():
    l = listing_from_ad(AD_FULL)
    assert l.id == "2812345678"
    assert isinstance(l.id, str)


def test_full_ad_url_uses_provided_url():
    l = listing_from_ad(AD_FULL)
    assert l.url == "https://www.leboncoin.fr/voitures/2812345678.htm"


def test_full_ad_title_from_subject():
    l = listing_from_ad(AD_FULL)
    assert l.title == "Renault Clio IV 1.5 dCi 90ch"


def test_full_ad_description_from_body():
    l = listing_from_ad(AD_FULL)
    assert l.description and "Clio IV" in l.description


def test_full_ad_category():
    l = listing_from_ad(AD_FULL)
    assert l.category == "Voitures"


def test_full_ad_posted_at():
    l = listing_from_ad(AD_FULL)
    assert l.posted_at == "2026-05-28 14:23:11"


# ---------- price ----------

def test_price_amount_unwrapped_from_list():
    l = listing_from_ad(AD_FULL)
    assert l.price is not None
    assert l.price.amount == 7900.0
    assert l.price.currency == "EUR"


def test_price_missing_returns_none():
    l = listing_from_ad(AD_MINIMAL)
    assert l.price is None


def test_price_scalar_number_also_accepted():
    ad = dict(AD_MINIMAL, price=150)
    l = listing_from_ad(ad)
    assert l.price.amount == 150.0


def test_price_string_with_comma_decimal():
    ad = dict(AD_MINIMAL, price=["1 299,99"])
    l = listing_from_ad(ad)
    assert l.price.amount == pytest.approx(1299.99)


def test_price_empty_list_returns_none():
    ad = dict(AD_MINIMAL, price=[])
    l = listing_from_ad(ad)
    assert l.price is None


def test_price_bool_rejected():
    ad = dict(AD_MINIMAL, price=True)
    l = listing_from_ad(ad)
    assert l.price is None


# ---------- location ----------

def test_location_prefers_city_label_over_city():
    l = listing_from_ad(AD_FULL)
    assert l.location.city == "Nantes 44000"


def test_location_falls_back_to_city_when_no_city_label():
    l = listing_from_ad(AD_PRO_WITH_STORE)
    assert l.location.city == "Paris"


def test_location_geocoordinates():
    l = listing_from_ad(AD_FULL)
    assert l.location.lat == pytest.approx(47.218371)
    assert l.location.lng == pytest.approx(-1.553621)


def test_location_zipcode_region_country():
    l = listing_from_ad(AD_FULL)
    assert l.location.zipcode == "44000"
    assert l.location.region == "Pays de la Loire"
    assert l.location.country == "FR"


def test_location_missing_returns_none():
    l = listing_from_ad(AD_MINIMAL)
    assert l.location is None


# ---------- images ----------

def test_images_prefers_urls_large():
    l = listing_from_ad(AD_FULL)
    assert len(l.images) == 3
    assert all(u.endswith("rule=ad-large") for u in l.images)


def test_images_fallback_to_thumb_when_no_urls():
    l = listing_from_ad(AD_PRO_WITH_STORE)
    assert l.images == [
        "https://img.leboncoin.fr/api/v1/lbcpb1/images/xx/yy/zz.jpg?rule=ad-thumb"
    ]


def test_images_empty_when_no_images_block():
    l = listing_from_ad(AD_MINIMAL)
    assert l.images == []


def test_images_handles_list_root_shape():
    ad = dict(AD_MINIMAL, images=["https://x/y.jpg"])
    l = listing_from_ad(ad)
    assert l.images == ["https://x/y.jpg"]


# ---------- seller ----------

def test_seller_private():
    l = listing_from_ad(AD_FULL)
    assert l.seller.kind == "private"
    assert l.seller.name == "Jean D."


def test_seller_pro():
    l = listing_from_ad(AD_PRO_WITH_STORE)
    assert l.seller.kind == "pro"
    assert l.seller.name == "MobileShop"


def test_seller_missing_returns_none():
    l = listing_from_ad(AD_MINIMAL)
    assert l.seller is None


# ---------- attributes ----------

def test_attributes_use_human_labels():
    l = listing_from_ad(AD_FULL)
    assert l.attributes["Marque"] == "Renault"
    assert l.attributes["Modèle"] == "Clio"
    assert l.attributes["Énergie"] == "Diesel"


def test_attributes_falls_back_to_values_label_when_value_label_null():
    l = listing_from_ad(AD_FULL)
    assert l.attributes["Nombre de portes"] == "5"


def test_attributes_falls_back_to_key_when_no_key_label():
    l = listing_from_ad(AD_FULL)
    # The 'color' attr has no key_label but has value_label
    assert l.attributes.get("color") == "Blanc"


def test_attributes_joins_multi_value_lists():
    l = listing_from_ad(AD_FULL)
    assert l.attributes["Options"] == "Climatisation, GPS, Bluetooth"


def test_attributes_skips_entirely_empty_entry():
    l = listing_from_ad(AD_FULL)
    assert "Vide" not in l.attributes


def test_attributes_empty_when_missing():
    l = listing_from_ad(AD_MINIMAL)
    assert l.attributes == {}


# ---------- robustness ----------

def test_returns_none_on_missing_list_id():
    assert listing_from_ad({"subject": "no id"}) is None


def test_returns_none_on_non_dict():
    assert listing_from_ad(None) is None
    assert listing_from_ad("string") is None
    assert listing_from_ad(123) is None


def test_accepts_id_under_id_key():
    l = listing_from_ad({"id": 42, "subject": "x"})
    assert l.id == "42"


def test_synthesizes_url_when_missing():
    l = listing_from_ad({"list_id": 42, "subject": "x"})
    assert l.url == "https://www.leboncoin.fr/ad/42"


# ---------- search payload → ads (the path production actually uses) ----------

def test_search_payload_ads_all_parse():
    listings = [listing_from_ad(a) for a in SEARCH_PAYLOAD["ads"]]
    assert {l.id for l in listings} == {"2812345678", "9999999999"}


def test_search_payload_empty():
    assert SEARCH_PAYLOAD_EMPTY["ads"] == []


def test_invalid_ads_are_dropped():
    ads = [AD_FULL, {"no_id": True}, AD_MINIMAL]
    listings = [l for l in (listing_from_ad(a) for a in ads) if l is not None]
    assert len(listings) == 2  # the {"no_id": True} entry is dropped


# ---------- _walk_for_ads (next_data discovery) ----------

def test_walk_for_ads_finds_nested_ads():
    found = _walk_for_ads(NEXT_DATA_DETAIL)
    # The fixture has AD_MINIMAL inside relatedAds[]; relatedAds is *not*
    # an `ads` key, so only explicit `ads` lists are matched.
    assert found == []


def test_walk_for_ads_finds_search_state():
    blob = {
        "props": {
            "pageProps": {
                "searchData": {
                    "ads": [AD_FULL, AD_MINIMAL],
                    "total": 2,
                }
            }
        }
    }
    found = _walk_for_ads(blob)
    assert len(found) == 2
    assert found[0]["list_id"] == 2812345678


def test_deep_decoded_search_keeps_the_ad_and_its_total_after_an_empty_facet():
    ad = {"list_id": 123}
    data = {"ads": [ad], "total": 1}
    for _ in range(5000):
        data = {"child": [data]}
    payload = {"facet": {"total": 0}, "search": data}
    assert _walk_for_ads(payload) == [ad]
    assert _next_data_total(payload) == 1


def test_walk_for_ads_ignores_unrelated_keys_named_ads():
    blob = {"some_widget": {"ads": ["not", "ad", "dicts"]}}
    assert _walk_for_ads(blob) == []


# ------------------------------------------------- auto backend order


def test_auto_tries_unlocker_before_proxy(monkeypatch):
    """The residential pool is DataDome-blocked most of the time and an
    exhausted proxy returns an empty page, so `auto` must ask the unlocker
    first and only fall back to proxy, then browser."""
    import asyncio

    from arpent import brd
    from arpent.adapters.leboncoin import LeboncoinAdapter

    tried: list[str] = []

    def every_tier_misses(name):
        async def fake(self, *args, **kwargs):
            tried.append(name)
            return [], None  # a miss: no ads and no count -> the whole chain runs
        return fake

    monkeypatch.setattr(brd, "is_enabled", lambda: True)
    monkeypatch.setattr(LeboncoinAdapter, "_proxy_ready", staticmethod(lambda: True))
    monkeypatch.setattr(LeboncoinAdapter, "_unlocker_page", every_tier_misses("unlocker"))
    monkeypatch.setattr(LeboncoinAdapter, "_fetch_page_proxy", every_tier_misses("proxy"))
    monkeypatch.setattr(LeboncoinAdapter, "_fetch_page_browser", every_tier_misses("browser"))

    asyncio.run(LeboncoinAdapter()._fetch_page("https://www.leboncoin.fr/recherche", "auto"))
    assert tried == ["unlocker", "proxy", "browser"]


# ------------------------------------------------- untrusted payloads: properties
# leboncoin's JSON is third-party input: whatever it holds, the parsers return
# a value of their type, and a price is never negative, NaN or infinite.

LBC_KEYS = ["ads", "list_id", "id", "subject", "price", "location", "owner", "images",
            "attributes", "total", "props", "pageProps", "searchData"]


@pytest.mark.parametrize("price", [-1, [-3], "-12", "nan", float("nan"), float("inf"),
                                   "1e400", [10**400], True, [], "abc", {"v": 1}])
def test_money_refuses_what_no_ad_costs(price):
    assert _money({"price": price}) is None


def test_money_keeps_zero_and_the_currency():
    m = _money({"price": [0], "price_currency": "CHF"})
    assert (m.amount, m.currency) == (0, "CHF")
    assert _money({"price": "1 250,5"}).amount == 1250.5


@pytest.mark.parametrize("blob", ["[" * 100_000 + "]" * 100_000, "1" * 5000, "{nope"])
def test_next_data_python_cannot_decode_is_none(blob):
    html = f'<script id="__NEXT_DATA__" type="application/json">{blob}</script>'
    assert _extract_next_data_from_html(html) is None


@pytest.mark.parametrize("ad", [
    {"list_id": 1, "location": ["Paris"]}, {"list_id": 1, "owner": "pro"},
    {"list_id": 1, "images": "https://img"}, {"list_id": 1, "location": {"lat": "n/a"}},
    {"list_id": 1, "subject": 5},
])
def test_listing_from_ad_ignores_fields_of_the_wrong_type(ad):
    # The field of the wrong type reads as if it were absent...
    assert listing_from_ad(ad) == listing_from_ad({"list_id": 1})
    # ...and the rest of a full ad is still read.
    full = {**AD_FULL, **ad}
    l = listing_from_ad(full)
    assert l == listing_from_ad({k: v for k, v in full.items() if k == "list_id" or k not in ad})
    assert l.price.amount == 7900 and l.attributes == listing_from_ad(AD_FULL).attributes


# More of the same, found by the properties below: each ad reads as the ad without its field
# of the wrong type (an int past float range and NaN are no coordinates).
@pytest.mark.parametrize("ad,absent", [
    ({"list_id": 1, "price": 5, "price_currency": 5}, {"list_id": 1, "price": 5}),
    ({"list_id": 1, "category_name": ["x"], "category": {"name": "Immobilier"}},
     {"list_id": 1, "category": {"name": "Immobilier"}}),
    ({"list_id": 1, "category": {"name": 5}}, {"list_id": 1}),
    ({"list_id": 1, "title": "Maison", "subject": ["x"], "body": {"x": 1}},
     {"list_id": 1, "title": "Maison"}),
    ({"list_id": 1, "first_publication_date": 5, "publication_date": "2026-05-28"},
     {"list_id": 1, "publication_date": "2026-05-28"}),
    ({"list_id": 1, "images": {"urls_large": [5], "urls": ["https://img/1.jpg"], "thumb_url": 5}},
     {"list_id": 1, "images": {"urls": ["https://img/1.jpg"]}}),
    ({"list_id": 1, "location": {"city": "Annecy", "lat": 10**400, "lng": float("nan")}},
     {"list_id": 1, "location": {"city": "Annecy"}}),
    ({"list_id": 1, "location": {"zipcode": 74000, "lat": True, "lng": "6.12"}}, {"list_id": 1}),
    ({"list_id": 1, "owner": {"name": 5, "type": "pro"}}, {"list_id": 1, "owner": {"type": "pro"}}),
    ({"list_id": 1, "owner": {"name": ["x"]}}, {"list_id": 1}),
])
def test_more_fields_of_the_wrong_type_read_as_absent(ad, absent):
    assert listing_from_ad(ad) == listing_from_ad(absent)


def test_the_fallback_fields_are_read_when_the_first_choice_is_absent():
    # What the cases above fall back on: without it, both sides would read nothing alike.
    l = listing_from_ad({"list_id": 1, "title": "Maison", "publication_date": "2026-05-28",
                         "category": {"name": "Immobilier"},
                         "images": {"urls": ["https://img/1.jpg"]}})
    assert (l.title, l.posted_at, l.category, l.images) == (
        "Maison", "2026-05-28", "Immobilier", ["https://img/1.jpg"])
    assert listing_from_ad({"list_id": 1}).title == ""


text = st.text(max_size=20)
opt_text = st.none() | text
scalar = st.none() | st.booleans() | st.integers() | st.floats() | text
number = st.integers() | st.floats() | text
coordinate = st.none() | st.floats() | st.integers(-1000, 1000)

# Ads as leboncoin sends them: each field with the type the parser expects, any value.
ads = st.fixed_dictionaries({}, optional={
    "list_id": st.integers() | text, "id": st.integers() | text,
    "subject": opt_text, "title": opt_text, "body": opt_text,
    "price": st.none() | number | st.lists(number, max_size=2), "price_currency": opt_text,
    "category_name": opt_text,
    "category": st.none() | text | st.fixed_dictionaries({}, optional={"name": opt_text}),
    "url": scalar,
    "images": st.none() | st.lists(scalar, max_size=3) | st.fixed_dictionaries({}, optional={
        "urls_large": st.none() | st.lists(scalar, max_size=3),
        "urls": st.none() | st.lists(scalar, max_size=3), "thumb_url": scalar}),
    "location": st.none() | st.fixed_dictionaries({}, optional={
        "city_label": opt_text, "city": opt_text, "zipcode": opt_text, "region_name": opt_text,
        "country_id": opt_text, "lat": coordinate, "lng": coordinate}),
    "owner": st.none() | st.fixed_dictionaries({}, optional={"name": opt_text, "type": opt_text}),
    "first_publication_date": opt_text, "publication_date": opt_text,
    "attributes": st.none() | scalar | st.lists(scalar | st.fixed_dictionaries({}, optional={
        "key_label": scalar, "key": scalar, "value_label": scalar,
        "values_label": scalar | st.lists(scalar, max_size=3), "value": scalar}), max_size=4),
})


@given(ads)
def test_any_well_typed_ad_gives_a_valid_listing(ad):
    l = listing_from_ad(ad)
    if ad.get("list_id") or ad.get("id"):
        assert isinstance(l, Listing)
    if l is not None:
        assert l.id in {str(ad[k]) for k in ("list_id", "id") if k in ad}
        assert all(isinstance(u, str) for u in l.images)
        if l.price is not None:
            assert math.isfinite(l.price.amount) and l.price.amount >= 0


# Every field `listing_from_ad` reads, each with a value of the type it reads.
EVERY_FIELD = {
    "list_id": 2812345678, "id": 7, "subject": "Maison 5 pièces", "title": "Maison",
    "body": "Maison avec jardin et cave.", "price": [425000], "price_currency": "EUR",
    "category_name": "Ventes immobilières", "category": {"name": "Immobilier"},
    "url": "https://www.leboncoin.fr/ad/ventes_immobilieres/2812345678",
    "images": {"urls_large": ["https://img/1-large.jpg", "https://img/2-large.jpg"],
               "urls": ["https://img/1.jpg"], "thumb_url": "https://img/1-thumb.jpg"},
    "location": {"city_label": "Annecy 74000", "city": "Annecy", "zipcode": "74000",
                 "region_name": "Auvergne-Rhône-Alpes", "country_id": "FR",
                 "lat": 45.9, "lng": 6.12},
    "owner": {"name": "Jean D.", "type": "private"},
    "first_publication_date": "2026-05-28 14:23:11", "publication_date": "2026-05-27 09:00:00",
    "attributes": [{"key_label": "Surface", "key": "square", "value_label": "120 m²",
                    "values_label": ["120 m²"], "value": "120"}],
}
AD_KEYS = sorted({k for path in node_paths(EVERY_FIELD) for k in path if isinstance(k, str)})


@given(changed_anywhere(EVERY_FIELD, AD_KEYS))
def test_any_json_in_any_field_of_an_ad_gives_a_valid_listing(ad):
    l = listing_from_ad(ad)
    assert l is None or isinstance(l, Listing)
    if isinstance(ad, dict) and (ad.get("list_id") or ad.get("id")) is not None:
        assert isinstance(l, Listing)
    if l is not None:
        assert all(isinstance(u, str) for u in l.images)
        if l.price is not None:
            assert math.isfinite(l.price.amount) and l.price.amount >= 0


@given(a_wrong_type_somewhere(
    EVERY_FIELD, keys=AD_KEYS,
    # Read through str() or float(), whatever they hold: the ids, the price, the attributes.
    skip=[("list_id",), ("id",), ("price",), *(("attributes", "*", k) for k in (
        "key_label", "key", "value_label", "values_label", "value"))],
    accept={("images",): {"object", "array"}}))
@settings(max_examples=examples(200))
def test_a_field_of_the_wrong_type_reads_as_if_it_were_absent(change):
    path, value = change
    assert listing_from_ad(replaced(EVERY_FIELD, path, value)) == listing_from_ad(
        removed(EVERY_FIELD, path))


# Half of the documents hold an "ads" list of anything: ads that are not
# objects are where a walker that trusts the shape breaks.
@given(json_values(LBC_KEYS)
       | st.fixed_dictionaries({"ads": st.lists(json_values(LBC_KEYS), min_size=1, max_size=3)}))
def test_walk_for_ads_never_raises_on_any_json(data):
    assert isinstance(_walk_for_ads(data), list)


def has_key(data, key: str) -> bool:
    if isinstance(data, dict):
        return key in data or any(has_key(v, key) for v in data.values())
    if isinstance(data, list):
        return any(has_key(v, key) for v in data)
    return False


@given(json_values(LBC_KEYS))
def test_walk_for_ads_finds_nothing_without_an_ads_key(data):
    if not has_key(data, "ads"):
        assert _walk_for_ads(data) == []


@st.composite
def trees_with_ads(draw):
    """A JSON object with a list of ads planted under a random chain of keys."""
    planted = draw(st.lists(st.fixed_dictionaries({"list_id": st.integers(1)}, optional={
        "subject": text}), min_size=1, max_size=4))
    data = draw(st.dictionaries(text, json_values(LBC_KEYS), max_size=4))
    node = data
    for key in draw(st.lists(text, max_size=4)):
        child = node.get(key)
        node[key] = child if isinstance(child, dict) else {}
        node = node[key]
    node["ads"] = planted
    return data, planted


@given(trees_with_ads())
def test_every_planted_ad_is_found(case):
    data, planted = case
    found = _walk_for_ads(data)
    assert all(any(ad is f for f in found) for ad in planted)


@given(json_values(LBC_KEYS, allow_nan=False).filter(lambda v: "</script>" not in json.dumps(v)))
def test_next_data_round_trips_any_json(data):
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    assert _extract_next_data_from_html(html) == data
