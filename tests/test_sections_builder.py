"""Offline tests for the cadastral sections step of the DVF build
(docker/dvf/build_sections.py) and for the parcel id the DVF build now keeps.

The Etalab cadastre is never downloaded: `fetch` is replaced by a function
that writes the hand-made fixture of tests/sections_world.py.
"""
from __future__ import annotations

import gzip
import json

import duckdb
import pytest

from arpent import market

from .sections_world import FEATURES, build_db, build_dvf, build_sections, write_cadastre


def _con(path):
    return duckdb.connect(str(path), read_only=True)


# ------------------------------------------------------------ DVF ingest


GEO_DVF_HEADER = ("id_mutation,date_mutation,numero_disposition,nature_mutation,valeur_fonciere,"
                  "adresse_numero,adresse_suffixe,adresse_nom_voie,adresse_code_voie,code_postal,"
                  "code_commune,nom_commune,code_departement,id_parcelle,type_local,"
                  "surface_reelle_bati,nombre_pieces_principales,surface_terrain,longitude,latitude")


def _geo_dvf(tmp_path, rows: list[str]):
    path = tmp_path / "dvf-2024.csv.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(GEO_DVF_HEADER + "\n" + "\n".join(rows) + "\n")
    return path


def test_ingest_keeps_the_parcel_id(tmp_path):
    con = duckdb.connect(str(tmp_path / "dvf.duckdb"))
    build_dvf._init_schema(con)
    csv = _geo_dvf(tmp_path, [
        "2024-1,2024-08-20,1,Vente,117000,12,,RUE DU LOUP,5705,33000,33063,Bordeaux,33,"
        "33063000HT0012,Appartement,26,1,,-0.5755,44.8378",
    ])
    assert build_dvf._ingest(con, 2024, csv) == 1
    row = con.execute("SELECT id_parcelle, code_commune, price_per_sqm FROM dvf").fetchone()
    assert row == ("33063000HT0012", "33063", 117000 / 26)


def test_an_old_database_gains_the_column_and_still_ingests(tmp_path):
    """A DB built before the column existed: `_init_schema` appends it, and the
    insert goes BY NAME so the appended position does not matter."""
    con = duckdb.connect(str(tmp_path / "old.duckdb"))
    con.execute("""CREATE TABLE dvf (
        date_mutation DATE, year INTEGER, nature_mutation VARCHAR, valeur_fonciere DOUBLE,
        adresse_numero VARCHAR, adresse_suffixe VARCHAR, adresse_nom_voie VARCHAR,
        adresse_code_voie VARCHAR, code_postal VARCHAR, code_commune VARCHAR,
        nom_commune VARCHAR, code_departement VARCHAR, type_local VARCHAR,
        surface_reelle_bati DOUBLE, nombre_pieces_principales INTEGER,
        surface_terrain DOUBLE, longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE)""")
    con.execute("INSERT INTO dvf (year, code_commune) VALUES (2019, '33063')")
    build_dvf._init_schema(con)
    cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'dvf' "
        "ORDER BY ordinal_position").fetchall()]
    assert cols[-1] == "id_parcelle"
    csv = _geo_dvf(tmp_path, [
        "2024-2,2024-01-02,1,Vente,200000,3,,RUE X,1,33000,33063,Bordeaux,33,"
        "33063000HU0001,Maison,100,4,300,-0.56,44.83",
    ])
    assert build_dvf._ingest(con, 2024, csv) == 1
    assert con.execute("SELECT id_parcelle FROM dvf WHERE year = 2024").fetchone() == (
        "33063000HU0001",)
    # The older year is untouched, its parcel id simply unknown.
    assert con.execute("SELECT id_parcelle FROM dvf WHERE year = 2019").fetchone() == (None,)


def test_the_dvf_build_runs_the_sections_step(tmp_path, monkeypatch):
    """`build_dvf._build_sections` loads the script by path and builds; a file
    already in the scratch directory is used as is, so nothing is downloaded."""
    db = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    scratch = tmp_path / "cad"
    scratch.mkdir()
    write_cadastre(scratch / "cadastre-33-sections.json.gz", FEATURES)
    monkeypatch.setenv("CADASTRE_TMP", str(scratch))
    monkeypatch.setenv("CADASTRE_DEPARTMENTS", "33")
    build_dvf._build_sections(db)
    assert _con(db).execute("SELECT count(*) FROM cadastre_sections").fetchone()[0] == 4


def test_a_failed_sections_step_does_not_fail_the_sales_build(tmp_path, capsys):
    # No DVF table at that path: the step fails, says so, and returns.
    build_dvf._build_sections(tmp_path / "missing.duckdb")
    assert "sections" in capsys.readouterr().out


# -------------------------------------------------------------- medians


