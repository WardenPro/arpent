"""Offline tests of the shops, health and stops reference (docker/dvf/build_places.py).

Nothing is downloaded: the BPE is a small Parquet file written here with the
real file's column names and codes (BPE 2025), Overpass answers come from
stubs in the real JSON shape.
"""
from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import duckdb
import pytest

from .pois_world import _load

build_places = _load("build_places")

# TYPEQU, APET, QUALITE_XY, NOMRS, CNOMRS, LATITUDE, LONGITUDE
BPE = [
    ("D265", "8621Z", "B", "AGATHE DUVAL, MÉDECIN", "CABINET DU DR AGATHE DUVAL", 48.58794, -0.3598),
    ("D307", "4773Z", "B", "SELARL PHARMACIE DES ANDAINES", "", 48.58635, -0.36415),
    ("B105", "4711D", "B", "DESCOU", "INTERMARCHE", 48.58675, -0.36634),
    ("B104", "4711F", "A", "FER.MA.DIS", None, 48.57577, -0.36969),
    ("B207", "1071C", "B", "MARTIN DOMINIQUE", "", 48.59051, -0.35752),
    # A « multi-commerce » store filed with the supermarkets: no food, out.
    ("B105", "4711E", "B", "ACTION FRANCE", "ACTION", 48.57474, -0.36733),
    # A department store filed with the hypermarkets: out.
    ("B104", "4719A", "B", "GALERIES", None, 48.57, -0.36),
    # Placed at the town hall (« Mauvaise »), or not at all: out.
    ("B207", "1071C", "M", "HARDOUIN FREDERIC", "", 48.52659, -0.36716),
    ("D307", "4773Z", "_Z", "PHARMACIE SANS POINT", "", None, None),
    # Another kind of equipment: out.
    ("D277", "8623Z", "B", "DENTISTE", "", 48.59, -0.36),
]


