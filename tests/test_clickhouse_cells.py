"""The sales cells of the map: one question, two engines, the same answer.

Without a ClickHouse the tests hold the seam (which engine is asked, what is
sent, what happens when it fails) and DuckDB's side of the contract. With
`ARPENT_TEST_CLICKHOUSE_URL` (see tests/clickhouse_world.py) the same boxes
are asked of both engines and must return the same rows, values and order.
"""
from __future__ import annotations

import random

import duckdb
import pytest

from arpent import clickhouse, duck
from arpent.clickhouse import cells as ch_cells, client as ch, load
from arpent.clickhouse.tables import DVF_H3
from arpent.web import data

from . import clickhouse_world as world
from .clickhouse_world import clickhouse_server  # noqa: F401 — a fixture

FRANCE = (-5.0, 41.0, 10.0, 52.0)
NANCY_BOX = (6.10, 48.62, 6.26, 48.76)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(ch.URL_ENV, raising=False)
    monkeypatch.delenv(ch.PASSWORD_ENV, raising=False)
    clickhouse.reset()
    yield
    clickhouse.reset()
    duck.close()


@pytest.fixture
def dvf(tmp_path, monkeypatch):
    path = world.make_dvf(tmp_path / "dvf.duckdb")
    world.point_duck_at(monkeypatch, path, tmp_path / "listings.db")
    return path


