"""Distances to the nearest station and school: computing, storing, catching up.

The reference is the one `tests/pois_world.py` writes through the builder,
laid out at known distances from `ORIGIN`.
"""
from __future__ import annotations

import json
import sqlite3
import time

import duckdb
import pytest
from hypothesis import given, settings, strategies as st

from arpent import opendata, proximity, store
from arpent.schemas import Listing, Location, Money

from .hypothesis_profiles import examples
from .pois_world import (
    COLLEGE_M,
    LYCEE_M,
    MATERNELLE_ONLY_M,
    ORIGIN,
    PRIMARY_M,
    STATION_M,
    east,
    north,
    write_reference,
)


@pytest.fixture
def reference_db(tmp_path, monkeypatch):
    """A DVF file holding only the reference, in use as `opendata.DVF_DB_PATH`."""
    db = tmp_path / "dvf.duckdb"
    write_reference(db)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    yield db
    proximity._cached = (None, None)


@pytest.fixture
def ref(reference_db):
    found = proximity.reference()
    assert found is not None
    return found


# ------------------------------------------------------------------ grid

def test_distances_from_the_origin(ref):
    d = ref.distances(*ORIGIN)
    assert d["station_m"] == pytest.approx(STATION_M, abs=2)
    assert d["station_name"] == "Nancy-Ville"
    assert d["maternelle_m"] == pytest.approx(MATERNELLE_ONLY_M, abs=2)
    assert d["elementaire_m"] == pytest.approx(PRIMARY_M, abs=2)
    assert d["college_m"] == pytest.approx(COLLEGE_M, abs=2)
    assert d["lycee_m"] == pytest.approx(LYCEE_M, abs=2)
    # « École »: the nearest maternelle or élémentaire.
    assert d["ecole_m"] == d["maternelle_m"]
    assert all(isinstance(d[c], int) for c in proximity.DISTANCE_COLUMNS)


def test_nothing_beyond_25_km(ref):
    # Lyon: no station or school of the reference within reach.
    d = ref.distances(45.76, 4.83)
    assert all(d[c] is None for c in (*proximity.DISTANCE_COLUMNS, "station_name"))
    # Strasbourg's lycée is in the reference, the rest is not.
    d = ref.distances(48.58, 7.75)
    assert d["lycee_m"] == 0 and d["station_m"] is None and d["ecole_m"] is None


@pytest.mark.parametrize("metres,found", [(24_900, True), (25_100, False)])
def test_the_bound_is_inclusive_to_the_metre(metres, found):
    grid = proximity.Grid.of([(*north(metres), "x")])
    got = grid.nearest(*ORIGIN)
    assert (got is not None) is found


def test_an_empty_grid_finds_nothing():
    assert proximity.Grid().nearest(*ORIGIN) is None


points = st.lists(st.tuples(st.floats(47.5, 49.5), st.floats(5.0, 7.5)), min_size=1, max_size=60)


@given(points, st.floats(47.5, 49.5), st.floats(5.0, 7.5))
@settings(max_examples=examples(150), deadline=None)
def test_the_grid_finds_what_brute_force_finds(pts, lat, lng):
    """Property: the ring search returns the true nearest point within reach."""
    grid = proximity.Grid.of([(a, b, f"p{i}") for i, (a, b) in enumerate(pts)])
    best = min(proximity.distance_m(lat, lng, a, b) for a, b in pts)
    got = grid.nearest(lat, lng)
    if best > proximity.MAX_M:
        assert got is None
    else:
        assert got is not None and got[0] == pytest.approx(best)


# ------------------------------------------------------------- reference

def test_no_dvf_file_no_reference(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    assert proximity.reference() is None


def test_a_dvf_file_built_before_the_reference_has_none(tmp_path, monkeypatch):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).execute("CREATE TABLE dvf (x INTEGER)").close()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    assert proximity.reference() is None


def test_an_unreadable_file_is_no_reference(tmp_path, monkeypatch):
    db = tmp_path / "dvf.duckdb"
    db.write_text("not a database")
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    assert proximity.reference() is None


def test_the_reference_is_cached_until_the_file_changes(reference_db, monkeypatch):
    first = proximity.reference()
    assert proximity.reference() is first
    calls = []
    monkeypatch.setattr(proximity, "load", lambda path: calls.append(path))
    import os
    st_ = os.stat(reference_db)
    os.utime(reference_db, ns=(st_.st_atime_ns, st_.st_mtime_ns + 10**9))
    assert proximity.reference() is None and calls == [str(reference_db)]


