"""Removed ads as market data: the dossier's twelve months of asking prices.

DuckDB reads listings.db through its sqlite extension, which a machine
without network cannot install. The SQL is the same against any database
named `lbc`, so these tests attach an in-memory one: they run everywhere.
"""
from __future__ import annotations

import time

import duckdb
import pytest

from arpent import dossier, duck, scoring

DAY = 86400
NOW = int(time.time())


@pytest.fixture
def lbc(monkeypatch):
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS lbc")
    con.execute("""CREATE TABLE lbc.listings (
        id VARCHAR, kind VARCHAR, property_type VARCHAR, price DOUBLE, surface DOUBLE,
        lat DOUBLE, lng DOUBLE, first_seen_at BIGINT, posted_at BIGINT, removed_at BIGINT,
        sale_read VARCHAR)""")
    con.executemany("INSERT INTO lbc.listings VALUES (?,?,?,?,?,?,?,?,?,?,NULL)", [
        ("up", "for_sale", "house", 300_000, 100, 45.9, 6.1, NOW - 50 * DAY, NOW - 60 * DAY, None),
        # Published 40 days ago, gone 10 days ago: 30 days on the market.
        ("sold", "for_sale", "house", 200_000, 100, 45.9, 6.1, NOW - 35 * DAY, NOW - 40 * DAY,
         NOW - 10 * DAY),
        # No publication date: counted from our first sighting.
        ("sold-2", "for_sale", "house", 250_000, 100, 45.9, 6.1, NOW - 60 * DAY, None,
         NOW - 10 * DAY),
        # Removed two years ago: outside the window, like a DVF year dropped.
        ("ancient", "for_sale", "house", 100_000, 100, 45.9, 6.1, NOW - 900 * DAY, None,
         NOW - 800 * DAY),
        ("elsewhere", "for_sale", "house", 900_000, 100, 48.0, 2.0, NOW - DAY, None, None),
    ])
    # As the store leaves them: an unread sale is in no median.
    con.execute("UPDATE lbc.listings SET sale_read = ?", [scoring.ORDINARY_WORDS])
    monkeypatch.setattr(duck, "_con", con)
    duck._columns_seen.clear()
    yield con
    duck._columns_seen.clear()
    duck.close()


def test_asking_prices_count_the_removed_ads_of_the_year(lbc):
    got = dossier._asking_12m(["lat BETWEEN ? AND ?", "lng BETWEEN ? AND ?", "kind = ?"],
                              [45.0, 46.0, 6.0, 7.0, "for_sale"])
    assert (got["n_active"], got["n_removed"]) == (1, 2)
    assert (got["median_price"], got["median_ppsqm"]) == (250_000, 2500)
    assert got["removed_median_days"] == 40.0  # median of 30 and 50
    assert "removed within 12 months" in got["basis"]


def test_a_file_without_the_publication_date_counts_from_the_first_sighting(lbc):
    lbc.execute("ALTER TABLE lbc.listings DROP COLUMN posted_at")
    assert duck.has_listing_column("posted_at") is False
    assert duck.started_at_sql() == "first_seen_at"
    got = dossier._asking_12m(["kind = ?"], ["for_sale"])
    assert got["removed_median_days"] == 37.5  # 25 and 50 days


def test_an_ad_taken_off_for_want_of_a_photo_counts_for_its_price_only(lbc):
    lbc.execute("ALTER TABLE lbc.listings ADD COLUMN check_status VARCHAR")
    lbc.execute("UPDATE lbc.listings SET check_status = 'no_photo' WHERE id = 'sold-2'")
    got = dossier._asking_12m(["lat BETWEEN ? AND ?", "kind = ?"], [45.0, 46.0, "for_sale"])
    assert (got["n_active"], got["n_removed"], got["median_price"]) == (1, 2, 250_000)
    assert got["removed_median_days"] == 30.0  # « sold » alone: a NULL status counts


def test_a_missing_column_is_asked_again_once_the_file_is_migrated(lbc, monkeypatch):
    lbc.execute("ALTER TABLE lbc.listings DROP COLUMN posted_at")
    assert duck.has_listing_column("posted_at") is False
    lbc.execute("ALTER TABLE lbc.listings ADD COLUMN posted_at BIGINT")
    assert duck.has_listing_column("posted_at") is False  # within the recheck delay
    monkeypatch.setattr(duck, "_RECHECK_S", 0.0)
    assert duck.has_listing_column("posted_at") is True


def test_a_file_with_the_publication_date_starts_from_it(lbc):
    assert duck.started_at_sql() == "coalesce(posted_at, first_seen_at)"
    assert duck.has_listing_column("nope") is False


def test_a_column_found_stays_found_for_that_file(lbc, monkeypatch, tmp_path):
    monkeypatch.setattr(duck, "_RECHECK_S", 0.0)
    assert duck.has_listing_column("posted_at") is True
    lbc.execute("ALTER TABLE lbc.listings DROP COLUMN posted_at")
    assert duck.has_listing_column("posted_at") is True  # never asked again
    # Another listings.db is another question.
    monkeypatch.setattr(duck, "LISTINGS_DB", tmp_path / "other.db")
    assert duck.has_listing_column("posted_at") is False


def test_asking_prices_in_full(lbc):
    # 30,1234 and 50 days on the market; a price and a surface that do not round.
    lbc.execute("UPDATE lbc.listings SET removed_at = removed_at + 10662 WHERE id = 'sold'")
    lbc.execute("UPDATE lbc.listings SET price = 250000.6, surface = 99 WHERE id = 'sold-2'")
    got = dossier._asking_12m(["lat BETWEEN ? AND ?", "lng BETWEEN ? AND ?", "kind = ?"],
                              [45.0, 46.0, 6.0, 7.0, "for_sale"])
    assert got == {
        "n_active": 1, "n_removed": 2, "median_price": 250001, "median_ppsqm": 2525,
        "removed_median_days": 40.1,
        "basis": "asking prices, active ads and ads removed within 12 months",
    }