class _Recorder:
    """A ClickHouse client that answers `rows` and remembers what it was asked."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.asked: list[tuple[str, dict]] = []

    def query(self, sql: str, params: dict) -> list[dict]:
        self.asked.append((sql, params))
        return self.rows


# --- What is asked of ClickHouse -------------------------------------------------------------

def test_the_box_the_resolution_and_the_limit_are_bound_not_spliced():
    client = _Recorder([{"cell": "1"}])
    got = ch_cells.sales_cells(client, (6, 48.5, 7, 49), 8.0, 4000.0)
    assert got == [{"cell": "1"}]
    (sql, params), = client.asked
    assert sql is ch_cells.SALES_CELLS
    assert params == {"res": 8, "south": 48.5, "north": 49.0, "west": 6.0, "east": 7.0,
                      "limit": 4000}
    # The server parses each value as the type its placeholder names.
    assert [type(params[k]) for k in ("res", "south", "north", "west", "east", "limit")] == [
        int, float, float, float, float, int]
    for name, kind in (("res", "Int64"), ("south", "Float64"), ("north", "Float64"),
                       ("west", "Float64"), ("east", "Float64"), ("limit", "UInt32")):
        assert f"{{{name}:{kind}}}" in sql


def test_the_two_dialects_name_the_same_columns_in_the_same_order():
    def names(columns: str) -> list[str]:
        return [part.split(" AS ")[-1].strip() for part in columns.split(",")]

    clickhouse_select = ch_cells.SALES_CELLS.split("FROM")[0].removeprefix("\nSELECT")
    assert names(clickhouse_select) == names(data._CELL_COLUMNS)
    # And the table holds every one of them but the id's text form.
    stored = {line.split()[0] for line in DVF_H3.ddl.splitlines()[2:] if line.startswith("    ")}
    assert set(names(data._CELL_COLUMNS)) <= stored


# --- The seam in `data.cells` ----------------------------------------------------------------

def test_without_clickhouse_the_cells_are_duckdb_s(dvf, monkeypatch):
    monkeypatch.setattr(clickhouse, "connect", lambda: pytest.fail("no ClickHouse was named"))
    fc = data.cells(NANCY_BOX, 8)
    assert fc["source"] == "dvf" and fc["res"] == 8 and fc["metric"] == "median_ppsqm"
    assert sum(f["properties"]["n"] for f in fc["features"]) == 900 + 35
    assert fc["truncated"] is False


def test_with_clickhouse_the_cells_are_its_rows_and_duckdb_is_not_asked(monkeypatch):
    row = {"cell": "613047304015839231", "wkt": "POLYGON ((6.1 48.6, 6.2 48.6, 6.2 48.7, 6.1 48.6))",
           "lat": 48.65, "lng": 6.15, "n": 3, "median_ppsqm": 2100.0, "median_price": 150000.0}
    client = _Recorder([row])
    monkeypatch.setenv(ch.URL_ENV, "http://reader:pw@clickhouse:8123/arpent")
    monkeypatch.setattr(ch, "connect", lambda: client)
    monkeypatch.setattr(data, "query", lambda *a, **kw: pytest.fail("DuckDB was asked"))
    monkeypatch.setattr(data, "CELL_LIMIT", 1)

    fc = data.cells((6.0, 48.5, 7.0, 49.0), 9, "median_price")
    assert client.asked == [(ch_cells.SALES_CELLS, {
        "res": 9, "south": 48.5, "north": 49.0, "west": 6.0, "east": 7.0, "limit": 1})]
    feature, = fc["features"]
    assert feature["id"] == "613047304015839231"
    assert feature["geometry"]["coordinates"] == [[[6.1, 48.6], [6.2, 48.6], [6.2, 48.7], [6.1, 48.6]]]
    assert feature["properties"]["value"] == 150000.0
    assert (fc["res"], fc["metric"], fc["source"], fc["truncated"]) == (9, "median_price", "dvf", True)


def test_when_clickhouse_fails_the_map_still_gets_its_cells(dvf, monkeypatch, caplog):
    class Down:
        def query(self, sql, params):
            raise ch.Unreachable("ConnectError")

    expected = data.cells(NANCY_BOX, 8)
    monkeypatch.setenv(ch.URL_ENV, "http://reader:pw@clickhouse:8123/arpent")
    monkeypatch.setattr(ch, "connect", lambda: Down())
    assert data.cells(NANCY_BOX, 8) == expected
    assert "clickhouse: sales_cells failed (Unreachable: ConnectError)" in caplog.text


# --- DuckDB's side of the contract -----------------------------------------------------------

def test_cells_with_as_many_sales_come_in_the_order_of_their_ids(tmp_path, monkeypatch):
    """Ids as numbers, not as the text they leave as: 9 < 10 < 100."""
    path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE dvf_h3 AS
        SELECT 8::UTINYINT AS res, cell::UBIGINT AS cell, 48.0 AS lat, 6.0 AS lng, n::BIGINT AS n,
               1.0 AS median_ppsqm, 1.0 AS p25_ppsqm, 1.0 AS p75_ppsqm, 1.0 AS median_price,
               1.0 AS median_surface, 0::BIGINT AS n_maison, n::BIGINT AS n_appart,
               NULL::DOUBLE AS median_ppsqm_maison, 1.0 AS median_ppsqm_appart,
               2024 AS last_year, 'Nancy' AS commune, '54395' AS code_commune
        FROM (VALUES (100, 2), (9, 2), (10, 2), (7, 5), (1000, 1)) AS t(cell, n)""")
    con.close()
    world.point_duck_at(monkeypatch, path, tmp_path / "listings.db")
    # The outline of a made-up id is not the point here.
    monkeypatch.setattr(data, "_CELL_COLUMNS",
                        data._CELL_COLUMNS.replace("h3_cell_to_boundary_wkt(cell)", "''"))
    assert [r["cell"] for r in data._sales_cells(FRANCE, 8)] == ["7", "9", "10", "100", "1000"]
    monkeypatch.setattr(data, "CELL_LIMIT", 3)
    assert [r["cell"] for r in data._sales_cells(FRANCE, 8)] == ["7", "9", "10"]


def test_the_duckdb_cells_are_those_of_the_box_and_the_resolution(dvf):
    rows = data._sales_cells(NANCY_BOX, 10)
    assert rows and all(48.62 <= r["lat"] <= 48.76 and 6.10 <= r["lng"] <= 6.26 for r in rows)
    assert [r["n"] for r in rows] == sorted((r["n"] for r in rows), reverse=True)
    assert len({r["cell"] for r in rows}) == len(rows)
    assert not data._sales_cells(NANCY_BOX, 4)
    megeve = data._sales_cells((6.5, 45.8, 6.7, 45.95), 9)
    assert megeve and all(r["median_ppsqm_appart"] is None and r["n_appart"] == 0 for r in megeve)


# --- Both engines, the same answer -----------------------------------------------------------

