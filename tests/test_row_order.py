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

from arpent import duck, opendata, store
from arpent.tools import map_building, map_communes, price_history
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
