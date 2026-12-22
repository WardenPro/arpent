"""`tools/listing_offer`: what is read for an offer, and handed to `arpent.offer`."""
from __future__ import annotations

import pytest

from arpent import market, offer
from arpent.tools import listing_offer

ROW = {"id": "a", "kind": "for_sale", "property_type": "parking", "surface": None, "price": 18_000,
       "title": "Garage", "description": None, "lat": 48.69, "lng": 6.18, "removed_at": None}


@pytest.mark.parametrize("known, read", [
    ({"posted_at"}, "posted_at"), (set(), "NULL AS posted_at")])
def test_an_index_without_the_date_of_the_ad_is_read_all_the_same(monkeypatch, known, read):
    asked = []
    monkeypatch.setattr(listing_offer, "has_listing_column", lambda name: name in known)
    monkeypatch.setattr(listing_offer, "query", lambda sql, params: asked.append((sql, params)))
    assert listing_offer.locate("a") is None
    (sql, params), = asked
    assert f"removed_at, {read} FROM lbc.listings WHERE id = ?" in sql and params == ("a",)


@pytest.fixture
def seen(monkeypatch):
    """What each neighbour of `build` is asked; the sales found are "the sales"."""
    calls = {}

    def markets(spots, **kwargs):
        calls["markets"] = (spots, kwargs)
        return {"a": "the sales"}

    def advise(row, local, **kwargs):
        calls["advise"] = (row, local, kwargs)
        return {"status": "advice"}

    monkeypatch.setattr(market, "local_markets_sync", markets)
    monkeypatch.setattr(offer, "advise", advise)
    monkeypatch.setattr(listing_offer, "price_levels", lambda lid: f"prices of {lid}")
    monkeypatch.setattr(listing_offer.store, "days_online", lambda row, now: (row["id"], now))
    return calls


def test_everything_known_of_the_ad_reaches_the_calculation(seen):
    assert listing_offer.build(ROW, 5_000, now=1_000.0) == {"listing_id": "a", "status": "advice"}
    assert seen["markets"] == ([market.Candidate("a", 48.69, 6.18, 0.0)],
                               {"property_type": "parking"})
    assert seen["advise"] == (ROW, "the sales", {
        "levels": "prices of a", "days_online": ("a", 1_000.0), "works": 5_000, "now": 1_000.0})


def test_no_sale_is_read_for_an_ad_that_has_no_offer(seen, monkeypatch):
    monkeypatch.setattr(listing_offer.time, "time", lambda: 7.0)
    row = {**ROW, "kind": "for_rent"}
    listing_offer.build(row)
    assert "markets" not in seen
    assert seen["advise"][:2] == (row, None) and seen["advise"][2]["now"] == 7.0