def write_bpe(path: Path, rows: list[tuple] = BPE) -> Path:
    con = duckdb.connect()
    con.execute("CREATE TABLE bpe (TYPEQU VARCHAR, APET VARCHAR, QUALITE_XY VARCHAR, "
                "NOMRS VARCHAR, CNOMRS VARCHAR, LATITUDE DOUBLE, LONGITUDE DOUBLE)")
    con.executemany("INSERT INTO bpe VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute("COPY bpe TO ? (FORMAT parquet)", [str(path)])
    con.close()
    return path


# One region's answer: a bus stop, a tram stop that buses share, a metro
# station mapped as a way, and the traps (no position, a zeroed one).
ELEMENTS = [
    {"type": "node", "id": 1, "lat": 48.69, "lon": 6.18,
     "tags": {"highway": "bus_stop", "name": "Mairie"}},
    {"type": "node", "id": 2, "lat": 48.691, "lon": 6.181,
     "tags": {"highway": "bus_stop", "railway": "tram_stop", "name": "Gare  Thiers"}},
    {"type": "way", "id": 3, "center": {"lat": 48.85, "lon": 2.35},
     "tags": {"railway": "station", "station": "subway", "name": "Châtelet"}},
    {"type": "node", "id": 4, "lat": 48.7, "lon": 6.2, "tags": {"highway": "bus_stop"}},
    {"type": "relation", "id": 5, "tags": {"station": "subway"}},
    {"type": "node", "id": 6, "lat": 0, "lon": 0, "tags": {"highway": "bus_stop"}},
    "not an element",
]


def stops(query: str) -> list:
    """Every region answers the same few stops."""
    return ELEMENTS


def no_stops(query: str) -> None:
    return None


def db_with_dvf(tmp_path: Path) -> Path:
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    return db


# ------------------------------------------------------------------ names

@pytest.mark.parametrize("raw,expected", [
    ("SELARL PHARMACIE DES ANDAINES", "Pharmacie Des Andaines"),
    ("PHARMACIE D HAUTVIE SARL", "Pharmacie D Hautvie"),
    ("S.A.R.L. FOURNIL", "S.A.R.L. Fournil"),       # dotted forms are not stripped
    ("SAS", "Sas"),                                  # a name never ends up empty
    ("Boulangerie Ange", "Boulangerie Ange"),        # mixed case: left as is
    ("  L'ÉPI   FERTOIS ", "L'Épi Fertois"),
    ("", None),
    (None, None),
])
def test_display_name(raw, expected):
    assert build_places.display_name(raw) == expected


# -------------------------------------------------------------------- BPE

def test_bpe_keeps_the_four_kinds_well_placed(tmp_path):
    rows = build_places.bpe_rows(duckdb.connect(), write_bpe(tmp_path / "bpe.parquet"))
    assert sorted(rows) == sorted([
        ("bpe", "doctor", "Cabinet Du Dr Agathe Duval", 48.58794, -0.3598),
        ("bpe", "pharmacy", "Pharmacie Des Andaines", 48.58635, -0.36415),
        ("bpe", "supermarket", "Intermarche", 48.58675, -0.36634),
        ("bpe", "supermarket", "Fer.Ma.Dis", 48.57577, -0.36969),
        ("bpe", "bakery", "Martin Dominique", 48.59051, -0.35752),
    ])


def test_bpe_drops_a_point_off_the_map(tmp_path):
    rows = [("D307", "4773Z", "B", "PHARMACIE", "", 0.0, 0.0),
            ("D307", "4773Z", "B", "PHARMACIE", "", 48.5, 300.0)]
    path = write_bpe(tmp_path / "bpe.parquet", rows)
    assert build_places.bpe_rows(duckdb.connect(), path) == []


# -------------------------------------------------------------------- OSM

def test_a_stop_is_the_best_mode_it_serves():
    assert build_places.stop_kind({"station": "subway", "railway": "station"}) == "metro_station"
    assert build_places.stop_kind({"railway": "tram_stop", "highway": "bus_stop"}) == "tram_stop"
    assert build_places.stop_kind({"highway": "bus_stop"}) == "bus_stop"


def test_stop_rows_read_nodes_and_centres_and_skip_the_traps():
    assert list(build_places.stop_rows(ELEMENTS)) == [
        ("osm", "bus_stop", "Mairie", 48.69, 6.18),
        ("osm", "tram_stop", "Gare Thiers", 48.691, 6.181),
        ("osm", "metro_station", "Châtelet", 48.85, 2.35),
        ("osm", "bus_stop", None, 48.7, 6.2),
    ]


def test_the_query_asks_one_region_for_the_three_modes():
    q = build_places.stops_query("FR-972")
    assert '["ISO3166-2"="FR-972"]' in q and '["admin_level"="4"]' in q
    assert all(tag in q for tag in ('["highway"="bus_stop"]', '["railway"="tram_stop"]',
                                    '["station"="subway"]'))
    assert q.startswith("[out:json]") and q.endswith("out center tags;")


def test_every_region_is_asked_once():
    asked: list[str] = []

    def fetch(query: str) -> list:
        asked.append(query)
        return []

    assert build_places.osm_rows(fetch) == []
    assert len(asked) == len(build_places.REGIONS) == 18
    assert len(set(asked)) == 18


def test_one_region_missing_and_no_stops_are_written():
    calls: list[str] = []

    def fetch(query: str):
        calls.append(query)
        return None if len(calls) == 3 else ELEMENTS

    assert build_places.osm_rows(fetch) is None
    assert len(calls) == 3            # gave up at the first region that failed


A, B, C = (f"https://{h}.example/api/interpreter" for h in "abc")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener(answers: list):
    sent: list = []

    def opener(req, timeout):
        sent.append(req.full_url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(json.dumps(answer).encode())

    return opener, sent


def test_overpass_falls_through_the_mirrors_and_rejects_a_partial_answer():
    opener, sent = _opener([
        urllib.error.URLError("reset"),
        {"elements": [], "remark": "runtime error: Query timed out in \"query\""},
        {"elements": ELEMENTS[:1]},
    ])
    out = build_places.overpass("q", urls=[A, B, C], opener=opener, sleep=lambda s: None)
    assert out == ELEMENTS[:1] and sent == [A, B, C]


def test_overpass_gives_up_after_its_retries_and_waits_between_rounds():
    waits: list[float] = []
    opener, sent = _opener([urllib.error.URLError("down")] * 4 + [{"no": "elements"}] * 2)
    out = build_places.overpass("q", urls=[A, B], retries=3, pause_s=10.0,
                                opener=opener, sleep=waits.append)
    assert out is None and len(sent) == 6
    courtesy = build_places.COURTESY_S
    assert waits == [courtesy, courtesy, 10.0, courtesy, courtesy, 20.0, courtesy, courtesy]


def test_a_harmless_remark_is_an_answer():
    opener, _ = _opener([{"elements": [], "remark": "note: nothing special"}])
    assert build_places.overpass("q", urls=[A], opener=opener, sleep=lambda s: None) == []


# ------------------------------------------------------------------ write

def test_write_replaces_one_source_and_keeps_the_other():
    con = duckdb.connect()
    assert build_places.write(con, "bpe", [("bpe", "bakery", 'Le "Fournil", d\'Or', 48.1, 2.2),
                                           ("bpe", "doctor", None, 48.0, 2.0)], "u1") == 2
    assert build_places.write(con, "osm", [("osm", "bus_stop", "Mairie", 47.0, 1.0)], "u2") == 1
    assert build_places.write(con, "bpe", [("bpe", "pharmacy", "P", 46.0, 3.0)], "u3") == 1
    assert build_places.write(con, "osm", [], "u4") == 0      # empty: untouched
    assert sorted(con.execute("SELECT * FROM ref_places").fetchall()) == [
        ("bpe", "pharmacy", "P", 46.0, 3.0), ("osm", "bus_stop", "Mairie", 47.0, 1.0)]
    assert sorted(con.execute("SELECT source, url, rows FROM ref_places_meta").fetchall()) == [
        ("bpe", "u3", 1), ("osm", "u2", 1)]


def test_write_keeps_quotes_commas_and_missing_names():
    con = duckdb.connect()
    rows = [("bpe", "bakery", 'Le "Fournil", d\'Or', 48.1, 2.2), ("bpe", "doctor", None, 48.0, 2.0)]
    build_places.write(con, "bpe", rows)
    assert sorted(con.execute("SELECT * FROM ref_places").fetchall(),
                  key=lambda r: r[3]) == sorted(rows, key=lambda r: r[3])


def test_write_sorts_by_position():
    con = duckdb.connect()
    build_places.write(con, "osm", [("osm", "bus_stop", "n", 49.0, 1.0),
                                    ("osm", "bus_stop", "s", 43.0, 5.0),
                                    ("osm", "bus_stop", "m", 46.0, 3.0)])
    assert [r[0] for r in con.execute("SELECT name FROM ref_places").fetchall()] == ["s", "m", "n"]


def test_a_failed_write_leaves_the_previous_rows():
    con = duckdb.connect()
    build_places.write(con, "bpe", [("bpe", "pharmacy", "P", 46.0, 3.0)])
    with pytest.raises(duckdb.Error):
        build_places.write(con, "bpe", [("bpe", "pharmacy", "P", "not a latitude", 3.0)])
    assert con.execute("SELECT name FROM ref_places").fetchall() == [("P",)]


# ------------------------------------------------------------------ build

def test_build_writes_both_sources(tmp_path):
    db = db_with_dvf(tmp_path)
    bpe = write_bpe(tmp_path / "bpe.parquet")
    assert build_places.build(db, bpe_file=bpe, fetch_stops=stops) == 0
    con = duckdb.connect(str(db))
    counts = dict(con.execute("SELECT kind, count(*) FROM ref_places GROUP BY kind").fetchall())
    regions = len(build_places.REGIONS)
    assert counts == {"doctor": 1, "pharmacy": 1, "supermarket": 2, "bakery": 1,
                      "bus_stop": 2 * regions, "tram_stop": regions, "metro_station": regions}
    meta = dict(con.execute("SELECT source, url FROM ref_places_meta").fetchall())
    assert meta == {"bpe": str(bpe), "osm": "overpass"}


def test_build_downloads_the_bpe_when_no_file_is_given(tmp_path):
    db = db_with_dvf(tmp_path)
    source = write_bpe(tmp_path / "bpe.parquet")
    got: list[str] = []

    def fetch_file(url: str, dest: Path) -> bool:
        got.append(url)
        dest.write_bytes(source.read_bytes())
        return True

    assert build_places.build(db, fetch_file=fetch_file, fetch_stops=stops) == 0
    assert got == [build_places.BPE_URL]


def test_a_source_down_keeps_its_previous_rows(tmp_path):
    db = db_with_dvf(tmp_path)
    build_places.build(db, bpe_file=write_bpe(tmp_path / "bpe.parquet"), fetch_stops=stops)

    def unreadable(url: str, dest: Path) -> bool:
        dest.write_bytes(b"not parquet")
        return True

    assert build_places.build(db, fetch_file=unreadable, fetch_stops=no_stops) == 1
    assert build_places.build(db, fetch_file=lambda url, dest: False, fetch_stops=no_stops) == 1
    con = duckdb.connect(str(db))
    assert dict(con.execute("SELECT source, count(*) FROM ref_places GROUP BY 1").fetchall()) == {
        "bpe": 5, "osm": 4 * len(build_places.REGIONS)}


def test_main(tmp_path, monkeypatch):
    db = db_with_dvf(tmp_path)
    assert build_places.main([str(tmp_path / "absent.duckdb")]) == 1
    monkeypatch.setattr(build_places, "overpass", stops)
    bpe = write_bpe(tmp_path / "bpe.parquet")
    assert build_places.main([str(db), "--bpe-file", str(bpe)]) == 0
    monkeypatch.setattr(build_places, "overpass", no_stops)
    assert build_places.main([str(db), "--bpe-file", str(bpe)]) == 1


def test_download_streams_to_the_file_and_retries(tmp_path):
    answers: list = [urllib.error.URLError("reset"), _Response(b"x" * (3 << 20))]

    def opener(req, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    dest = tmp_path / "f"
    assert build_places.download(A, dest, pause_s=0, opener=opener) is True
    assert dest.stat().st_size == 3 << 20
    assert build_places.download(A, dest, retries=2, pause_s=0,
                                 opener=lambda r, timeout: (_ for _ in ()).throw(OSError())) is False
