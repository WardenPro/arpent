"""Offline tests for the listings cache — real SQLite in a temp dir."""
from __future__ import annotations

import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from arpent import store
from arpent.schemas import Listing, Location, Money


@pytest.fixture
def db(tmp_path):
    return tmp_path / "listings.db"


def car(listing_id: str = "42", price: float = 8000.0) -> Listing:
    return Listing(
        site="leboncoin",
        id=listing_id,
        url=f"https://www.leboncoin.fr/voitures/{listing_id}.htm",
        title="Renault Clio IV",
        price=Money(amount=price),
        location=Location(city="Nancy", zipcode="54000"),
    )


FULL_EXTRA = {
    "kind": "car", "brand": "RENAULT", "model": "CLIO",
    "year": 2015, "mileage_km": 120000, "fuel": "diesel",
}


# ---------- merge-on-update ----------

def test_partial_reindex_does_not_erase_typed_fields(db):
    """A later, less detailed upsert must not drop the row from the cohort.

    `detect_underpriced_cars` records year/mileage/fuel; a plain `search`
    may not. `query_cohort_cars` requires year AND mileage_km, so nulling
    them silently shrank every subsequent cohort.
    """
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    store.upsert_listings([(car(), {"kind": "car"})], path=db)

    rows = store.query_cohort_cars(brand="RENAULT", path=db)
    assert len(rows) == 1
    assert rows[0]["year"] == 2015
    assert rows[0]["mileage_km"] == 120000
    assert rows[0]["fuel"] == "diesel"


def test_a_real_value_still_overwrites(db):
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    store.upsert_listings([(car(), {**FULL_EXTRA, "mileage_km": 130000})], path=db)
    assert store.query_cohort_cars(brand="RENAULT", path=db)[0]["mileage_km"] == 130000


def _description(db, listing_id: str = "42") -> str | None:
    with store._connect(db) as conn:
        row = conn.execute(
            "SELECT description FROM listings WHERE id=?", (listing_id,)
        ).fetchone()
    return row["description"]


@pytest.mark.parametrize("blank", [None, ""])
def test_a_search_page_does_not_erase_a_fetched_description(db, blank):
    """The body costs a detail fetch; a re-index must not throw it away.

    A search page carries no ad body, so re-sweeping an area used to blank
    every description already paid for — `description` sat in
    _ALWAYS_OVERWRITE, which made the UPDATE unconditional. Both shapes an
    adapter can yield are checked: None, and the empty string that would slip
    past a plain COALESCE.
    """
    with_body = car()
    with_body.description = "Studio meublé, résidence hôtelière, bail commercial."
    store.upsert_listings([(with_body, FULL_EXTRA)], path=db)
    assert _description(db)

    from_search = car()
    from_search.description = blank
    store.upsert_listings([(from_search, {"kind": "car"})], path=db)

    assert _description(db) == with_body.description


def test_a_fresh_body_still_replaces_an_older_one(db):
    first = car()
    first.description = "Ancienne description."
    store.upsert_listings([(first, FULL_EXTRA)], path=db)

    revised = car()
    revised.description = "Prix baissé, travaux à prévoir."
    store.upsert_listings([(revised, FULL_EXTRA)], path=db)

    assert _description(db) == "Prix baissé, travaux à prévoir."


def test_price_change_is_recorded_and_missing_price_does_not_erase(db):
    store.upsert_listings([(car(price=8000), FULL_EXTRA)], path=db)
    r = store.upsert_listings([(car(price=7000), FULL_EXTRA)], path=db)
    assert r["price_changed"] == 1

    # A parse hiccup yields a priceless Listing — the known price must survive.
    priceless = car()
    priceless.price = None
    store.upsert_listings([(priceless, FULL_EXTRA)], path=db)
    assert store.query_cohort_cars(brand="RENAULT", path=db)[0]["price"] == 7000


def test_partial_flat_updates_keep_the_body_and_count_only_real_price_changes(db, monkeypatch):
    # Build the merge statement here even if a previous test used the same columns.
    store._update_sql.cache_clear()
    flat = Listing(site="leboncoin", id="flat", url="https://example.test/flat", title="T3 à Metz")

    def observe(at, price, description):
        monkeypatch.setattr(store, "time", SimpleNamespace(time=lambda: at))
        flat.price = Money(amount=price) if price is not None else None
        flat.description = description
        return store.upsert_listings([(flat, {"kind": "for_sale"})], path=db)["price_changed"]

    assert observe(1000, 120_000.777, "Balcon") == 0
    assert observe(1100, 120_000.777, "") == 0
    assert observe(1200, None, None) == 0
    with store._connect(db) as conn:
        row = conn.execute("SELECT price, description, last_seen_at FROM listings").fetchone()
        assert tuple(row) == (120_000.777, "Balcon", 1200)
    assert observe(1300, 110_000.25, "Balcon et cave") == 1
    assert _description(db, "flat") == "Balcon et cave"
    assert store.decote(["flat"], path=db)["flat"]["total_abs"] == 10_000.53