def test_constants_match_the_grid_and_the_scorer():
    """A section median, a cell median and a score must describe the same sales."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "build_h3_check", Path(build_sections.__file__).with_name("build_h3.py"))
    h3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(h3)
    assert (build_sections.PPSQM_MIN, build_sections.PPSQM_MAX) == (h3.PPSQM_MIN, h3.PPSQM_MAX)
    assert (build_sections.PPSQM_MIN, build_sections.PPSQM_MAX) == (
        market.PPSQM_MIN, market.PPSQM_MAX)
    # Trois clés de mutation identiques (comparées par paires : gitleaks lisait
    # la chaîne `a == b == c` comme une clé d'API).
    keys = {build_sections.MUTATION_KEY, h3.MUTATION_KEY, market._MUTATION_KEY}
    assert len(keys) == 1


def test_section_medians_by_type_and_year(tmp_path):
    con = _con(build_db(tmp_path / "dvf.duckdb"))
    rows = {(r[0], r[1]): r[2:] for r in con.execute(
        "SELECT code, kind, n, p25_ppsqm, median_ppsqm, p75_ppsqm, last_year, commune "
        "FROM dvf_sections").fetchall()}
    # 20 flats 2021-2024 + the 2025 flat, + 3 houses.
    n, p25, median, p75, last_year, commune = rows[("33063000HT", "all")]
    assert (n, last_year, commune) == (24, 2025, "Bordeaux")
    assert p25 <= median <= p75
    assert rows[("33063000HT", "apartment")][0] == 21
    assert rows[("33063000HT", "house")][:4] == (3, 3500.0, 3500.0, 3500.0)
    # The two-lot mutation and the 50 €/m² outlier are not in HU.
    assert rows[("33063000HU", "all")][0] == 4
    assert ("33063000HU", "house") not in rows
    years = dict(con.execute(
        "SELECT year, median_ppsqm FROM dvf_sections_year "
        "WHERE code = '33063000HT' AND kind = 'apartment' ORDER BY year").fetchall())
    assert years[2021] == 4000.0 and years[2023] == 4600.0 and years[2025] == 4500.0


def test_only_sections_with_sales_keep_an_outline(tmp_path, monkeypatch):
    db = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    fetched = []

    def fetch(dep, dest):
        fetched.append(dep)
        write_cadastre(dest, [f for f in FEATURES if f["properties"]["commune"][:2] == dep])
        return True

    assert build_sections.build(db, fetch=fetch, workdir=tmp_path / "cad") == 0
    assert fetched == ["33"]
    con = _con(db)
    codes = {r[0] for r in con.execute("SELECT code FROM cadastre_sections").fetchall()}
    assert codes == {"33063000HT", "33063000HU", "33063123AB", "33281000AB"}
    row = con.execute("SELECT code_departement, code_commune, prefixe, section, w, s, e, n, "
                      "lat, lng, geometry FROM cadastre_sections WHERE code = '33063123AB'"
                      ).fetchone()
    assert row[:4] == ("33", "33063", "123", "AB")
    assert row[4:8] == (-0.55, 44.83, -0.54, 44.84)
    assert row[8] == pytest.approx(44.835) and row[9] == pytest.approx(-0.545)
    assert json.loads(row[10])["type"] == "Polygon"
    # The downloaded file is removed once read (CADASTRE_KEEP unset).
    assert not list((tmp_path / "cad").glob("*.json.gz"))


def test_a_failed_department_is_reported_and_the_others_are_kept(tmp_path, monkeypatch):
    db = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    monkeypatch.setenv("CADASTRE_KEEP", "1")

    def fetch(dep, dest):
        if dep == "54":
            return False
        write_cadastre(dest, FEATURES)
        return True

    assert build_sections.build(db, departments=["33", "54"], fetch=fetch,
                                workdir=tmp_path / "cad") == 1
    assert _con(db).execute("SELECT count(*) FROM cadastre_sections").fetchone()[0] == 4
    assert list((tmp_path / "cad").glob("*.json.gz"))


def test_rebuilding_a_department_replaces_only_its_outlines(tmp_path):
    db = build_db(tmp_path / "dvf.duckdb")
    con = duckdb.connect(str(db))
    con.execute("INSERT INTO cadastre_sections (code, code_departement) VALUES ('540010000A', '54')")
    n = build_sections.write_sections(con, FEATURES[:1], None, "33")
    assert n == 1
    codes = {r[0] for r in con.execute("SELECT code FROM cadastre_sections").fetchall()}
    assert codes == {"33063000HT", "540010000A"}


def test_a_database_without_parcel_ids_is_refused(tmp_path, capsys):
    db = tmp_path / "old.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE dvf (code_commune VARCHAR)")
    con.close()
    assert build_sections.build(db, fetch=lambda d, p: pytest.fail("no download")) == 1
    assert "id_parcelle" in capsys.readouterr().out


def test_no_sale_with_a_parcel_id_means_nothing_to_draw(tmp_path, capsys):
    db = tmp_path / "empty.duckdb"
    con = duckdb.connect(str(db))
    build_dvf._init_schema(con)
    con.close()
    assert build_sections.build(db, fetch=lambda d, p: pytest.fail("no download")) == 1
    assert "nothing to draw" in capsys.readouterr().out


@pytest.mark.parametrize("code,dep", [("33063", "33"), ("2A004", "2A"), ("97411", "974")])
def test_department_of(code, dep):
    assert build_sections.department_of(code) == dep


def test_departments_from_the_environment(monkeypatch):
    monkeypatch.delenv("CADASTRE_DEPARTMENTS", raising=False)
    assert build_sections.departments_from_env() is None
    monkeypatch.setenv("CADASTRE_DEPARTMENTS", " 33, 2a ,,")
    assert build_sections.departments_from_env() == ["33", "2A"]


# ------------------------------------------------------------- outlines


def test_features_stream_line_by_line_and_from_a_single_line(tmp_path):
    lined = write_cadastre(tmp_path / "a.json.gz", FEATURES)
    assert [f["id"] for f in build_sections.iter_features(lined)] == [
        f["id"] for f in FEATURES]
    one = tmp_path / "b.json.gz"
    with gzip.open(one, "wt") as fh:
        fh.write(json.dumps({"type": "FeatureCollection", "features": FEATURES[:2]}))
    assert len(list(build_sections.iter_features(one))) == 2
    broken = tmp_path / "c.json.gz"
    with gzip.open(broken, "wt") as fh:
        fh.write('{"type":"FeatureCollection","features":[\n{"type":"Feature", oops},\n'
                 '{not json}\n]}\n')
    assert list(build_sections.iter_features(broken)) == []


def test_simplify_drops_collinear_points_and_keeps_a_valid_ring():
    ring = [[0.0, 0.0], [0.5, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
    out = build_sections.simplify_ring(ring)
    assert [0.5, 0.0] not in out and len(out) == 5 and out[0] == out[-1]
    # Rounded to 1e-5° and de-duplicated before simplifying.
    near = [[0.000001, 0.0], [0.000002, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]
    assert build_sections.simplify_ring(near)[0] == [0.0, 0.0]
    # A sliver thinner than the tolerance keeps its rounded vertices.
    sliver = [[0.0, 0.0], [1.0, 0.0], [1.0, 0.000001], [0.0, 0.0]]
    assert len(build_sections.simplify_ring(sliver)) >= 3


def test_simplify_geometries():
    square = [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]
    assert build_sections.simplify({"type": "Polygon", "coordinates": square})["type"] == "Polygon"
    multi = build_sections.simplify({"type": "MultiPolygon", "coordinates": [square, square]})
    assert multi["type"] == "MultiPolygon" and len(multi["coordinates"]) == 2
    single = build_sections.simplify({"type": "MultiPolygon", "coordinates": [square]})
    assert single["type"] == "Polygon"
    assert build_sections.simplify({"type": "Point", "coordinates": [0, 0]}) is None
    assert build_sections.simplify({"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]}) is None


def test_section_row_rejects_what_is_not_a_section():
    assert build_sections.section_row({"id": "123", "properties": {}}) is None
    assert build_sections.section_row({"properties": {"id": "33063000HT"},
                                       "geometry": {"type": "Point"}}) is None
    row = build_sections.section_row(FEATURES[0])
    assert row[0] == "33063000HT" and row[4] == "HT"
    padded = dict(FEATURES[0], properties={"id": "900040000A", "commune": "90004",
                                           "prefixe": "000", "code": "A"})
    assert build_sections.section_row(padded)[4] == "A"


def test_download_writes_the_file_or_says_why_not(tmp_path, monkeypatch, capsys):
    class Response:
        def __init__(self, status):
            self.status = status

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"gz"

    seen = []

    def ok(url, timeout=None):
        seen.append(url)
        return Response(200)

    monkeypatch.setattr(build_sections.urllib.request, "urlopen", ok)
    assert build_sections.download("33", tmp_path / "f.gz") is True
    assert seen[0].endswith("/33/cadastre-33-sections.json.gz")
    monkeypatch.setattr(build_sections.urllib.request, "urlopen",
                        lambda url, timeout=None: Response(404))
    assert build_sections.download("33", tmp_path / "g.gz") is False

    def boom(url, timeout=None):
        raise OSError("refused")

    monkeypatch.setattr(build_sections.urllib.request, "urlopen", boom)
    assert build_sections.download("33", tmp_path / "h.gz") is False
    assert "refused" in capsys.readouterr().out


def test_main_needs_a_database(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.argv", ["build_sections.py", str(tmp_path / "none.duckdb")])
    assert build_sections.main() == 1
    db = build_db(tmp_path / "dvf.duckdb", with_sections=False)
    calls = {}
    monkeypatch.setattr(build_sections, "build",
                        lambda path, departments=None: calls.setdefault("d", departments) and 0)
    monkeypatch.setattr("sys.argv", ["build_sections.py", str(db), "--departments", "33,75"])
    build_sections.main()
    assert calls["d"] == ["33", "75"]