def test_fill_skips_cars_and_ads_without_a_point(ref):
    rows = [{"kind": "for_sale", "lat": ORIGIN[0], "lng": ORIGIN[1]},
            {"kind": "car", "lat": ORIGIN[0], "lng": ORIGIN[1]},
            {"kind": "for_rent", "lat": None, "lng": None}]
    assert proximity.fill(rows, now=123, ref=ref) == 1
    assert rows[0]["proximity_at"] == 123 and rows[0]["station_name"] == "Nancy-Ville"
    assert "station_m" not in rows[1] and "station_m" not in rows[2]


def test_fill_without_reference_leaves_the_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    rows = [{"kind": "for_sale", "lat": ORIGIN[0], "lng": ORIGIN[1]}]
    assert proximity.fill(rows) == 0
    assert rows == [{"kind": "for_sale", "lat": ORIGIN[0], "lng": ORIGIN[1]}]


# ---------------------------------------------------------------- store

def _ad(lid: str, point=ORIGIN) -> Listing:
    return Listing(
        id=lid, site="leboncoin", title="Appartement", url=f"https://example.test/{lid}",
        price=Money(amount=150_000),
        location=Location(city="Nancy", zipcode="54000", lat=point[0], lng=point[1]),
    )


def _row(db, lid):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (lid,)).fetchone()
    conn.close()
    return dict(row)


def test_indexing_fills_the_distances(reference_db, tmp_path):
    db = tmp_path / "listings.db"
    store.upsert_listings([(_ad("a"), {"kind": "for_sale"}),
                           (_ad("far", (45.76, 4.83)), {"kind": "for_sale"}),
                           (_ad("car"), {"kind": "car"})], path=db)
    row = _row(db, "a")
    assert row["station_m"] == pytest.approx(STATION_M, abs=2)
    assert row["ecole_m"] == pytest.approx(MATERNELLE_ONLY_M, abs=2)
    assert row["proximity_at"] >= int(time.time()) - 5
    far = _row(db, "far")
    assert far["station_m"] is None and far["proximity_at"] is not None
    assert _row(db, "car")["proximity_at"] is None


def test_mixed_updates_bind_the_right_values_with_and_without_distances(reference_db, tmp_path):
    db = tmp_path / "listings.db"
    store.upsert_listings([(_ad("car"), {"kind": "car"}),
                           (_ad("flat", (45.76, 4.83)), {"kind": "for_sale"})], path=db)
    store.upsert_listings([(_ad("flat"), {"kind": "for_sale", "rooms": 3}),
                           (_ad("car"), {"kind": "car", "mileage_km": 42000})], path=db)
    flat, car = _row(db, "flat"), _row(db, "car")
    assert flat["rooms"] == 3 and flat["station_name"] == "Nancy-Ville"
    assert car["mileage_km"] == 42000 and car["proximity_at"] is None


def test_an_update_without_reference_keeps_the_distances(reference_db, tmp_path, monkeypatch):
    db = tmp_path / "listings.db"
    store.upsert_listings([(_ad("a"), {"kind": "for_sale"})], path=db)
    before = _row(db, "a")
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    store.upsert_listings([(_ad("a"), {"kind": "for_sale"})], path=db)
    after = _row(db, "a")
    assert after["station_m"] == before["station_m"]
    assert after["proximity_at"] == before["proximity_at"]


def test_a_failing_reference_never_loses_an_ad(tmp_path, monkeypatch):
    def boom(rows, **kw):
        raise RuntimeError("reference broken")

    monkeypatch.setattr(proximity, "fill", boom)
    db = tmp_path / "listings.db"
    out = store.upsert_listings([(_ad("a"), {"kind": "for_sale"})], path=db)
    assert out["inserted"] == 1
    assert _row(db, "a")["station_m"] is None


