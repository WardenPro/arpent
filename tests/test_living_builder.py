"""Offline tests of the living conditions reference (docker/dvf/build_living.py).

Nothing is downloaded: the two national files are small Parquet files written
by tests/living_world.py with the real column names and codes.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import duckdb
import pytest

from .living_world import (
    ARRONDISSEMENT,
    INDICATORS,
    NO_EQUIPMENT,
    SAFETY_FILE_URL,
    VILLAGE,
    A,
    B,
    C,
    D,
    bpe_rows,
    build_db,
    build_living,
    safety_rows,
    write_bpe,
    write_safety,
)


def rows(db: Path, sql: str) -> list[dict]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        cur = con.execute(sql)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
    finally:
        con.close()


@pytest.fixture
def living(tmp_path) -> dict[str, dict]:
    db = build_db(tmp_path)
    return {r["code_commune"]: r for r in rows(db, "SELECT * FROM ref_living")}


# ------------------------------------------------------------------ names

@pytest.mark.parametrize("raw,expected", [
    ("CENTRE HOSPITALIER GENERAL D AUBAGNE", "Centre Hospitalier Général d'Aubagne"),
    ("CENTRE HOSPITALIER LA CIOTAT", "Centre Hospitalier La Ciotat"),
    ("HOPITAL SAINT PAUL DE LA CROIX", "Hôpital Saint Paul de la Croix"),
    ("CHRU NANCY MATERNITE", "CHRU Nancy Maternité"),
    ("DE L ESTUAIRE", "De l'Estuaire"),       # the first word keeps its capital
    ("CLINIQUE D", "Clinique D"),              # nothing to elide with
    ("Clinique Mozart", "Clinique Mozart"),    # mixed case: left as is
    ("  POLE   SANTE ", "Pôle Santé"),
    ("", None),
    (None, None),
])
def test_hospital_name(raw, expected):
    assert build_living.hospital_name(raw) == expected


# ---------------------------------------------------------------- figures

def test_rates_are_the_mean_of_the_last_three_years(living):
    town = living[B]
    assert town["population"] == 120_000  # the last year's
    assert [town[k] for k in build_living.INDICATORS] == [2.0] * 4
    assert all(town[f"{k}_published"] for k in build_living.INDICATORS)


def test_an_unpublished_year_takes_the_departments_rate_and_says_so(living):
    village = living[VILLAGE]
    assert village["violence"] == pytest.approx((2 + 2 + 9) / 3, abs=0.01)
    assert not village["violence_published"] and village["burglary_published"]


def test_equipments_are_counted_per_inhabitant(living):
    # 240 doctors, 200 shops with 40 restaurants, 240 leisure for 120 000 people.
    assert (living[B]["doctors_10k"], living[B]["shops_1k"], living[B]["leisure_1k"]) == (20, 2, 2)


def test_distances_run_to_the_nearest_placed_hospital_and_station(living):
    # 0.1° of latitude is 11.1 km; D's own hospital has no position.
    assert [living[c]["emergency_km"] for c in (A, B, C, D)] == [0, 11.1, 22.3, 33.4]
    assert [living[c]["station_km"] for c in (A, B, C, D)] == [0, 11.1, 0, 11.1]


def test_a_commune_without_equipment_is_left_out(living):
    assert set(living) == {A, B, C, D, VILLAGE, ARRONDISSEMENT}
    assert NO_EQUIPMENT not in living


# ---------------------------------------------------------------- ranking

def test_each_criterion_is_a_place_among_the_communes_of_the_same_size(living):
    scores = {c: [living[c][f"score_{s}"] for s in build_living.SCORES] for c in (A, B, C, D)}
    assert scores == {
        # safety, health, shops, leisure, station (two ties at each end)
        A: [100, 100, 0, 100, 83],
        B: [67, 67, 33, 67, 17],
        C: [33, 33, 67, 33, 83],
        D: [0, 0, 100, 0, 17],
    }


def test_the_score_is_the_mean_of_the_five_and_the_rank_follows(living):
    assert [living[c]["score"] for c in (A, B, C, D)] == [77, 50, 50, 23]
    # B and C tie on the exact mean: they share the second place.
    assert [living[c]["rank"] for c in (A, B, C, D)] == [1, 2, 2, 4]
    assert {living[c]["rank_of"] for c in (A, B, C, D)} == {4}


def test_a_village_has_its_figures_and_no_rank(living):
    village = living[VILLAGE]
    assert village["size_class"] is None and village["burglary"] == 9.0
    assert (village["score"], village["rank"], village["rank_of"]) == (None, None, None)


def test_an_arrondissement_is_compared_with_the_others_only(living):
    assert living[ARRONDISSEMENT]["size_class"] == "arrondissement"
    assert living[ARRONDISSEMENT]["rank_of"] is None  # alone: no place to give
    assert living[A]["size_class"] == "100000"


def test_a_few_kilometres_of_a_hospital_or_a_station_are_all_as_good(tmp_path):
    """The town with the hospital on its square is no better served than the
    one three kilometres away."""
    near = [(code, domain, kind, name,
             None if lat is None else 45.0 + (lat - 45.0) / 15 if code != ARRONDISSEMENT else lat, lng)
            for code, domain, kind, name, lat, lng in bpe_rows()]
    db = tmp_path / "near.duckdb"
    duckdb.connect(str(db)).close()
    build_living.build(db, safety_file=write_safety(tmp_path / "s.parquet"),
                       bpe_file=write_bpe(tmp_path / "b.parquet", near), min_rows=1)
    found = {r["code_commune"]: r for r in rows(db, "SELECT * FROM ref_living")}
    assert [found[c]["emergency_km"] for c in (A, B, C, D)] == [0, 0.7, 1.5, 2.2]
    assert {found[c]["score_station"] for c in (A, B, C, D)} == {50}
    # Health is then the doctors alone, beside a tie on the distance.
    assert [found[c]["score_health"] for c in (A, B, C, D)] == [75, 58, 42, 25]


@pytest.mark.parametrize("people,size", [
    (1_999, None), (2_000, "2000"), (4_999, "2000"), (5_000, "5000"), (10_000, "10000"),
    (20_000, "20000"), (50_000, "50000"), (99_999, "50000"), (100_000, "100000"),
])
def test_size_classes(tmp_path, people, size):
    safety = [(code, year, label, rate, extra, people if code == A else pop)
              for code, year, label, rate, extra, pop in safety_rows()]
    db = tmp_path / "size.duckdb"
    duckdb.connect(str(db)).close()
    build_living.build(db, safety_file=write_safety(tmp_path / "s.parquet", safety),
                       bpe_file=write_bpe(tmp_path / "b.parquet"), min_rows=1)
    assert rows(db, f"SELECT size_class FROM ref_living WHERE code_commune = '{A}'") == [
        {"size_class": size}]


# ----------------------------------------------------------------- tables

def test_hospitals_and_meta_are_written(tmp_path):
    db = build_db(tmp_path)
    assert rows(db, "SELECT kind, name, code_commune, lat FROM ref_hospitals ORDER BY kind") == [
        {"kind": "emergency", "name": "Centre Hospitalier Général d'Aubagne", "code_commune": A,
         "lat": 45.0},
        {"kind": "maternity", "name": "Clinique La Croix", "code_commune": A, "lat": 45.0}]
    meta = rows(db, "SELECT source, from_year, to_year, rows FROM ref_living_meta ORDER BY source")
    assert meta == [{"source": "bpe", "from_year": None, "to_year": None, "rows": 2},
                    {"source": "ssmsi", "from_year": 2023, "to_year": 2025, "rows": 6}]


@pytest.mark.parametrize("change", ["too few", "no hospital", "no code", "not parquet"])
def test_an_unusable_file_keeps_the_previous_tables(tmp_path, capsys, change):
    db = build_db(tmp_path)
    before = rows(db, "SELECT * FROM ref_living")
    safety, bpe = tmp_path / "safety.parquet", tmp_path / "bpe.parquet"
    if change == "no hospital":
        write_bpe(bpe, [r for r in bpe_rows() if r[2] not in ("D106", "D107")])
    elif change == "no code":
        write_safety(safety, code="CODE")
    elif change == "not parquet":
        safety.write_text("<html>maintenance</html>")
    min_rows = 7 if change == "too few" else 1
    assert build_living.build(db, safety_file=safety, bpe_file=bpe, min_rows=min_rows) == 1
    assert "previous tables kept" in capsys.readouterr().out
    assert rows(db, "SELECT * FROM ref_living") == before


def test_a_write_that_fails_halfway_changes_nothing(tmp_path, monkeypatch):
    db = build_db(tmp_path)
    monkeypatch.setattr(build_living, "DDL", build_living.DDL + "SELECT * FROM nowhere;")
    con = duckdb.connect(str(db))
    con.execute("CREATE TEMP TABLE _living AS SELECT * FROM ref_living")
    con.execute("CREATE TEMP TABLE _hospitals AS SELECT * FROM ref_hospitals")
    with pytest.raises(duckdb.Error):
        build_living.write(con, (2023, 2025), ("a", "b"), min_rows=1)
    con.close()
    assert len(rows(db, "SELECT * FROM ref_living")) == 6


# --------------------------------------------------------------- download

LISTING = {"resources": [
    {"url": "https://static.example/atlas.pdf"},
    {"url": "https://static.example/donnees-comm-2026.csv.gz"},
    {"url": "https://static.example/donnees-dep-2026.parquet"},
    {"url": SAFETY_FILE_URL},
    {"url": None},
]}


def test_the_communal_parquet_file_is_found_among_the_resources():
    assert build_living.safety_url(LISTING) == SAFETY_FILE_URL
    assert build_living.safety_url({"resources": LISTING["resources"][:3]}) is None
    assert build_living.safety_url(None) is None


def fetcher(tmp_path: Path, missing: str = "", listing: str | None = None):
    """Serves the three addresses of a full download; `asked` lists them."""
    asked: list[str] = []

    def fetch(url: str, dest: Path) -> bool:
        asked.append(url)
        if missing and missing in url:
            return False
        if url == build_living.SAFETY_DATASET:
            dest.write_text(json.dumps(LISTING) if listing is None else listing)
        elif url == build_living.BPE_URL:
            write_bpe(dest)
        else:
            write_safety(dest)
        return True

    return fetch, asked


def test_a_build_downloads_the_latest_edition(tmp_path, capsys):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    fetch, asked = fetcher(tmp_path)
    assert build_living.build(db, fetch_file=fetch, min_rows=1) == 0
    assert asked == [build_living.SAFETY_DATASET, SAFETY_FILE_URL, build_living.BPE_URL]
    assert "[living] 6 communes, safety 2023-2025" in capsys.readouterr().out
    urls = {r["source"]: r["url"] for r in rows(db, "SELECT * FROM ref_living_meta")}
    assert urls == {"ssmsi": SAFETY_FILE_URL, "bpe": build_living.BPE_URL}


def test_a_configured_file_skips_the_dataset(tmp_path, monkeypatch):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    monkeypatch.setattr(build_living, "SAFETY_URL", "https://mirror.example/s.parquet")
    fetch, asked = fetcher(tmp_path)
    assert build_living.build(db, fetch_file=fetch, min_rows=1) == 0
    assert asked[0] == "https://mirror.example/s.parquet"


@pytest.mark.parametrize("missing,listing,said", [
    ("api/1/datasets", None, "safety"), ("communes-2026", None, "safety"), ("BPE25", None, "bpe"),
    ("", "<html>", "safety"), ("", '{"resources": []}', "safety"),
])
def test_a_source_down_keeps_the_previous_tables(tmp_path, capsys, missing, listing, said):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    fetch, _ = fetcher(tmp_path, missing, listing)
    assert build_living.build(db, fetch_file=fetch, min_rows=1) == 1
    assert f"[living] {said}: no usable file" in capsys.readouterr().out
    assert rows(db, "SELECT count(*) AS n FROM information_schema.tables") == [{"n": 0}]


def test_download_retries_then_writes(tmp_path):
    waits: list[float] = []
    answers = [OSError("reset"), io.BytesIO(b"parquet")]

    def opener(req, timeout):
        assert req.get_header("User-agent") == "arpent-dvf-builder"
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    dest = tmp_path / "f"
    assert build_living.download("https://x", dest, opener=opener, sleep=waits.append)
    assert dest.read_bytes() == b"parquet" and waits == [10.0]


def test_download_gives_up(tmp_path):
    waits: list[float] = []

    def opener(req, timeout):
        raise OSError("down")

    assert not build_living.download("https://x", tmp_path / "f", retries=3, opener=opener,
                                     sleep=waits.append)
    assert waits == [10.0, 20.0]


# ----------------------------------------------------------- command line

def test_main_reads_the_files_it_is_given(tmp_path, monkeypatch, capsys):
    db = tmp_path / "dvf.duckdb"
    assert build_living.main([str(db)]) == 1
    assert "run build_dvf.py first" in capsys.readouterr().err
    duckdb.connect(str(db)).close()
    calls = []
    monkeypatch.setattr(build_living, "build", lambda path, **kw: calls.append((path, kw)) or 0)
    assert build_living.main([str(db), "--safety-file", "s", "--bpe-file", "b"]) == 0
    assert calls == [(db, {"safety_file": Path("s"), "bpe_file": Path("b")})]


def test_the_four_indicators_are_the_ministrys_own_labels():
    assert INDICATORS == ["Cambriolages de logement", "Violences physiques hors cadre familial",
                          "Vols sans violence contre des personnes",
                          "Destructions et dégradations volontaires"]
