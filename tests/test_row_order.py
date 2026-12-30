"""The same answers whatever order the rows of `dvf` and `dvf_h3` are stored in.

The builders write both tables in the order of their readers (`ORDER` in
docker/dvf/build_dvf.py and build_h3.py), and `arpent-init` rewrites a file
built before that. A file not yet rewritten keeps serving the site: every
answer has to be the same on both, down to which rows a LIMIT keeps and the
order of rows that tie.

One world, written twice: as the builders left it until now (sales in the
order they were ingested, grid in no order, with its index), and tidied by the
builders. Every reader of the two tables that sorts or truncates is asked the
same questions on both.
"""
from __future__ import annotations

import importlib.util
import math
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import duckdb
import pytest

from arpent import commune_names, coverage, duck, insee, opendata, store, yields
from arpent.tools import map_building, map_communes, map_zones, price_history
from arpent.web import data

from .conftest import require_h3

_BUILDERS = Path(__file__).resolve().parent.parent / "docker" / "dvf"


def _builder(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_row_order", _BUILDERS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


build_dvf = _builder("build_dvf")
build_h3 = _builder("build_h3")
build_names = _builder("build_names")
build_sections = _builder("build_sections")

BBOX = (6.10, 48.60, 6.40, 48.80)
# Three towns with as many sales each, so every ranking by volume ties.
TOWNS = [("54395", "Ville-Haute", "54000"), ("54547", "Ville-Basse", "54500"),
         ("54304", "Ville-Neuve", "54520")]
PARCELS = 24
# Two days only: most sales share theirs with others of the same town.
DAYS = ["2024-06-03", "2025-03-10"]


def _sales() -> list[tuple]:
    """Each parcel is sold three times, twice on the same day at two prices."""
    rows = []
    for t, (code, name, postcode) in enumerate(TOWNS):
        for p in range(PARCELS):
            parcel = f"{code}000A{'BCD'[p % 3]}{p:04d}"
            lng = 6.16 + t * 0.07 + (p % 6) * 0.0031
            lat = 48.66 + t * 0.02 + (p // 6) * 0.0027
            for s, (day, price) in enumerate([(DAYS[p % 2], 120_000.0 + p * 1000),
                                              (DAYS[p % 2], 90_000.0 + (p % 5) * 1000),
                                              (DAYS[(p + 1) % 2], 150_000.0)]):
                kind = "Maison" if (p + s) % 4 == 0 else "Appartement"
                surface = 50.0 + (p % 4) * 10
                rows.append((day, int(day[:4]), "Vente", price, str(1 + p), f"RUE {'XYZ'[s]}",
                             postcode, code, name, code[:2], kind, surface, 3, lng, lat,
                             parcel, price / surface))
    return rows


_COLUMNS = ("date_mutation, year, nature_mutation, valeur_fonciere, adresse_numero, "
            "adresse_nom_voie, code_postal, code_commune, nom_commune, code_departement, "
            "type_local, surface_reelle_bati, nombre_pieces_principales, longitude, latitude, "
            "id_parcelle, price_per_sqm")
_STORED_SALES = "SELECT code_commune, id_parcelle, date_mutation FROM dvf ORDER BY rowid"
_STORED_CELLS = "SELECT res, cell FROM dvf_h3 ORDER BY rowid"


def _as_built_until_now(path: Path) -> None:
    """The file an older builder wrote: nothing in the order of the readers.

    The sales the other way round, so that rows which tie never meet in the
    order the tidy file has them in; the grid likewise, with the index the
    builder used to make."""
    con = duckdb.connect(str(path))
    build_dvf._init_schema(con)
    rows = sorted(_sales(), key=lambda r: (r[7], r[15], r[0], r[3]), reverse=True)
    con.executemany(f"INSERT INTO dvf ({_COLUMNS}) VALUES ({','.join('?' * 17)})", rows)
    con.close()
    assert build_h3.build(path) == 0
    con = duckdb.connect(str(path))
    con.execute("CREATE OR REPLACE TABLE dvf_h3 AS SELECT * FROM dvf_h3 ORDER BY res DESC, cell DESC")
    con.execute("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
    con.close()


@pytest.fixture
def files(tmp_path, monkeypatch):
    """(as built until now, the same rows tidied)."""
    require_h3()
    old, tidy = tmp_path / "old" / "dvf.duckdb", tmp_path / "tidy" / "dvf.duckdb"
    old.parent.mkdir()
    tidy.parent.mkdir()
    _as_built_until_now(old)
    shutil.copy2(old, tidy)
    build_dvf.tidy(tidy)
    build_h3.tidy(tidy)

    listings = tmp_path / "listings.db"
    conn = sqlite3.connect(listings)
    conn.executescript(store._SCHEMA)
    conn.close()
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    monkeypatch.setattr(duck, "_con", None)
    # Views cut short enough for the cut to fall among cells that tie.
    monkeypatch.setattr(data, "CELL_LIMIT", 7)
    monkeypatch.setattr(map_communes, "CELL_LIMIT", 7)
    yield old, tidy
    duck.close()


def _read(path: Path, monkeypatch) -> dict[str, Any]:
    """What the site and the tools answer from `path`."""
    duck.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(path))
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(path))
    busiest = data.cells(BBOX, 7)["features"][0]["id"]
    on_map = map_communes.communes(BBOX, "for_sale")
    return {
        # The map: 7 cells kept out of dozens with one or two sales each.
        "cells res 9": data.cells(BBOX, 9)["features"],
        "cells res 10": data.cells(BBOX, 10)["features"],
        "cells res 8": data.cells(BBOX, 8)["features"],
        "summary": data._dvf_summary(BBOX, 9),
        # The search box: three towns with 72 sales each, two kept.
        "search": data.communes("ville", 2),
        "search, all": data.communes("ville"),
        # A cell's sheet: its sales, most of them on two days.
        "cell": data.cell(7, busiest),
        "communes on the map, cells": on_map["features"],
        "communes on the map, list": on_map["communes"],
        # The `dvf` tool: the 5 latest sales of a town, of a postcode.
        "tool, by commune": opendata._dvf_query(None, "54395", None, None, None, None, 5),
        "tool, by postcode": opendata._dvf_query("54500", None, None, "Appartement", 2024, 2025, 9),
        "tool, by name": opendata._dvf_query(None, None, "ville-neuve", None, None, None, 11),
        # A building's sheet: a parcel sold twice the same day.
        "parcel": map_building.dvf_block("54395000AB0000", "54395"),
        "parcel, other": map_building.dvf_block("54547000AC0013", "54547"),
        # The price history: the towns around a point, busiest first.
        "neighbours": price_history._neighbours(48.68, 6.23, set()),
        "resolved": price_history.resolve("Ville-Basse"),
    }


def _same(a: Any, b: Any) -> bool:
    """Equal, floats to their last digits: a sum of floats (a centroid, a mean)
    adds its terms in the order of the rows, and rounds accordingly."""
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return type(a) is type(b) and a == b


def test_the_two_files_hold_the_same_rows_in_another_order(files):
    old, tidy = files
    with (closing(duckdb.connect(str(old), read_only=True)) as a,
          closing(duckdb.connect(str(tidy), read_only=True)) as b):
        for stored, table in ((_STORED_SALES, "dvf"), (_STORED_CELLS, "dvf_h3")):
            before, after = a.execute(stored).fetchall(), b.execute(stored).fetchall()
            assert before != after and after == sorted(after), table
            every = f"SELECT * FROM {table} ORDER BY ALL"
            assert a.execute(every).fetchall() == b.execute(every).fetchall(), table
        assert not build_dvf.is_tidy(a) and not build_h3.is_tidy(a)
        assert build_dvf.is_tidy(b) and build_h3.is_tidy(b)
        index = "SELECT count(*) FROM duckdb_indexes() WHERE index_name = 'dvf_h3_res_bbox'"
        assert (a.execute(index).fetchone(), b.execute(index).fetchone()) == ((1,), (0,))


def test_every_reader_answers_the_same_on_both(files, monkeypatch):
    old, tidy = files
    before, after = _read(old, monkeypatch), _read(tidy, monkeypatch)
    different = [name for name in before if not _same(before[name], after[name])]
    assert different == []


def test_the_questions_asked_do_cut_among_rows_that_tie(files, monkeypatch):
    """Otherwise the test above would pass on queries that leave ties to the
    order of the file: what it asks has to be a case where they matter."""
    old, _ = files
    got = _read(old, monkeypatch)
    assert len(got["cells res 9"]) == 7 and len(got["cells res 10"]) == 7
    kept = [f["properties"]["n"] for f in got["cells res 10"]]
    con = duckdb.connect(str(old), read_only=True)
    try:
        # More cells have as many sales as the last one kept than the view keeps.
        assert con.execute("SELECT count(*) FROM dvf_h3 WHERE res = 10 AND n = ?",
                           [kept[-1]]).fetchone()[0] > 7
    finally:
        con.close()
    assert [c["sales"] for c in got["search, all"]] == [72, 72, 72]
    assert [c["code_commune"] for c in got["search"]] == ["54304", "54395"]
    assert [c["code_commune"] for c in got["search, all"]] == ["54304", "54395", "54547"]
    assert len(got["cell"]["sales"]) > 10
    assert len({s["date"] for s in got["cell"]["sales"]}) == 2
    assert len(got["tool, by commune"]) == 5
    assert {s["date"] for s in got["tool, by commune"]} == {"2025-03-10"}
    assert len(got["tool, by postcode"]) == 9 and len(got["tool, by name"]) == 11
    assert got["parcel"]["sales"]["total"] == 3
    assert [n["n"] for n in got["neighbours"]] == [72, 72, 72]
    assert [n["code_commune"] for n in got["neighbours"]] == ["54304", "54395", "54547"]
    assert [c["code_commune"] for c in got["summary"]["communes"]] == ["54304", "54395", "54547"]
    assert len(got["communes on the map, cells"]) == 7
    assert [(c["code_commune"], c["sales"]) for c in got["communes on the map, list"]] == [
        ("54304", 72), ("54395", 72), ("54547", 72)]


# --------------------------------------------- one name per commune

# DVF writes some communes two ways. Each town below has a second spelling that
# one criterion of the rule alone puts behind the first; the others would pick
# it (it is earlier in the alphabet, and for the first town also more recent).
NAMED = {"54395": "Ville-Haute", "54547": "Ville-Basse", "54304": "Ville Neuve"}
# (code, spelling, sales, day, postcode)
_SPELLINGS = [
    ("54395", "Ville-Haute", 6, "2023-05-02", "54000"),    # the most sales
    ("54395", "Aville-Haute", 3, "2025-05-02", "54000"),
    ("54547", "Ville-Basse", 4, "2025-05-02", "54500"),    # as many: the latest sale
    ("54547", "Aville-Basse", 4, "2023-05-02", "54500"),
    ("54304", "Ville Neuve", 4, "2024-05-02", "54520"),    # and the same day: the alphabet
    ("54304", "Ville-Neuve", 4, "2024-05-02", "54520"),
]
_PLACES = {"54395": (48.660, 6.160), "54547": (48.680, 6.230), "54304": (48.700, 6.300)}
# A few metres from Ville-Haute's: the cell they share is Ville-Haute's.
_INTRUDER = ("54999", "Zville", 48.660, 6.160)


def _spelled_sales() -> list[tuple]:
    rows = []
    for code, name, count, day, postcode in _SPELLINGS:
        lat, lng = _PLACES[code]
        for i in range(count):
            price = 100_000.0 + 1000 * len(rows)
            rows.append((day, int(day[:4]), "Vente", price, str(len(rows)), "RUE X", postcode,
                         code, name, "54", "Appartement", 50.0, 2, lng, lat,
                         f"{code}000AB{i:04d}", price / 50.0))
    code, name, lat, lng = _INTRUDER
    rows.append(("2025-06-02", 2025, "Vente", 90_000.0, "999", "RUE Z", "54999", code, name,
                 "54", "Appartement", 50.0, 2, lng, lat, f"{code}000AB0000", 1800.0))
    return rows


# (id, kind, brand, model, price, lat, lng, city, insee_code, surface)
def _spelled_ads() -> list[tuple]:
    ads = []

    def add(kind, city, code, lat, lng, *, brand=None, model=None):
        ads.append((f"a{len(ads)}", "leboncoin", kind, brand, model, "apartment", 600.0,
                    lat, lng, "57000", city, "57", code, 1, 1, 40.0))

    # Towns DVF does not cover: one label more frequent, then two labels tied.
    for city in ("Metz", "Metz", "Méz"):
        add("for_sale", city, "57463", 49.10, 6.18)
    for city in ("Yyy", "Xxx"):
        add("for_sale", city, "57005", 49.20, 6.30)
    # Two communes around one point, as many ads each.
    for city, code in (("Bbb", "57004"), ("Aaa", "57003")):
        add("for_sale", city, code, 49.30, 6.40)
    # One name asked, two labels of it, two communes.
    for city, code in (("Sàrre", "57001"), ("Sàrre", "57001"), ("Sarre", "57001"),
                       ("Sarre", "57001"), ("Sarre", "57002")):
        add("for_rent", city, code, 49.25, 6.35)
    for brand, model in (("Peugeot", "208"), ("Peugeot", "208"), ("PEUGEOT", "208")):
        add("car", "Metz", None, 49.40, 6.50, brand=brand, model=model)
    for brand, model in (("Renault", "clio"), ("RENAULT", "Clio")):
        add("car", "Metz", None, 49.40, 6.50, brand=brand, model=model)
    return ads


def _spelled_world(folder: Path, *, backwards: bool) -> tuple[Path, Path]:
    """(DVF file, listings file), the rows of both written in one order or the other."""
    folder.mkdir()
    dvf, listings = folder / "dvf.duckdb", folder / "listings.db"
    order = -1 if backwards else 1
    con = duckdb.connect(str(dvf))
    build_dvf._init_schema(con)
    con.executemany(f"INSERT INTO dvf ({_COLUMNS}) VALUES ({','.join('?' * 17)})",
                    _spelled_sales()[::order])
    con.close()
    assert build_h3.build(dvf) == 0
    con = duckdb.connect(str(dvf))
    build_sections.aggregate(con)
    con.execute(build_sections.SECTIONS_DDL)
    con.close()

    conn = sqlite3.connect(listings)
    conn.executescript(store._SCHEMA)
    conn.executemany(
        "INSERT INTO listings (id, site, kind, brand, model, property_type, price, lat, lng, "
        "zipcode, city, department, insee_code, first_seen_at, last_seen_at, surface) "
        f"VALUES ({','.join('?' * 16)})", _spelled_ads()[::order])
    conn.commit()
    conn.close()
    return dvf, listings


@pytest.fixture
def spelled(tmp_path, monkeypatch):
    """What every reader of a name answers: on the two orders of one world, and
    on the first once `arpent-init` has rewritten it (names then in a table)."""
    require_h3()
    monkeypatch.setenv("ARPENT_CARS", "1")
    monkeypatch.setattr(duck, "_con", None)
    answers = []
    for folder, backwards, tidied in (("forwards", False, False), ("backwards", True, False),
                                      ("tidied", False, True)):
        dvf, listings = _spelled_world(tmp_path / folder, backwards=backwards)
        duck.close()
        if tidied:
            build_dvf.tidy(dvf)
            with closing(duckdb.connect(str(dvf), read_only=True)) as con:
                assert con.execute("SELECT * FROM dvf_communes").fetchall() == sorted(
                    {**NAMED, "54999": "Zville"}.items())
        monkeypatch.setattr(duck, "LISTINGS_DB", listings)
        monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
        monkeypatch.setattr(opendata, "DVF_DB_PATH", str(dvf))
        answers.append(_names_read(str(dvf)))
    yield answers
    duck.close()


def _names_read(dvf: str) -> dict[str, Any]:
    by_code = sorted(NAMED)
    bbox = (6.0, 48.5, 6.5, 48.9)
    listing_cells = data.listing_cells((6.0, 49.0, 7.0, 49.35), 7, kind="for_sale")
    return {
        "insee index": insee.build_index(dvf).by_postcode,
        "yields": {c: yields._commune_name(c) for c in by_code},
        "history, by code": {c: price_history.resolve(c)[0]["commune"] for c in by_code},
        # Asked by the spelling that loses: the town answers under its name.
        "history, by name": [r["commune"] for r in price_history.resolve("Aville-Haute")],
        "history, around": {r["code_commune"]: r["commune"]
                            for r in price_history._neighbours(48.68, 6.23, set())},
        "building": {c: map_building.dvf_block(None, c)["commune_median"] for c in by_code},
        "zone, commune": {c: map_zones.dvf_zone(c)["commune"] for c in by_code},
        "zone, section": {(c, k): map_zones.dvf_zone(f"{c}000AB", k)["commune"]
                          for c in by_code for k in ("all", "apartment")},
        "search": {r["code_commune"]: r["commune"] for r in data.communes("ville")},
        "summary": {r["code_commune"]: r["commune"]
                    for r in data._dvf_summary(bbox, 8)["communes"]},
        "map": {r["code_commune"]: r["commune"]
                for r in map_communes.communes(bbox, "for_sale")["communes"]},
        "coverage": {c: coverage.by_code(c).name for c in (*by_code, "57463")},
        "grid": sorted({(f["properties"]["code_commune"], f["properties"]["commune"])
                        for res in (5, 8, 10) for f in data.cells(bbox, res)["features"]}),
        # From here on, the labels of the ads.
        "map, ads only": {r["code_commune"]: r["commune"]
                          for r in map_communes.communes((6.0, 49.0, 6.5, 49.35), "for_sale")
                          ["communes"]},
        "yield of a town": [(y["commune"], y["insee"]) for y in
                            [yields.commune_yield(city="Sarre", with_cells=False)]],
        "listing cells": sorted((f["properties"]["commune"], f["properties"]["code_commune"])
                                for f in listing_cells["features"]),
        "cars": sorted((m["brand"], m["model"]) for m in
                       data.car_summary((6.0, 49.0, 7.0, 49.5))["models"]),
    }


def test_a_commune_has_one_name_whatever_order_the_rows_are_in(spelled):
    forwards, backwards, tidied = spelled
    for other in (backwards, tidied):
        different = [name for name in forwards if not _same(forwards[name], other[name])]
        assert different == []


def test_the_name_is_the_most_frequent_then_the_latest_then_the_first(spelled):
    got = spelled[0]
    assert got["insee index"] == {
        "54000": {"54395": "ville haute"}, "54500": {"54547": "ville basse"},
        "54520": {"54304": "ville neuve"}, "54999": {"54999": "zville"}}
    for reader in ("yields", "history, by code", "zone, commune"):
        assert got[reader] == NAMED, reader
    assert got["history, by name"] == ["Ville-Haute"]
    every = {**NAMED, "54999": "Zville"}
    assert got["history, around"] == every
    assert {c: m["label"] for c, m in got["building"].items()} == NAMED
    assert got["zone, section"] == {(c, k): n for c, n in NAMED.items()
                                     for k in ("all", "apartment")}
    # Zville's one sale shares its cell of the map with Ville-Haute down to
    # res 8: the cell takes the commune of most of its sales, name and code.
    assert got["search"] == NAMED and got["summary"] == NAMED
    assert got["map"] == NAMED
    assert got["coverage"] == {**NAMED, "57463": "Metz"}
    assert set(got["grid"]) == set(NAMED.items())


def test_the_label_of_the_ads_is_the_most_frequent_then_the_first(spelled):
    got = spelled[0]
    assert got["map, ads only"] == {"57463": "Metz", "57005": "Xxx", "57003": "Aaa",
                                    "57004": "Bbb"}
    # "Sarre" is on three rentals and "Sàrre" on two; 57001 on four of them.
    assert got["yield of a town"] == [("Sarre", "57001")]
    # As many ads of 57003 as of 57004 in the last cell: the alphabet decides.
    assert got["listing cells"] == [("Aaa", "57003"), ("Metz", "57463"), ("Xxx", "57005")]
    assert got["cars"] == [("Peugeot", "208"), ("RENAULT", "Clio")]


def test_the_builders_and_the_readers_ask_the_same_query():
    for where in ("TRUE", "code_commune IN (?)"):
        assert build_names.reference_names_sql(where) == commune_names.reference_names_sql(where)
    # Asked for no codes, both mean every code.
    assert (build_names.reference_names_sql() == commune_names.reference_names_sql()
            == commune_names.reference_names_sql("TRUE"))


def _no_ads(folder: Path) -> Path:
    path = folder / "listings.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(store._SCHEMA)
    return path


def test_the_name_is_counted_on_the_sales_of_the_codes_asked(tmp_path, monkeypatch):
    path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE dvf (code_commune VARCHAR, nom_commune VARCHAR, date_mutation DATE)")
    con.executemany("INSERT INTO dvf VALUES (?, ?, ?)", [
        # A dated spelling beats an undated one; no name and no code name nothing.
        ("1", "Aaa", None), ("1", "Bbb", "2024-01-01"), ("1", None, "2025-01-01"),
        ("1", None, "2025-01-01"), ("2", "Ccc", "2024-01-01"), (None, "Ddd", "2024-01-01"),
        ("3", None, "2024-01-01")])
    con.close()
    monkeypatch.setattr(duck, "_con", None)
    monkeypatch.setattr(duck, "LISTINGS_DB", _no_ads(tmp_path))
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(path))
    try:
        assert commune_names.reference_names(["1", "3"]) == {"1": "Bbb"}
        assert commune_names.reference_names(iter(["2", "1"])) == {"1": "Bbb", "2": "Ccc"}
        assert commune_names.reference_names([]) == {}
    finally:
        duck.close()


