"""Offline parser tests — no network, no browser."""
from __future__ import annotations

import pytest

from mcp_scraper.adapters.leboncoin import (
    _walk_for_ads,
    listing_from_ad,
)
from mcp_scraper.schemas import Listing
from tests.fixtures import (
    AD_FULL,
    AD_MINIMAL,
    AD_PRO_WITH_STORE,
    NEXT_DATA_DETAIL,
    SEARCH_PAYLOAD,
    SEARCH_PAYLOAD_EMPTY,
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


def test_walk_for_ads_ignores_unrelated_keys_named_ads():
    blob = {"some_widget": {"ads": ["not", "ad", "dicts"]}}
    assert _walk_for_ads(blob) == []


# ------------------------------------------------- auto backend order


def test_auto_tries_unlocker_before_proxy(monkeypatch):
    """The residential pool is DataDome-blocked most of the time and an
    exhausted proxy returns an empty page, so `auto` must ask the unlocker
    first and only fall back to proxy, then browser."""
    import asyncio

    from mcp_scraper import brd
    from mcp_scraper.adapters.leboncoin import LeboncoinAdapter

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