def test_only_the_first_known_price_is_backdated_to_the_first_sighting(db):
    unpriced = car().model_copy(update={"price": None})
    store.upsert_listings([(unpriced, FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0] == 0
        conn.execute("UPDATE listings SET first_seen_at=1")

    # A half-euro change opens a distinct price level without counting as a price change.
    result = store.upsert_listings(
        ((car(price=price), FULL_EXTRA) for price in [8000, 7999.5, 8001]), path=db
    )
    assert result == {"inserted": 0, "updated": 3, "price_changed": 1}
    with store._connect(db) as conn:
        levels = conn.execute(
            "SELECT price, observed_at, last_observed_at FROM price_history ORDER BY rowid"
        ).fetchall()
    now = levels[0]["last_observed_at"]
    assert now > 1
    assert [tuple(row) for row in levels] == [
        (8000, 1, now), (7999.5, now, now), (8001, now, now)
    ]


def test_last_seen_at_always_advances(db):
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    first = store.query_cohort_cars(brand="RENAULT", path=db)[0]
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    second = store.query_cohort_cars(brand="RENAULT", path=db)[0]
    assert second["last_seen_at"] >= first["last_seen_at"]
    assert second["first_seen_at"] == first["first_seen_at"]


# ---------- batched freshness ----------

def test_decote_reports_the_launch_price_not_the_current_one(db):
    """One query for many listings: the detectors score up to 50 per call."""
    store.upsert_listings(
        [(car("1", 10000), FULL_EXTRA), (car("2", 20000), FULL_EXTRA)], path=db
    )
    store.upsert_listings([(car("1", 9000), FULL_EXTRA)], path=db)

    out = store.decote(["1", "2", "missing"], path=db)
    assert out["1"]["initial_price"] == 10000
    assert out["1"]["current_price"] == 9000
    assert out["2"]["initial_price"] == 20000
    assert "missing" not in out


def test_decote_empty_input_hits_no_db(db):
    assert store.decote([], path=db) == {}
    assert store.price_cuts([], path=db) == {}


# ---------- price cuts ----------

def test_price_cuts_pairs_consecutive_levels(db):
    store.upsert_listings([(car("1", 200_000), FULL_EXTRA)], path=db)
    store.upsert_listings([(car("1", 180_000), FULL_EXTRA)], path=db)
    store.upsert_listings([(car("1", 171_000), FULL_EXTRA)], path=db)

    cuts = store.price_cuts(["1"], path=db)["1"]
    assert [(c["old_price"], c["new_price"]) for c in cuts] == [
        (200_000, 180_000), (180_000, 171_000)]
    assert cuts[0]["cut_pct"] == 10.0
    assert cuts[1]["cut_pct"] == 5.0
    # Absolute and relative disagree on which cut was bigger, which is the
    # whole reason both are stored.
    assert cuts[0]["cut_abs"] == 20_000 and cuts[1]["cut_abs"] == 9_000


def test_price_cuts_records_a_raise_as_a_negative_cut(db):
    """A seller who re-lists higher must not read the same as one who held."""
    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    store.upsert_listings([(car("1", 110_000), FULL_EXTRA)], path=db)

    cut = store.price_cuts(["1"], path=db)["1"][0]
    assert cut["cut_abs"] == -10_000
    assert cut["cut_pct"] == -10.0
    d = store.decote(["1"], path=db)["1"]
    assert d["n_cuts"] == 0 and d["n_raises"] == 1


def test_listing_that_never_moved_is_present_with_zero_cuts(db):
    """The old price_drop field could not tell "never moved" from "unknown"."""
    store.upsert_listings([(car("1", 90_000), FULL_EXTRA)], path=db)
    assert "1" not in store.price_cuts(["1"], path=db)
    d = store.decote(["1"], path=db)["1"]
    assert d["n_cuts"] == 0
    assert d["total_pct"] == 0.0
    assert d["last_cut_pct"] is None


def test_reobserving_the_same_price_extends_the_level(db):
    """The observation that changes nothing is what dates the next cut."""
    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        # Backdate the level so "seen again later" is measurable without sleeping.
        conn.execute("UPDATE price_history SET observed_at=observed_at-864000, "
                     "last_observed_at=last_observed_at-864000")
        conn.execute("UPDATE listings SET first_seen_at=first_seen_at-864000")

    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        rows = conn.execute("SELECT observed_at, last_observed_at, price "
                            "FROM price_history WHERE listing_id='1'").fetchall()
    assert len(rows) == 1, "an unchanged price must not open a new level"
    assert rows[0]["last_observed_at"] - rows[0]["observed_at"] >= 864000 - 5

    store.upsert_listings([(car("1", 95_000), FULL_EXTRA)], path=db)
    cut = store.price_cuts(["1"], path=db)["1"][0]
    # The old price is known to have stood ~10 days, and the cut is bracketed
    # tightly because we saw the old price moments before it moved.
    assert cut["days_at_old_price"] >= 9.9
    assert cut["bracket_days"] <= 0.1


def test_decote_separates_pace_from_total(db):
    store.upsert_listings([(car("1", 300_000), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET first_seen_at=first_seen_at-5270400")  # 61 j
        conn.execute("UPDATE price_history SET observed_at=observed_at-5270400, "
                     "last_observed_at=last_observed_at-5270400")
    store.upsert_listings([(car("1", 240_000), FULL_EXTRA)], path=db)

    d = store.decote(["1"], path=db)["1"]
    assert d["total_pct"] == 20.0
    assert d["n_cuts"] == 1
    assert d["days_on_market"] >= 60.9
    # 20 % over ~2 months, not 20 % per month.
    assert 9.0 <= d["pct_per_month"] <= 11.0
    assert d["days_since_last_cut"] <= 0.1


def test_decote_suppresses_pace_on_a_fresh_listing(db):
    """A 5 % cut on day two does not annualise to anything meaningful."""
    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    store.upsert_listings([(car("1", 95_000), FULL_EXTRA)], path=db)
    d = store.decote(["1"], path=db)["1"]
    assert d["total_pct"] == 5.0
    assert d["pct_per_month"] is None


NOW = 1_800_000_000  # a fixed clock: decote's ages are then exact


@pytest.fixture
def priced(db, monkeypatch):
    """decote() of one listing first priced at `first`, now at `current`, listed
    `days_on_market` days before NOW, read with the clock stopped at NOW."""
    def run(*, first: float, current: float | None, days_on_market: int) -> dict:
        store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
        with store._connect(db) as conn:
            conn.execute("UPDATE price_history SET price=?", (first,))
            conn.execute("UPDATE listings SET price=?, first_seen_at=?",
                         (current, NOW - days_on_market * 86400))
        monkeypatch.setattr(store, "time", SimpleNamespace(time=lambda: NOW))
        return store.decote(["1"], path=db)["1"]
    return run


def test_decote_rounds_the_total_to_two_decimals(priced):
    d = priced(first=300_000, current=299_000, days_on_market=1)
    assert d["total_abs"] == 1_000
    assert d["total_pct"] == 0.33  # 0,333… %


def test_decote_paces_the_drop_per_month_of_30_44_days(priced):
    d = priced(first=100_000, current=80_000, days_on_market=60)
    # 20 % over 60 days: 20 / (60 / 30.44) = 10.1466… %/month.
    assert d["pct_per_month"] == 10.15


def test_decote_paces_from_the_fourteenth_day(priced):
    d = priced(first=100_000, current=90_000, days_on_market=14)
    assert d["days_on_market"] == 14.0
    assert d["pct_per_month"] == round(10 / (14 / 30.44), 2)


def test_decote_without_a_current_price_keeps_the_history_only(priced):
    """A parse hiccup nulled the price: nothing is compared to it."""
    d = priced(first=100_000, current=None, days_on_market=30)
    assert d["initial_price"] == 100_000 and d["current_price"] is None
    assert d["total_abs"] is None and d["total_pct"] is None
    assert d["pct_per_month"] is None
    assert d["days_on_market"] == 30.0


def test_decote_has_no_percentage_of_a_zero_first_price(priced):
    d = priced(first=0, current=1_000, days_on_market=30)
    assert d["total_abs"] == -1_000
    assert d["total_pct"] is None and d["pct_per_month"] is None


def test_decote_compares_to_a_first_price_of_one_euro(priced):
    """« 1 € » ads exist; the price is still a price."""
    d = priced(first=1, current=1, days_on_market=30)
    assert d["total_pct"] == 0.0 and d["pct_per_month"] == 0.0


def test_decote_uses_the_unrounded_drop_for_the_monthly_rate(priced):
    d = priced(first=30_000, current=20_000, days_on_market=14)
    assert d["total_pct"] == 33.33
    assert d["pct_per_month"] == 72.48


def test_decote_keeps_the_amount_when_the_initial_price_is_zero(db):
    store.upsert_listings([(car("zero", 0), FULL_EXTRA), (car("missing"), FULL_EXTRA)], path=db)
    store.upsert_listings([(car("zero", 100), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET first_seen_at=1")
        conn.execute("UPDATE listings SET price=NULL WHERE id='missing'")
    results = store.decote(["zero", "missing"], path=db)
    assert results["zero"]["total_abs"] == -100
    assert results["missing"]["total_abs"] is None
    for row in results.values():
        assert row["total_pct"] is None
        assert row["pct_per_month"] is None


def test_price_history_timestamps_are_seconds_not_nanoseconds(db):
    """Mixed units in one file silently break every date comparison."""
    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        row = conn.execute("SELECT observed_at, last_observed_at, "
                           "(SELECT first_seen_at FROM listings WHERE id='1') fs "
                           "FROM price_history").fetchone()
    assert row["observed_at"] < store._NS_THRESHOLD
    assert abs(row["observed_at"] - row["fs"]) <= 2


def test_migration_converts_nanosecond_history_and_backfills_end_date(db):
    """A file written by v3 must come out queryable, not just readable."""
    store.upsert_listings([(car("1", 100_000), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE price_history SET observed_at=observed_at*1000000000, "
                     "last_observed_at=NULL")
    store._initialized.discard(str(db))   # force the migration path to run again

    with store._connect(db) as conn:
        row = conn.execute("SELECT observed_at, last_observed_at FROM price_history").fetchone()
    assert row["observed_at"] < store._NS_THRESHOLD
    assert row["last_observed_at"] == row["observed_at"]


# ---------- department derivation ----------

@pytest.mark.parametrize(
    "zipcode,expected",
    [("54000", "54"), ("75001", "75"), ("20137", "2A"), ("20250", "2B"),
     ("97400", "974"), ("", None), (None, None), ("x", None)],
)
def test_department_from_zipcode(zipcode, expected):
    assert store.department_from_zipcode(zipcode) == expected


def test_department_comes_from_the_zipcode_not_the_search_scope(db):
    """A sweep of one department returns ads from its neighbours.

    `_extra` in the indexer stamps the swept department onto every listing it
    finds, and leboncoin answers a city query with nearby towns — so a dept-74
    sweep filed Boulogne-sur-Mer (62200) under "74". Querying Haute-Savoie then
    returned buildings 800 km away. The listing's own postal code decides.
    """
    far = car("1")
    far.location = Location(city="Boulogne-sur-Mer", zipcode="62200")
    store.upsert_listings([(far, {**FULL_EXTRA, "department": "74"})], path=db)

    with store._connect(db) as conn:
        row = conn.execute("SELECT department, zipcode FROM listings WHERE id='1'").fetchone()
    assert row["department"] == "62"


def test_the_search_scope_still_fills_in_a_listing_with_no_zipcode(db):
    """Fallback, not override: an ad without a postal code keeps the scope."""
    nowhere = car("2")
    nowhere.location = Location(city="Quelque part", zipcode=None)
    store.upsert_listings([(nowhere, {**FULL_EXTRA, "department": "74"})], path=db)

    with store._connect(db) as conn:
        row = conn.execute("SELECT department FROM listings WHERE id='2'").fetchone()
    assert row["department"] == "74"


# ---------- removal guard ----------

def test_mark_missing_refuses_to_wipe_a_scope_a_partial_sweep_never_covered(db):
    """A 2-page sweep is no evidence that the other 11 000 listings are gone.

    refresh_pool reads ~70 ads per search against 11 553 active for_sale rows in
    one department, and had --mark-missing on by default. Every read path filters
    removed_at, so the first scheduled run would have emptied the map, the
    cohorts and the rankings in one statement.
    """
    old = int(time.time()) - 48 * 3600
    for i in range(40):
        store.upsert_listings([(car(str(i), 10_000 + i), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET last_seen_at=?", (old,))

    # The sweep "saw" 3 of 40 — nowhere near enough to condemn the other 37.
    n = store.mark_missing({"0", "1", "2"}, kind="car", path=db)
    assert n == 0
    with store._connect(db) as conn:
        still = conn.execute(
            "SELECT COUNT(*) c FROM listings WHERE removed_at IS NULL").fetchone()["c"]
    assert still == 40


def test_mark_missing_still_removes_a_plausible_handful(db):
    """The guard must not block the case it exists to permit."""
    old = int(time.time()) - 48 * 3600
    for i in range(40):
        store.upsert_listings([(car(str(i), 10_000 + i), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET last_seen_at=?", (old,))

    # 38 of 40 seen: the 2 absent ones are credibly gone (5 % < 20 % ceiling).
    seen = {str(i) for i in range(40)} - {"7", "19"}
    assert store.mark_missing(seen, kind="car", path=db) == 2
    with store._connect(db) as conn:
        gone = {r["id"] for r in conn.execute(
            "SELECT id FROM listings WHERE removed_at IS NOT NULL")}
    assert gone == {"7", "19"}


def test_mark_missing_spares_listings_seen_in_this_very_pass(db):
    """A listing just upserted is not stale, whatever the seen-set says."""
    store.upsert_listings([(car("1", 10_000), FULL_EXTRA)], path=db)
    assert store.mark_missing(set(), kind="car", path=db) == 0


def test_removal_ceiling_counts_only_active_ads_of_the_swept_kind_and_department(db):
    with store._connect(db) as conn:
        conn.executemany(
            "INSERT INTO listings (id, site, kind, department, first_seen_at, last_seen_at) "
            "VALUES (?, 'test', ?, ?, 1, 1)",
            [(f"{kind}-{dept}-{i}", kind, dept)
             for kind, dept in [("car", "54"), ("car", "57"), ("for_sale", "54")]
             for i in range(5)],
        )
    seen = {"car-54-0", "car-54-1", "car-54-2"}
    # Two missing out of five exceeds 20 %. One missing is exactly the ceiling.
    assert store.mark_missing(seen, kind="car", department="54", path=db) == 0
    seen.add("car-54-3")
    assert store.mark_missing(seen, kind="car", department="54", path=db) == 1
    seen.remove("car-54-3")
    assert store.mark_missing(seen, kind="car", department="54", path=db) == 0  # one of four
    with store._connect(db) as conn:
        gone = [r["id"] for r in conn.execute("SELECT id FROM listings WHERE removed_at IS NOT NULL")]
    assert gone == ["car-54-4"]


# ---------- photos (schema v5) ----------

def _images(db, listing_id: str = "42"):
    import json
    with store._connect(db) as conn:
        raw = conn.execute("SELECT images FROM listings WHERE id=?", (listing_id,)).fetchone()[0]
    return json.loads(raw) if raw else None


def test_photos_are_persisted(db):
    l = car().model_copy(update={"images": ["https://img.leboncoin.fr/a.jpg",
                                            "https://img.leboncoin.fr/b.jpg"]})
    store.upsert_listings([(l, FULL_EXTRA)], path=db)
    assert _images(db) == ["https://img.leboncoin.fr/a.jpg", "https://img.leboncoin.fr/b.jpg"]


def test_a_pass_without_photos_keeps_the_stored_ones(db):
    with_photos = car().model_copy(update={"images": ["https://img.leboncoin.fr/a.jpg"]})
    store.upsert_listings([(with_photos, FULL_EXTRA)], path=db)
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    assert _images(db) == ["https://img.leboncoin.fr/a.jpg"]


def test_photo_list_is_capped(db):
    many = [f"https://img.leboncoin.fr/{i}.jpg" for i in range(store.MAX_IMAGES + 10)]
    store.upsert_listings([(car().model_copy(update={"images": many}), FULL_EXTRA)], path=db)
    assert len(_images(db)) == store.MAX_IMAGES


def test_migration_adds_the_images_column_to_a_v4_file(db):
    import sqlite3
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    raw = sqlite3.connect(db)
    # A v4 file, rebuilt by hand rather than with DROP COLUMN: older SQLite
    # builds (the CI runners') rewrite the CREATE text for that and trip on the
    # schema's comments. The store recreates the view on the next connection.
    cols = [r[1] for r in raw.execute("PRAGMA table_info(listings)") if r[1] != "images"]
    raw.execute("DROP VIEW IF EXISTS price_cuts")
    raw.execute(f"CREATE TABLE v4 AS SELECT {', '.join(cols)} FROM listings")
    raw.execute("DROP TABLE listings")
    raw.execute("ALTER TABLE v4 RENAME TO listings")
    raw.execute("PRAGMA user_version = 4")
    raw.commit()
    raw.close()
    store._initialized.discard(str(db))

    with store._connect(db) as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(listings)")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert "images" in cols
    assert version == store.SCHEMA_VERSION
    assert _images(db) is None


# ---------- v8: publication date, time on market, the market window

def test_posted_at_reads_both_sites_formats():
    # leboncoin: Paris time without an offset (winter: UTC+1).
    assert store.posted_at_seconds("2026-01-02 10:00:00") == 1767344400
    # SeLoger: ISO 8601 with an offset, or Z.
    assert store.posted_at_seconds("2026-01-02T09:00:00Z") == 1767344400
    assert store.posted_at_seconds("2026-01-02T10:00:00+01:00") == 1767344400
    assert store.posted_at_seconds(" 2026-01-02 10:00:00\n") == 1767344400
    # Summer: UTC+2.
    assert store.posted_at_seconds("2026-07-02 10:00:00") == 1782979200
    assert store.posted_at_seconds("hier") is None
    assert store.posted_at_seconds("") is None
    assert store.posted_at_seconds(None) is None


def test_the_publication_date_is_stored_and_kept(db):
    ad = car("p1")
    ad.posted_at = "2026-01-02 10:00:00"
    store.upsert_listings([(ad, FULL_EXTRA)], path=db)
    store.upsert_listings([(car("p1"), FULL_EXTRA)], path=db)  # a page without it
    with store._connect(db) as conn:
        assert conn.execute("SELECT posted_at FROM listings").fetchone()[0] == 1767344400


def test_days_online():
    day = 86400
    assert store.days_online({"posted_at": 0, "first_seen_at": 5 * day,
                              "removed_at": 34 * day}) == 34.0
    # No publication date: from our first sighting.
    assert store.days_online({"first_seen_at": 5 * day, "removed_at": 34 * day}) == 29.0
    # Still online: to now.
    assert store.days_online({"posted_at": 0}, now=2.5 * day) == 2.5
    assert store.days_online({}) is None
    # A publication date of 0 is a date, not a missing one.
    assert store.days_online({"posted_at": 0, "first_seen_at": day}, now=3 * day) == 3.0
    # Rounded to a tenth; a clock behind the start gives 0, not a negative.
    assert store.days_online({"posted_at": 0, "removed_at": 1.26 * day}) == 1.3
    assert store.days_online({"posted_at": 0, "removed_at": 1.24 * day}) == 1.2
    assert store.days_online({"posted_at": 10 * day, "removed_at": 0}) == 0.0
    assert store.days_online({"posted_at": "0", "removed_at": "86400"}) == 1.0
    # A day is 86 400 s exactly: 1000.05 days and a second round up.
    assert store.days_online({"posted_at": 0, "removed_at": 86_404_321}) == 1000.1


def test_days_online_is_unknown_for_an_ad_taken_off_for_want_of_a_photo():
    left = {"posted_at": 0, "removed_at": 5 * 86400}
    assert store.days_online({**left, "check_status": "no_photo"}) is None
    assert store.days_online({**left, "check_status": "missing"}) == 5.0


def test_days_online_reads_the_clock():
    now = time.time()
    assert store.days_online({"posted_at": now - 2 * 86400}) == 2.0


def test_the_market_window_fragment():
    assert store.market_window_sql(400 * 86400) == "(removed_at IS NULL OR removed_at >= 3024000)"
    cutoff = int(store.market_window_sql().split(">= ")[1].rstrip(")"))
    assert abs(cutoff - (time.time() - 365 * 86400)) < 60


def test_the_market_window_keeps_a_year_of_removed_ads(db):
    now = time.time()
    for lid, removed in (("active", None), ("sold-in-spring", now - 200 * 86400),
                         ("sold-two-years-ago", now - 800 * 86400)):
        store.upsert_listings([(car(lid), FULL_EXTRA)], path=db)
        with store._connect(db) as conn:
            conn.execute("UPDATE listings SET removed_at=? WHERE id=?", (removed, lid))
    with store._connect(db) as conn:
        kept = {r[0] for r in conn.execute(
            f"SELECT id FROM listings WHERE {store.market_window_sql(now)}")}  # nosec B608
    assert kept == {"active", "sold-in-spring"}


def test_a_removed_ad_stays_a_comparable_while_recent(db):
    store.upsert_listings([(car("sold", 7000.0), FULL_EXTRA), (car("up"), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='sold'", (int(time.time()),))
    got = {r["id"] for r in store.query_cohort_cars(brand="Renault", path=db)}
    assert got == {"sold", "up"}


def test_a_v7_file_gains_the_v8_columns(tmp_path):
    import sqlite3

    path = tmp_path / "v7.db"
    old = store._SCHEMA
    for col in ("posted_at INTEGER,", "checked_at INTEGER,", "check_status TEXT,",
                "gone_votes INTEGER NOT NULL DEFAULT 0,", "gone_since INTEGER,"):
        old = old.replace(col, "")
    conn = sqlite3.connect(path)
    conn.executescript(old)
    conn.execute("INSERT INTO listings (id, site, first_seen_at, last_seen_at) "
                 "VALUES ('x', 'leboncoin', 1, 1)")
    conn.commit()
    conn.close()
    with store._connect(path) as c:
        r = dict(c.execute("SELECT posted_at, checked_at, check_status, gone_votes, "
                           "gone_since FROM listings").fetchone())
        assert c.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION == 13
    assert r == {"posted_at": None, "checked_at": None, "check_status": None,
                 "gone_votes": 0, "gone_since": None}


def _sweep(path, at, **kw):
    store.sweep_record(site="leboncoin", kind="for_sale", area_kind="city", area_value="nancy",
                       scope="{}", source="search", swept_at=at, path=path, **kw)
    with store._connect(path) as conn:
        return dict(conn.execute("SELECT swept_at, total, scanned, complete, full_at, full_total, "
                                 "full_scanned FROM area_sweeps").fetchone())


def test_a_partial_reading_keeps_the_last_whole_one(db):
    """The daily page of an alert (worker/prices.py) must not erase it."""
    first = _sweep(db, 100, total=60, scanned=35)
    assert (first["complete"], first["full_at"]) == (0, None)
    whole = _sweep(db, 200, total=61, scanned=60, complete=True)
    assert (whole["full_at"], whole["full_total"], whole["full_scanned"]) == (200, 61, 60)
    assert _sweep(db, 300, total=62, scanned=35) == {
        "swept_at": 300, "total": 62, "scanned": 35, "complete": 0,
        "full_at": 200, "full_total": 61, "full_scanned": 60}
    # What the newest whole one did not count is not taken from the one before.
    assert _sweep(db, 400, complete=True)["full_total"] is None


def test_a_v11_file_keeps_its_whole_readings(tmp_path):
    path = tmp_path / "v11.db"
    old = store._SCHEMA
    for column in ("full_at      REAL,", "full_total   INTEGER,", "full_scanned INTEGER,"):
        assert column in old
        old = old.replace(column, "")
    conn = sqlite3.connect(path)
    conn.executescript(old)
    conn.executemany("INSERT INTO area_sweeps (site, kind, area_kind, area_value, scope, swept_at, "
                     "total, scanned, complete, source) VALUES "
                     "('leboncoin', 'for_sale', 'department', ?, '{}', 50, 9, 8, ?, 'indexer')",
                     [("54", 1), ("57", 0)])
    conn.commit()
    conn.close()
    with store._connect(path) as c:
        rows = c.execute("SELECT area_value, full_at, full_total, full_scanned FROM area_sweeps "
                         "ORDER BY area_value").fetchall()
    assert [tuple(r) for r in rows] == [("54", 50, 9, 8), ("57", None, None, None)]


def test_a_removed_flat_stays_in_the_immo_cohort(db):
    def flat(lid: str, price: float, surface: float | None) -> tuple[Listing, dict]:
        return (Listing(site="leboncoin", id=lid, url=f"https://www.leboncoin.fr/ad/{lid}",
                        title="Appartement", price=Money(amount=price),
                        location=Location(city="Nancy", zipcode="54000")),
                {"kind": "for_sale", "property_type": "apartment", "surface": surface})

    store.upsert_listings([flat("sold", 150_000, 60), flat("up", 180_000, 70),
                           flat("no-surface", 90_000, None)], path=db)
    store.upsert_listings([(car("a-car"), FULL_EXTRA)], path=db)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET removed_at=? WHERE id='sold'", (int(time.time()),))
        conn.execute("UPDATE listings SET price=NULL WHERE id='up'")
    got = {r["id"] for r in store.query_cohort_immo(zipcode="54000", path=db)}
    assert got == {"sold"}


def _flats_of(db, towns: dict[str, str | None]) -> None:
    """One flat for sale per id, in the town as its site writes it."""
    store.upsert_listings([
        (Listing(site="leboncoin", id=lid, url=f"https://www.leboncoin.fr/ad/{lid}",
                 title="Appartement", price=Money(amount=150_000.0),
                 location=Location(city=label, zipcode=None)),
         {"kind": "for_sale", "property_type": "apartment", "surface": 60.0,
          "department": "88"})
        for lid, label in towns.items()], path=db)


@pytest.mark.parametrize("typed", [
    "Épinal", "épinal", "Epinal", "EPINAL", "Épinal 88000", "\u00a0epinal ",
])
def test_the_immo_cohort_of_a_town_whatever_the_keyboard_and_the_label(db, typed):
    _flats_of(db, {"plain": "Épinal", "postcode": "Épinal 88000", "district": "ÉPINAL 88000 Centre",
                   "longer": "Épinal-sur-Moselle 88190", "elsewhere": "Remiremont 88200",
                   "nowhere": None})
    got = {r["id"] for r in store.query_cohort_immo(city=typed, path=db)}
    assert got == {"plain", "postcode", "district"}


def test_the_immo_cohort_reads_ligature_hyphens_and_saint_of_a_town(db):
    _flats_of(db, {"oe": "Vandœuvre-lès-Nancy 54500", "st": "Saint-Dié-des-Vosges 88100",
                   "apostrophe": "L'Haÿ-les-Roses"})
    for typed, lid in (("Vandoeuvre les Nancy", "oe"), ("St Dié des Vosges", "st"),
                       ("l’hay les roses", "apostrophe")):
        assert [r["id"] for r in store.query_cohort_immo(city=typed, path=db)] == [lid]


def test_a_town_that_names_nothing_has_no_immo_cohort(db):
    """« - » has no key, and neither has an ad without a town: they are not each other's."""
    _flats_of(db, {"named": "Épinal 88000", "nowhere": None, "blank": " "})
    assert store.query_cohort_immo(city="-", path=db) == []
    assert store.query_cohort_immo(city="-", department="88", path=db) == []
    # The town comes before the department, as it did.
    assert [r["id"] for r in store.query_cohort_immo(
        city="epinal", department="54", path=db)] == ["named"]
    assert {r["id"] for r in store.query_cohort_immo(department="88", path=db)} == {
        "named", "nowhere", "blank"}


# ---------- several programs on one file ----------

def v9_file(path):
    """A file from before `sale_read`, as a new version finds it. Its table is written
    without the column: an older SQLite cannot drop one that follows a comment."""
    last = "    furnished_from_site INTEGER"
    old, new = store._SCHEMA.split(last)
    conn = sqlite3.connect(path)
    conn.executescript(f"{old}{last}{new[new.index(chr(10) + ');'):]}PRAGMA user_version = 9;")
    assert "sale_read" not in {c[1] for c in conn.execute("PRAGMA table_info(listings)")}
    conn.close()


@pytest.mark.parametrize("before", [
    lambda path: None, lambda path: store.upsert_listings([(car(), FULL_EXTRA)], path=path), v9_file,
], ids=["new", "current", "to migrate"])
def test_programs_started_together_all_open_the_file(tmp_path, before):
    """The API, the MCP server and the worker do, at each deployment. Each one used to
    add the column or the view another had just added, and failed."""
    errors = []

    def start(path, barrier):
        barrier.wait()
        try:
            with store._connect(path) as conn:
                conn.execute("SELECT sale_read FROM listings").fetchall()
        except sqlite3.Error as e:
            errors.append(str(e))

    for i in range(25):  # a race: each round only had a chance of failing
        path = tmp_path / f"{i}.db"
        before(path)
        store._initialized.discard(str(path))
        barrier = threading.Barrier(4)
        programs = [threading.Thread(target=start, args=(path, barrier)) for _ in range(4)]
        for program in programs:
            program.start()
        for program in programs:
            program.join()
        with store._connect(path) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    assert errors == []


def test_a_file_that_cannot_change_mode_yet_is_read_all_the_same(db, monkeypatch):
    store.upsert_listings([(car(), FULL_EXTRA)], path=db)
    other = sqlite3.connect(db)
    assert other.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
    other.execute("BEGIN")
    assert other.execute("SELECT count(*) FROM listings").fetchone()[0] == 1  # reading: the mode is locked
    connect = sqlite3.connect
    with monkeypatch.context() as m:
        m.setattr(store.sqlite3, "connect", lambda path, timeout: connect(path, timeout=0))
        with store._connect(db) as conn:
            assert conn.execute("SELECT id FROM listings").fetchone()["id"] == "42"
    other.close()
    with store._connect(db) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_a_migration_cut_short_leaves_the_file_as_it_was(db, monkeypatch):
    v9_file(db)
    with monkeypatch.context() as m:
        m.setattr(store, "_migrate_price_history", lambda conn: 1 / 0)
        with pytest.raises(ZeroDivisionError), store._connect(db):
            pass
    conn = sqlite3.connect(db)
    assert "sale_read" not in {c[1] for c in conn.execute("PRAGMA table_info(listings)")}
    conn.close()
    with store._connect(db) as conn:
        assert "sale_read" in {c[1] for c in conn.execute("PRAGMA table_info(listings)")}


# ---------- the whole text of an ad, and the extract of a page of results ----------

WHOLE = "Immeuble de rapport, au centre.\nToiture à prévoir. Taxe foncière : 2 200 €."


@pytest.mark.parametrize("first, then, kept", [
    # A search page read after the ad's own page says less: the whole text stays.
    ((WHOLE, 1), ("Immeuble de rapport, au centre. Toiture à…", None), (WHOLE, 1)),
    ((WHOLE, 1), ("Immeuble de rapport, au centre. Toiture à...", None), (WHOLE, 1)),
    ((WHOLE, 1), (WHOLE, None), (WHOLE, 1)), ((WHOLE, 1), (None, None), (WHOLE, 1)),
    ((WHOLE, 1), ("", None), (WHOLE, 1)),
    # Its seller rewrote it: the new words, and no longer the whole of them.
    ((WHOLE, 1), ("Prix en baisse ! Immeuble…", None), ("Prix en baisse ! Immeuble…", 0)),
    ((WHOLE, 1), ("Immeuble de rapport X", None), ("Immeuble de rapport X", 0)),
    # The ad's own page completes an extract, or replaces a longer text.
    (("Immeuble de rapport…", None), (WHOLE, 1), (WHOLE, 1)),
    ((WHOLE, None), ("Immeuble de rapport", 1), ("Immeuble de rapport", 1)),
    (("Immeuble de rapport…", None), (WHOLE, None), (WHOLE, 0)),
    ((None, None), ("Immeuble…", None), ("Immeuble…", 0)), ((None, None), (None, None), (None, None)),
])
def test_an_extract_never_replaces_the_whole_text(db, first, then, kept):
    for text, full in (first, then):
        ad = car().model_copy(update={"description": text})
        store.upsert_listings([(ad, {**FULL_EXTRA, **({"full_text": full} if full else {})})], path=db)
    with store._connect(db) as conn:
        assert tuple(conn.execute("SELECT description, full_text FROM listings").fetchone()) == kept


def test_an_address_two_ads_share_is_the_last_seens(db):
    url = car().url
    store.upsert_listings([(car(i).model_copy(update={"url": url}), FULL_EXTRA) for i in "123"], path=db)
    with store._connect(db) as conn:
        for i, seen in (("1", 10), ("2", 30), ("3", 20)):
            conn.execute("UPDATE listings SET last_seen_at=? WHERE id=?", (seen, i))
    assert store.id_at(url, path=db) == "2"
    assert store.id_at("https://x/9", path=db) is None


def test_an_older_file_does_not_know_whose_words_it_holds(tmp_path):
    path = tmp_path / "v9.db"
    v9_file(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO listings (id, site, first_seen_at, last_seen_at, description) "
                 "VALUES ('a', 'leboncoin', 1, 1, 'Immeuble…')")
    conn.commit()
    conn.close()
    store._initialized.discard(str(path))
    with store._connect(path) as c:
        assert tuple(c.execute("SELECT description, full_text FROM listings").fetchone()) == (
            "Immeuble…", None)