def test_the_names_written_beside_the_sales_are_the_ones_read(tmp_path, monkeypatch):
    path = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(path))) as con:
        build_dvf._init_schema(con)
        con.executemany(f"INSERT INTO dvf ({_COLUMNS}) VALUES ({','.join('?' * 17)})",
                        _spelled_sales())
    build_dvf.tidy(path)
    monkeypatch.setattr(duck, "_con", None)
    monkeypatch.setattr(duck, "LISTINGS_DB", _no_ads(tmp_path))
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(path))
    try:
        # A name no sale holds: only the table can give it.
        duck.close()
        with closing(duckdb.connect(str(path))) as con:
            con.execute("UPDATE dvf_communes SET nom_commune = 'Ecrit' WHERE code_commune = '54395'")
        assert commune_names.reference_names(["54395", "54547"]) == {
            "54395": "Ecrit", "54547": "Ville-Basse"}
        # A year ingested again: the names are those of the sales as they are.
        duck.close()
        with closing(duckdb.connect(str(path))) as con:
            csv = tmp_path / "year.csv.gz"
            con.execute(
                f"COPY (SELECT '2025-06-01' AS date_mutation, 'Vente' AS nature_mutation, "
                "1.0 AS valeur_fonciere, '1' AS adresse_numero, '' AS adresse_suffixe, "
                "'RUE' AS adresse_nom_voie, '1' AS adresse_code_voie, '54000' AS code_postal, "
                "'54395' AS code_commune, 'Neuf' AS nom_commune, '54' AS code_departement, "
                "'Maison' AS type_local, 50 AS surface_reelle_bati, "
                "2 AS nombre_pieces_principales, 0 AS surface_terrain, 6.1 AS longitude, "
                f"48.6 AS latitude, 'p' AS id_parcelle) TO '{csv}' (HEADER, COMPRESSION gzip)")
            build_dvf._ingest(con, 1999, csv)
            assert con.execute("SELECT count(*) FROM duckdb_tables() "
                               "WHERE table_name = 'dvf_communes'").fetchone() == (0,)
        assert commune_names.reference_names(["54395"]) == {"54395": "Ville-Haute"}
    finally:
        duck.close()