def test_an_old_cache_gains_the_columns(tmp_path):
    """A v6 file (no distance column): the migration adds them, NULL."""
    db = tmp_path / "listings.db"
    conn = sqlite3.connect(db)
    schema = store._SCHEMA.split("-- Straight-line distances")[0].rstrip().rstrip(",") + "\n);"
    conn.executescript(schema[: schema.index(");") + 2])
    conn.execute("INSERT INTO listings (id, site, first_seen_at, last_seen_at, lat, lng, kind) "
                  "VALUES ('old', 'leboncoin', 1, 1, ?, ?, 'for_sale')", ORIGIN)
    conn.execute("PRAGMA user_version = 6")
    conn.commit()
    assert "station_m" not in {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    conn.close()
    store._initialized.discard(str(db))
    with store._connect(db) as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(listings)")}
        version = c.execute("PRAGMA user_version").fetchone()[0]
    assert set(proximity.COLUMNS) <= cols
    assert version == store.SCHEMA_VERSION >= 7
    assert _row(db, "old")["station_m"] is None


# ------------------------------------------------------------- backfill

def _seed(db, n_near=3):
    """Ads cached before the distances existed: NULL everywhere."""
    with store._connect(db) as conn:
        now = int(time.time())
        rows = [(f"near{i}", "for_sale", *east(100 * i), now - i) for i in range(n_near)]
        rows += [("lyon", "for_rent", 45.76, 4.83, now - 10),
                 ("car", "car", *ORIGIN, now - 11),
                 ("nowhere", "for_sale", None, None, now - 12)]
        conn.executemany(
            "INSERT INTO listings (id, site, kind, lat, lng, first_seen_at, last_seen_at) "
            "VALUES (?, 'leboncoin', ?, ?, ?, 0, ?)", rows)


def test_backfill_is_bounded_and_idempotent(ref, tmp_path):
    db = tmp_path / "listings.db"
    _seed(db)
    assert proximity.backfill(db, limit=2, ref=ref) == {"seen": 2, "filled": 2, "unresolved": 0}
    assert proximity.backfill(db, ref=ref) == {"seen": 2, "filled": 1, "unresolved": 1}
    # Done: a third pass reads nothing; the car and the ad without a point never.
    assert proximity.backfill(db, ref=ref) == {"seen": 0, "filled": 0, "unresolved": 0}
    assert _row(db, "car")["proximity_at"] is None
    assert _row(db, "near0")["college_m"] == pytest.approx(
        proximity.distance_m(*ORIGIN, *north(COLLEGE_M)), abs=1)


def test_backfill_writes_a_batch_at_a_time(ref, tmp_path, monkeypatch):
    batches = []
    real = proximity._write

    def write(db, pending):
        batches.append([row[-1] for row in pending])
        real(db, pending)

    monkeypatch.setattr(proximity, "_write", write)
    db = tmp_path / "listings.db"
    _seed(db)
    with store._connect(db) as conn:
        # Far from everything, like « lyon »: two ads with nothing within reach.
        conn.execute("INSERT INTO listings (id, site, kind, lat, lng, first_seen_at, last_seen_at)"
                     " VALUES ('brest', 'leboncoin', 'for_sale', 48.39, -4.49, 0, 1)")
    assert proximity.backfill(db, ref=ref, batch=2) == {"seen": 5, "filled": 3, "unresolved": 2}
    assert batches == [["near0", "near1"], ["near2", "lyon"], ["brest"]]
    assert _row(db, "near2")["station_m"] is not None


def test_refresh_does_them_again_oldest_first(ref, tmp_path):
    db = tmp_path / "listings.db"
    _seed(db, n_near=2)
    proximity.backfill(db, ref=ref)
    with store._connect(db) as conn:
        conn.execute("UPDATE listings SET proximity_at = 1, station_m = 1 WHERE id = 'near1'")
    out = proximity.backfill(db, limit=1, refresh=True, ref=ref)
    assert out == {"seen": 1, "filled": 1, "unresolved": 0}
    assert _row(db, "near1")["station_m"] > 1


def test_backfill_without_reference_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(proximity, "_cached", (None, None))
    db = tmp_path / "listings.db"
    _seed(db)
    assert proximity.backfill(db) == {"seen": 0, "filled": 0, "unresolved": 0}
    assert _row(db, "near0")["proximity_at"] is None


def test_main_prints_the_report(reference_db, tmp_path, capsys):
    db = tmp_path / "listings.db"
    _seed(db, n_near=1)
    assert proximity.main(["--db", str(db), "--limit", "10"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        "seen": 2, "filled": 1, "unresolved": 1}
    assert proximity.main(["--db", str(db), "--refresh"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["seen"] == 2
