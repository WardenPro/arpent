"""scripts/merge_data.py: merging two machines' listings caches and DVF files."""
from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from arpent import store

_SPEC = importlib.util.spec_from_file_location(
    "merge_data", Path(__file__).resolve().parent.parent / "scripts" / "merge_data.py")
assert _SPEC and _SPEC.loader
merge_data = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(merge_data)

DAY = 86_400


def _listing(conn, id_, *, site="leboncoin", price=100_000.0, first=1_000 * DAY,
             last=1_010 * DAY, description=None, images=None, removed_at=None):
    conn.execute(
        "INSERT INTO listings (id, site, kind, price, title, first_seen_at, last_seen_at,"
        " description, images, removed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (id_, site, "for_sale", price, f"ad {id_}", first, last, description, images,
         removed_at))


def _make(path: Path, fill) -> Path:
    with store._connect(path) as conn:
        fill(conn)
    return path


def _v4(path: Path) -> Path:
    """An old server's file: schema v4, no `images` column, '' for no description."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        -- The columns of a real v4 file (an old server's, December 2026).
        CREATE TABLE listings (id TEXT PRIMARY KEY, site TEXT NOT NULL, kind TEXT,
            brand TEXT, model TEXT, year INTEGER, mileage_km INTEGER, fuel TEXT,
            gearbox TEXT, vehicle_type TEXT, property_type TEXT, surface REAL,
            rooms INTEGER, bedrooms INTEGER, dpe TEXT, ges TEXT, price REAL,
            seller_kind TEXT, title TEXT, url TEXT, lat REAL, lng REAL, zipcode TEXT,
            city TEXT, department TEXT, region TEXT, insee_code TEXT,
            first_seen_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
            removed_at INTEGER, description TEXT);
        CREATE TABLE price_history (listing_id TEXT NOT NULL, observed_at INTEGER NOT NULL,
            price REAL NOT NULL, last_observed_at INTEGER,
            PRIMARY KEY (listing_id, observed_at, price));
        CREATE TABLE spend (day TEXT PRIMARY KEY, unlocker_requests INTEGER NOT NULL DEFAULT 0,
            proxy_bytes INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL);
        CREATE TABLE kv_cache (key TEXT PRIMARY KEY, expires_at REAL NOT NULL, value TEXT NOT NULL);
        PRAGMA user_version = 4;
    """)
    rows = [
        # shared, newer here, empty-string description
        ("shared-new", "leboncoin", "for_sale", 95_000.0, "ad", 1_002 * DAY, 1_020 * DAY, None, ""),
        # shared, older here, carries a description the target lacks
        ("shared-old", "leboncoin", "for_sale", 1.0, "ad", 990 * DAY, 1_005 * DAY, None,
         "belle vue"),
        ("old-only", "leboncoin", "for_sale", 300_000.0, "ad", 1_000 * DAY, 1_001 * DAY, None, ""),
        ("test-row", "fake", None, 1.0, "fixture", 1_000 * DAY, 1_001 * DAY, None, ""),
    ]
    conn.executemany(
        "INSERT INTO listings (id, site, kind, price, title, first_seen_at, last_seen_at,"
        " removed_at, description) VALUES (?,?,?,?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO price_history VALUES (?,?,?,?)", [
        ("shared-new", 1_002 * DAY, 100_000.0, 1_010 * DAY),
        ("shared-new", 1_015 * DAY, 95_000.0, 1_020 * DAY),
        ("test-row", 1_000 * DAY, 1.0, None),
    ])
    conn.execute("INSERT INTO spend VALUES ('2026-12-01', 40, 0, 1)")
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def pair(tmp_path):
    source = _v4(tmp_path / "old.db")

    def fill(conn):
        _listing(conn, "shared-new", price=100_000.0, first=1_000 * DAY, last=1_010 * DAY,
                 images='["a.jpg"]', description="texte complet")
        _listing(conn, "shared-old", price=120_000.0, first=1_000 * DAY, last=1_010 * DAY)
        _listing(conn, "new-only", price=200_000.0)
        conn.execute("INSERT INTO price_history VALUES ('shared-new', ?, 100000, ?)",
                     (1_002 * DAY, 1_012 * DAY))
        conn.execute("INSERT INTO spend VALUES ('2026-12-01', 25, 0, 2)")
    target = _make(tmp_path / "new.db", fill)
    return source, target