def test_the_most_usual_value_of_a_label_in_sql():
    con = duckdb.connect()
    sql = f"SELECT {commune_names.usual('x')} FROM (SELECT unnest(?) AS x)"
    try:
        for values, wanted in ((["b", "a", "b"], "b"), (["b", "a"], "a"),
                               ([None, None, "b"], "b"), ([None], None)):
            assert con.execute(sql, [values]).fetchone()[0] == wanted
            assert con.execute(sql, [values[::-1]]).fetchone()[0] == wanted
    finally:
        con.close()


def test_a_grid_built_before_the_rule_reads_the_same_in_any_order(tmp_path, monkeypatch):
    """Its cells hold either spelling, and it is only rewritten at the next
    build of the sales: a read of many cells takes the name of the busiest (the
    highest id when two are), a section the spelling on most of its rows."""
    require_h3()
    monkeypatch.setattr(duck, "_con", None)
    monkeypatch.setattr(duck, "LISTINGS_DB", _no_ads(tmp_path))
    # (id, code, name, sales). 54395: the busiest cell is neither the first name
    # nor the most repeated; 54547: two as busy, the higher id.
    cells = [(1, "54395", "Ville-Haute", 5), (2, "54395", "Aville-Haute", 3),
             (3, "54395", "Aville-Haute", 3), (10, "54547", "Ville-Basse", 2),
             (4, "54547", "Aville-Basse", 2)]
    answers = []
    for order in (1, -1):
        path = tmp_path / f"dvf{order}.duckdb"
        _spelled_dvf_for_old_grid(path, cells[::order])
        duck.close()
        monkeypatch.setattr(duck, "DVF_DB_PATH", str(path))
        bbox = (6.0, 48.5, 6.5, 48.9)
        answers.append({
            "search": {r["code_commune"]: r["commune"] for r in data.communes("ville")},
            "summary": {r["code_commune"]: r["commune"]
                        for r in data._dvf_summary(bbox, 8)["communes"]},
            "map": {r["code_commune"]: r["commune"]
                    for r in map_communes._sale_communes(bbox, "for_sale")[1]},
            "coverage": {c: coverage.by_code(c).name for c in ("54395", "54547")},
            "section": map_zones.dvf_zone("54395000AB")["commune"],
        })
    duck.close()
    wanted = {"54395": "Ville-Haute", "54547": "Ville-Basse"}
    assert answers[0] == answers[1] == {
        "search": wanted, "summary": wanted, "map": wanted, "coverage": wanted,
        "section": "Aville-Haute"}


