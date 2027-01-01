"""The chat's price chart (tools/price_history.py) and the UI tools that show
it (assistant/ui_tools.py), on a small DVF world: Talence and two neighbours,
and a town in arrondissements."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from types import SimpleNamespace

import duckdb
import pytest

from arpent import duck, opendata, store
from arpent.assistant import ui_tools
from arpent.tools import price_history

from .conftest import require_h3
from .test_web import DVF_COLUMNS, DVF_DDL

TODAY = dt.date(2026, 7, 1)
# (code, name, lat, lng, €/m² in Q1 2022, € gained per quarter)
TOWNS = [
    ("33522", "Talence", 44.80, -0.59, 4000.0, -20.0),
    ("33318", "Pessac", 44.81, -0.63, 3500.0, 10.0),
    ("33281", "Mérignac", 44.84, -0.65, 3800.0, 0.0),
    ("33063", "Lormont", 44.88, -0.52, 2800.0, 0.0),
    ("69381", "Lyon 1er Arrondissement", 45.77, 4.83, 5000.0, 0.0),
    ("69382", "Lyon 2e Arrondissement", 45.75, 4.83, 6000.0, 0.0),
]


def _sales() -> list[tuple]:
    rows: list[tuple] = []
    for code, name, lat, lng, base, step in TOWNS:
        for q in range(18):  # Q1 2022 → Q2 2026
            year, quarter = 2022 + q // 4, q % 4 + 1
            sold = 2 if (code == "33522" and q == 5) else 5  # one thin quarter
            for k in range(sold):
                ppsqm = base + step * q + (k - 2) * 10
                surface = 40.0 + k
                rows.append((
                    f"{year}-{3 * quarter - 1:02d}-15", year, "Vente", ppsqm * surface,
                    code, name, "RUE TEST", str(len(rows) + 1), "Appartement", surface,
                    None, lng + k * 0.001, lat, ppsqm,
                ))
    # A house in Talence: kept out of the flats' chart.
    rows.append(("2024-02-15", 2024, "Vente", 900_000.0, "33522", "Talence", "RUE MAISON",
                 "1", "Maison", 100.0, 300.0, -0.59, 44.80, 9000.0))
    return rows


@pytest.fixture
def dvf(tmp_path, monkeypatch):
    require_h3()
    path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(path))
    con.execute(DVF_DDL)
    con.executemany(f"INSERT INTO dvf ({DVF_COLUMNS}) VALUES ({','.join('?' * 14)})", _sales())
    con.close()
    listings = tmp_path / "listings.db"
    conn = sqlite3.connect(listings)
    conn.executescript(store._SCHEMA)
    conn.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(path))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(path))
    monkeypatch.setattr(duck, "_con", None)
    yield
    duck.close()


def test_a_town_against_its_department_and_its_neighbours(dvf):
    out = price_history.price_history("talence", today=TODAY)
    assert out and out["type"] == "chart" and out["kind"] == "line"
    assert out["title"] == "Prix médian au m² des appartements, Talence"
    assert out["x"][0] == "T1 2022" and out["x"][-1] == "T2 2026" and len(out["x"]) == 18
    assert out["subtitle"].endswith("T1 2022 à T2 2026")
    town, dep = out["views"][0]["series"]
    assert out["views"][0]["label"] == "Ville" and dep["name"] == "Département 33"
    # Median of 4000-20q ± 10: the trend is measured, the house left out.
    assert town["values"][0] == 4000 and town["values"][-1] == 4000 - 20 * 17
    # Two sales that quarter: a gap, not a guess.
    assert town["values"][5] is None and town["n"][5] == 2
    sectors = out["views"][1]
    assert sectors["label"] == "Communes voisines"
    names = [s["name"] for s in sectors["series"]]
    assert names[0] == "Talence" and set(names[1:]) == {"Pessac", "Mérignac", "Lormont"}
    assert len(names) <= price_history.MAX_SECTORS


def test_houses_and_a_start_year(dvf):
    out = price_history.price_history("Talence", "house", since_year=2024, today=TODAY)
    # One house sale: below the floor, so the line has no point.
    assert out and out["views"][0]["series"][0]["values"] == [None]
    assert "maisons" in out["title"]


def test_a_city_in_arrondissements(dvf):
    out = price_history.price_history("Lyon", today=TODAY)
    assert out and out["title"].endswith(", Lyon")
    assert out["views"][0]["series"][0]["name"] == "Lyon"
    assert out["views"][0]["series"][0]["values"][0] == 5500  # both arrondissements pooled
    arr = out["views"][1]
    assert arr["label"] == "Arrondissements"
    assert {s["name"] for s in arr["series"]} == {"1er arr.", "2e arr."}


def test_unknown_town_and_insee_code(dvf):
    assert price_history.price_history("Atlantide", today=TODAY) is None
    out = price_history.price_history("33318", today=TODAY)
    assert out and out["title"].endswith("Pessac")


def test_the_tool_answers_with_the_figures_to_quote(dvf, monkeypatch):
    # The tool takes no date: without this, the window moves past the sales with the years.
    class Today(dt.date):
        today = classmethod(lambda cls: TODAY)

    monkeypatch.setattr(price_history, "dt", SimpleNamespace(date=Today))
    text, block = ui_tools.handle("present_price_chart", {"commune": "Talence"}, lambda ids: set())
    assert block and block["type"] == "chart"
    summary = json.loads(text)
    town = summary["courbes"][0]
    assert town["serie"] == "Talence" and town["vue"] == "Ville"
    assert town["dernier"] == block["views"][0]["series"][0]["values"][-1]
    assert town["depuis"] == "T1 2022" and town["evolution_pct"] < 0


def test_the_tool_refuses_without_a_town_or_a_base():
    text, block = ui_tools.handle("present_price_chart", {}, lambda ids: set())
    assert block is None and "commune" in json.loads(text)["error"]

    def broken(*a):
        raise RuntimeError("no dvf.duckdb")
    text, block = ui_tools.present_price_chart({"commune": "Paris"}, broken)
    assert block is None and "DVF" in json.loads(text)["error"]
    text, block = ui_tools.present_price_chart({"commune": "Nulle-Part"}, lambda *a: None)
    assert block is None and "Nulle-Part" in json.loads(text)["error"]


def test_a_chart_of_the_models_own_figures():
    args = {"title": "Prix au m² des 3 annonces", "kind": "bar", "unit": "€/m²",
            "labels": ["A", "B", "C"], "source": "search_cache",
            "series": [{"name": "Annonce", "values": [1724, 1767, "x"]},
                       {"name": "Marché", "values": [4025, 4025, 4025]}]}
    text, block = ui_tools.handle("present_chart", args, lambda ids: set())
    assert block and block["kind"] == "bar" and block["source"] == "search_cache"
    assert block["views"][0]["series"][0]["values"] == [1724.0, 1767.0, None]
    assert json.loads(text) == {"shown": "Prix au m² des 3 annonces"}


@pytest.mark.parametrize("bad", [
    {"title": "", "kind": "bar", "labels": ["A"], "series": [{"name": "s", "values": [1]}], "source": "x"},
    {"title": "t", "kind": "bar", "labels": ["A"], "series": [{"name": "s", "values": [1]}]},
    {"title": "t", "kind": "bar", "labels": ["A", "B"], "series": [{"name": "s", "values": [1]}],
     "source": "x"},
    {"title": "t", "kind": "bar", "labels": ["A"], "series": [{"name": "s", "values": [None]}],
     "source": "x"},
    {"title": "t", "kind": "bar", "labels": ["A"], "series": "nope", "source": "x"},
])
def test_a_chart_without_its_figures_is_refused(bad):
    text, block = ui_tools.present_chart(bad)
    assert block is None and "error" in json.loads(text)


def test_values_that_are_not_numbers():
    assert ui_tools._number(True) is None and ui_tools._number(float("nan")) is None
    assert ui_tools._number(1e13) is None and ui_tools._number(3) == 3.0