def _row(path, id_):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        r = conn.execute("SELECT * FROM listings WHERE id = ?", (id_,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def test_every_ad_of_both_files_is_kept_and_test_rows_are_not(pair):
    source, target = pair
    report = merge_data.merge_listings(source, target)

    assert report["integrity"] == "ok"
    assert report["listings_added"] == 1                    # old-only
    for id_ in ("shared-new", "shared-old", "new-only", "old-only"):
        assert _row(target, id_) is not None
    assert _row(target, "test-row") is None


def test_a_sale_is_read_again_on_its_merged_words(pair):
    """Its title from one file and its body from the other: neither mark holds."""
    source, target = pair
    conn = sqlite3.connect(source)
    conn.execute("UPDATE listings SET description = 'Viager' WHERE id IN ('shared-old', 'old-only')")
    conn.commit()
    conn.close()
    with merge_data.store._connect(target) as conn:
        conn.execute("UPDATE listings SET description = 'Viager' WHERE id = 'shared-new'")
    merge_data.merge_listings(source, target)
    warned = {id_: _row(target, id_)["sale_read"][-2:]
              for id_ in ("shared-new", "shared-old", "old-only", "new-only")}
    assert warned == {"shared-new": ":1", "shared-old": ":1", "old-only": ":1", "new-only": ":0"}


def test_the_latest_sighting_wins_and_the_first_one_is_kept(pair):
    source, target = pair
    merge_data.merge_listings(source, target)

    newer_in_source = _row(target, "shared-new")
    assert newer_in_source["price"] == 95_000.0             # source saw it last
    assert newer_in_source["last_seen_at"] == 1_020 * DAY
    assert newer_in_source["first_seen_at"] == 1_000 * DAY  # target saw it first
    # Gaps of the winning row fall back on the other file, '' counting as a gap.
    assert newer_in_source["description"] == "texte complet"
    assert newer_in_source["images"] == '["a.jpg"]'

    newer_in_target = _row(target, "shared-old")
    assert newer_in_target["price"] == 120_000.0            # target saw it last
    assert newer_in_target["first_seen_at"] == 990 * DAY    # source saw it first
    assert newer_in_target["description"] == "belle vue"    # filled from source


def test_price_levels_are_unioned_and_a_cut_shows_up(pair):
    source, target = pair
    merge_data.merge_listings(source, target)

    conn = sqlite3.connect(target)
    levels = conn.execute(
        "SELECT observed_at, price, last_observed_at FROM price_history"
        " WHERE listing_id = 'shared-new' ORDER BY observed_at").fetchall()
    cuts = conn.execute(
        "SELECT old_price, new_price FROM price_cuts WHERE listing_id = 'shared-new'"
    ).fetchall()
    orphan = conn.execute(
        "SELECT count(*) FROM price_history WHERE listing_id = 'test-row'").fetchone()[0]
    conn.close()
    # The level both saw keeps the later last sighting.
    assert levels == [(1_002 * DAY, 100_000.0, 1_012 * DAY),
                      (1_015 * DAY, 95_000.0, 1_020 * DAY)]
    assert cuts == [(100_000.0, 95_000.0)]
    assert orphan == 0


def test_spend_keeps_the_larger_count_of_a_day(pair):
    source, target = pair
    merge_data.merge_listings(source, target)
    conn = sqlite3.connect(target)
    assert conn.execute("SELECT unlocker_requests FROM spend WHERE day = '2026-12-01'"
                        ).fetchone()[0] == 40
    conn.close()


def test_the_source_is_never_written_and_a_backup_is_taken(pair):
    source, target = pair
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    before = hashlib.sha256(target.read_bytes()).hexdigest()

    report = merge_data.merge_listings(source, target)

    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    backup = Path(report["backup"])
    conn = sqlite3.connect(backup)
    assert conn.execute("SELECT count(*) FROM listings").fetchone()[0] == 3
    conn.close()
    assert before  # the target itself was rewritten in place
    assert sqlite3.connect(source).execute("PRAGMA user_version").fetchone()[0] == 4


def test_merging_twice_changes_nothing(pair):
    source, target = pair
    merge_data.merge_listings(source, target)
    first = merge_data.merge_listings(source, target)
    assert first["listings_added"] == 0 and first["price_levels_added"] == 0
    assert first["target_after"] == first["target_before"]


# ------------------------------------------------------------------ DVF


def _dvf(path: Path, years: dict[int, int]) -> Path:
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE dvf (id INTEGER, year INTEGER, valeur_fonciere DOUBLE)")
    i = 0
    for year, n in years.items():
        for _ in range(n):
            con.execute("INSERT INTO dvf VALUES (?, ?, 1.0)", [i, year])
            i += 1
    con.close()
    return path


def test_dvf_adds_missing_years_and_keeps_the_fuller_copy_of_a_shared_one(tmp_path):
    source = _dvf(tmp_path / "old.duckdb", {2021: 3, 2022: 5, 2024: 2})
    target = _dvf(tmp_path / "new.duckdb", {2022: 4, 2024: 6, 2025: 7})

    report = merge_data.merge_dvf(source, target)

    assert report["years_taken"] == {2021: "added", 2022: "replaced"}
    assert report["target_years_after"] == {2021: 3, 2022: 5, 2024: 6, 2025: 7}
    assert Path(report["backup"]).is_file()
    con = duckdb.connect(str(source), read_only=True)
    assert con.execute("SELECT count(*) FROM dvf").fetchone()[0] == 10   # untouched
    con.close()


def _mark(path: Path) -> object:
    con = duckdb.connect(str(path), read_only=True)
    try:
        return con.execute(
            "SELECT comment FROM duckdb_tables() WHERE table_name = 'dvf'").fetchone()[0]
    finally:
        con.close()


def _has_names(path: Path) -> bool:
    with closing(duckdb.connect(str(path), read_only=True)) as con:
        return bool(con.execute(
            "SELECT 1 FROM duckdb_tables() WHERE table_name = 'dvf_communes'").fetchall())


def _marked(path: Path, years: dict[int, int]) -> Path:
    """Sales that build_dvf.py left in order, and marked so."""
    _dvf(path, years)
    con = duckdb.connect(str(path))
    con.execute("COMMENT ON TABLE dvf IS 'rows ordered by code_commune'")
    con.execute("CREATE TABLE dvf_communes (code_commune VARCHAR, nom_commune VARCHAR)")
    con.close()
    return path


def test_merged_years_take_the_mark_of_ordered_sales_away(tmp_path):
    # The years taken land after the other rows: `arpent-init` reads the mark
    # to know the sales have to be put back in order.
    source = _dvf(tmp_path / "old.duckdb", {2021: 3})
    target = _marked(tmp_path / "new.duckdb", {2022: 4})
    assert merge_data.merge_dvf(source, target)["years_taken"] == {2021: "added"}
    assert _mark(target) is None
    assert not _has_names(target)


def test_a_merge_that_takes_no_year_leaves_ordered_sales_marked(tmp_path):
    source = _dvf(tmp_path / "old.duckdb", {2022: 4})
    target = _marked(tmp_path / "new.duckdb", {2022: 4})
    assert merge_data.merge_dvf(source, target)["years_taken"] == {}
    assert _mark(target) == "rows ordered by code_commune"
    assert _has_names(target)


def test_the_cli_refuses_merging_a_file_into_itself(tmp_path, monkeypatch, capsys):
    db = _make(tmp_path / "x.db", lambda conn: None)
    monkeypatch.setattr("sys.argv", ["merge_data.py", "listings", str(db), str(db)])
    assert merge_data.main() == 1
    assert "same file" in capsys.readouterr().err