def _spelled_dvf_for_old_grid(path: Path, cells: list[tuple[int, str, str, int]]) -> None:
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE dvf_h3 (res UTINYINT, cell UBIGINT, lat DOUBLE, lng DOUBLE, "
                "n BIGINT, median_ppsqm DOUBLE, commune VARCHAR, code_commune VARCHAR, "
                "n_maison BIGINT, n_appart BIGINT)")
    con.executemany("INSERT INTO dvf_h3 VALUES (8, ?, 48.66, 6.16, ?, 2000.0, ?, ?, 0, 1)",
                    [(i, n, name, code) for i, code, name, n in cells])
    con.execute("CREATE TABLE dvf_sections (code VARCHAR, kind VARCHAR, commune VARCHAR, "
                "n BIGINT, p25_ppsqm DOUBLE, median_ppsqm DOUBLE, p75_ppsqm DOUBLE)")
    # One row per cell of the town, in their order.
    con.executemany("INSERT INTO dvf_sections VALUES ('54395000AB', 'all', ?, 1, 1.0, 2.0, 3.0)",
                    [(name,) for _, code, name, _ in cells if code == "54395"])
    con.execute("CREATE TABLE dvf_sections_year (code VARCHAR, kind VARCHAR, year INTEGER, "
                "n BIGINT, median_ppsqm DOUBLE)")
    con.execute("CREATE TABLE cadastre_sections (code VARCHAR, code_commune VARCHAR, "
                "prefixe VARCHAR, section VARCHAR, w DOUBLE, s DOUBLE, e DOUBLE, n DOUBLE, "
                "lat DOUBLE, lng DOUBLE)")
    con.close()