def _boxes() -> list[tuple[tuple[float, float, float, float], int]]:
    """Views of every resolution: the whole country, each town, slivers,
    empty and inverted boxes, and a few hundred drawn at random."""
    out = []
    for res in (4, 5, 6, 7, 8, 9, 10, 11, 300):
        out += [(FRANCE, res), (NANCY_BOX, res), ((6.5, 45.8, 6.7, 45.95), res)]
    out += [
        ((6.18, 48.69, 6.18, 48.69), 10),                    # a point
        ((6.26, 48.76, 6.10, 48.62), 9),                     # inverted: nothing
        ((0.0, 0.0, 1.0, 1.0), 8),                           # off the data
        ((-180.0, -90.0, 180.0, 90.0), 10),                  # the planet
        ((float("-inf"), float("-inf"), float("inf"), float("inf")), 7),
        ((float("nan"), 41.0, 10.0, 52.0), 7),               # NaN compares to nothing
        ((6, 48, 7, 49), 8),                                 # integers, as a script would pass
    ]
    rng = random.Random(20261228)
    for _ in range(300):
        lat, lng = rng.choice((world.NANCY, world.MEGEVE, (47.02, 2.0), (44.0, 1.0)))
        half = rng.choice((0.0005, 0.002, 0.01, 0.05, 0.5))
        south, west = lat + rng.uniform(-half, half) - half, lng + rng.uniform(-half, half) - half
        out.append(((west, south, west + 2 * half, south + 2 * half), rng.choice((5, 6, 7, 8, 9, 10))))
    return out


def _typed(rows: list[dict]) -> list[list[tuple]]:
    return [[(name, type(value), value) for name, value in row.items()] for row in rows]


@pytest.fixture
def loaded(dvf, clickhouse_server):  # noqa: F811
    con = load.open_duck(str(dvf), [DVF_H3])
    try:
        assert load.load(clickhouse_server, con, DVF_H3) == "loaded"
    finally:
        con.close()
    return clickhouse_server


@world.needs_server
def test_both_engines_return_the_same_rows_values_and_order(loaded):
    seen = 0
    for box, res in _boxes():
        expected = data._sales_cells(box, res)
        got = ch_cells.sales_cells(loaded, box, res, data.CELL_LIMIT)
        assert _typed(got) == _typed(expected), (box, res)
        seen += len(got)
    # The comparison was of something: thousands of rows, NULLs among them.
    assert seen > 3_000
    everything = ch_cells.sales_cells(loaded, FRANCE, 10, data.CELL_LIMIT)
    for column in ("median_ppsqm_appart", "median_price", "commune", "code_commune"):
        assert any(r[column] is None for r in everything), column
        assert any(r[column] is not None for r in everything), column


@world.needs_server
@pytest.mark.parametrize("limit", [1, 2, 7, 50, 199])
def test_a_truncated_view_keeps_the_same_cells_in_both_engines(loaded, monkeypatch, limit):
    """Dozens of cells hold one sale: which of them survive the cut is the
    tie-break's doing, and both engines must break ties alike."""
    monkeypatch.setattr(data, "CELL_LIMIT", limit)
    for res in (8, 9, 10):
        expected = data._sales_cells(FRANCE, res)
        assert _typed(ch_cells.sales_cells(loaded, FRANCE, res, limit)) == _typed(expected)
    assert len(expected) == limit  # resolution 10 has more cells than any of the limits


@world.needs_server
def test_the_map_gets_the_same_collection_from_either_engine(loaded, monkeypatch):
    with monkeypatch.context() as only_clickhouse:
        only_clickhouse.setattr(data, "_sales_cells", lambda *a: pytest.fail("DuckDB was asked"))
        through_clickhouse = [data.cells(box, res, metric)
                              for box, res in _boxes()[:30] for metric in ("median_ppsqm", "n")]
    monkeypatch.delenv(ch.URL_ENV, raising=False)
    through_duckdb = [data.cells(box, res, metric)
                      for box, res in _boxes()[:30] for metric in ("median_ppsqm", "n")]
    assert through_clickhouse == through_duckdb
    assert any(fc["features"] for fc in through_duckdb)


@world.needs_server
def test_before_the_first_load_the_cells_come_from_duckdb(dvf, clickhouse_server, caplog):  # noqa: F811
    """`ARPENT_CLICKHOUSE_URL` set on a server nothing was loaded into yet."""
    expected = data._sales_cells(NANCY_BOX, 8)
    assert data.cells(NANCY_BOX, 8)["features"]
    assert "clickhouse: sales_cells failed (ClickHouseError: Code: 60." in caplog.text
    assert [f["id"] for f in data.cells(NANCY_BOX, 8)["features"]] == [r["cell"] for r in expected]