@pytest.mark.parametrize("order", [1, -1])
def test_a_cell_and_a_section_on_a_border_take_one_commune_and_its_name(tmp_path, order):
    """Sales of two communes at one point, their parcels under one section."""
    require_h3()

    def sale(n: int, code: str, name: str) -> tuple:
        return ("2024-05-02", 2024, "Vente", 100_000.0 + n, str(n), "RUE X", "54000", code, name,
                "54", "Appartement", 50.0, 2, 6.16, 48.66, f"54001000AB{n:04d}", 2000.0 + n)

    path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(path))
    build_dvf._init_schema(con)
    # As many sales of each: the lower code.
    rows = [sale(1, "54002", "Deux"), sale(2, "54001", "Un"), sale(3, "54002", "Deux"),
            sale(4, "54001", "Un")]
    con.executemany(f"INSERT INTO dvf ({_COLUMNS}) VALUES ({','.join('?' * 17)})", rows[::order])
    con.close()

    def built() -> tuple[set, set]:
        assert build_h3.build(path) == 0
        with closing(duckdb.connect(str(path))) as c:
            build_sections.aggregate(c)
            return tuple(set(c.execute(f"SELECT code_commune, commune FROM {table}").fetchall())
                         for table in ("dvf_h3", "dvf_sections"))

    assert built() == ({("54001", "Un")}, {("54001", "Un")})
    # One sale more for the other: the commune of most sales, whatever its code.
    with closing(duckdb.connect(str(path))) as c:
        c.execute(f"INSERT INTO dvf ({_COLUMNS}) VALUES ({','.join('?' * 17)})",
                  sale(5, "54002", "Deux"))
    assert built() == ({("54002", "Deux")}, {("54002", "Deux")})
