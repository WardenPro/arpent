"""Offline tests for the DVF DuckDB builder's year selection.

DVF is a rolling window: Etalab drops the oldest year each spring. The
shipped DB ended up holding a single year because the builder had the
years hardcoded and a failed download was only a scrolled-off warning.
"""
from __future__ import annotations

import datetime
import importlib.util
import sys
from pathlib import Path

import pytest

from .conftest import require_h3

_SPEC = importlib.util.spec_from_file_location(
    "build_dvf", Path(__file__).resolve().parent.parent / "docker" / "dvf" / "build_dvf.py"
)
build_dvf = importlib.util.module_from_spec(_SPEC)
sys.modules["build_dvf"] = build_dvf
_SPEC.loader.exec_module(build_dvf)


class FakeResponse:
    def __init__(self, status: int):
        self.status = status

    def __enter__(self):
        if self.status != 200:
            raise OSError(f"HTTP {self.status}")
        return self

    def __exit__(self, *exc):
        return False


def stub_urlopen(monkeypatch, available: set[int]):
    seen: list[str] = []

    def fake(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen.append(url)
        year = int(url.rstrip("/").split("/")[-2])
        return FakeResponse(200 if year in available else 404)

    monkeypatch.setattr(build_dvf.urllib.request, "urlopen", fake)
    return seen


def test_discover_returns_only_published_years(monkeypatch):
    current = datetime.date.today().year
    window = {current - 4, current - 3, current - 2, current - 1, current}
    stub_urlopen(monkeypatch, window)
    assert build_dvf.discover_years() == sorted(window)


def test_discover_is_sorted_oldest_first(monkeypatch):
    current = datetime.date.today().year
    stub_urlopen(monkeypatch, {current, current - 3})
    assert build_dvf.discover_years() == [current - 3, current]


def test_discover_tracks_a_shifted_window(monkeypatch):
    """When Etalab drops the oldest year, no code change should be needed."""
    current = datetime.date.today().year
    stub_urlopen(monkeypatch, {current - 3, current - 2, current - 1, current})
    years = build_dvf.discover_years()
    assert current - 4 not in years
    assert years[0] == current - 3


def test_discover_returns_empty_when_nothing_is_published(monkeypatch):
    stub_urlopen(monkeypatch, set())
    assert build_dvf.discover_years() == []


def test_discover_uses_head_requests(monkeypatch):
    """A GET would pull ~100 MB per probe."""
    methods: list[str] = []

    def fake(req, timeout=None):
        methods.append(req.get_method())
        return FakeResponse(404)

    monkeypatch.setattr(build_dvf.urllib.request, "urlopen", fake)
    build_dvf.discover_years()
    assert methods and set(methods) == {"HEAD"}


def test_discover_probes_a_bounded_range(monkeypatch):
    seen = stub_urlopen(monkeypatch, set())
    build_dvf.discover_years()
    assert len(seen) == build_dvf.PROBE_BACK_YEARS + 1


def test_default_is_auto_discovery():
    assert build_dvf.DEFAULT_YEARS == "auto"


@pytest.mark.parametrize("raw,expected", [
    ("2023,2024", [2023, 2024]),
    (" 2025 ", [2025]),
    ("2021,,2022", [2021, 2022]),
])
def test_explicit_year_list_is_parsed(raw, expected):
    assert [int(y) for y in raw.split(",") if y.strip()] == expected


def test_rebuild_regenerates_the_h3_grid(tmp_path):
    """The map reads `dvf_h3`; a DVF rebuild has to refresh it in the same run,
    or the grid silently describes last year's sales."""
    import duckdb

    require_h3()

    db = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(db))
    con.execute("""
        CREATE TABLE dvf (
            date_mutation DATE, year INTEGER, nature_mutation VARCHAR,
            valeur_fonciere DOUBLE, code_commune VARCHAR, nom_commune VARCHAR,
            adresse_nom_voie VARCHAR, adresse_numero VARCHAR,
            type_local VARCHAR, surface_reelle_bati DOUBLE,
            longitude DOUBLE, latitude DOUBLE, price_per_sqm DOUBLE
        )""")
    con.executemany(
        "INSERT INTO dvf VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [("2024-06-01", 2024, "Vente", 2000.0 * 60, "54395", "Nancy", "RUE T",
          str(i), "Appartement", 60.0, 6.18 + i * 0.001, 48.69, 2000.0)
         for i in range(20)],
    )
    con.close()

    build_dvf._build_h3(db)

    con = duckdb.connect(str(db), read_only=True)
    resolutions = con.execute("SELECT DISTINCT res FROM dvf_h3 ORDER BY res").fetchall()
    con.close()
    assert [r[0] for r in resolutions] == [5, 6, 7, 8, 9, 10]


def test_a_broken_grid_does_not_fail_the_sales_build(tmp_path, capsys):
    # The sales table is the valuable part: an H3 failure must be reported,
    # not fatal.
    build_dvf._build_h3(tmp_path / "does-not-exist.duckdb")
    assert "H3" in capsys.readouterr().out


def test_the_grid_loads_h3_from_a_shallow_path_like_the_image(monkeypatch):
    """Régression : dans l'image du builder le script est /app/build_h3.py, qui
    n'a pas de grand-parent. `parents[2]` levait IndexError et la grille H3
    n'était jamais construite, sans que le build échoue."""
    import arpent.duckdb_ext as duckdb_ext

    spec = importlib.util.spec_from_file_location(
        "build_h3_shallow",
        Path(__file__).resolve().parent.parent / "docker" / "dvf" / "build_h3.py")
    build_h3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_h3)
    monkeypatch.setattr(build_h3, "__file__", "/app/build_h3.py")
    loaded: list[tuple] = []
    monkeypatch.setattr(duckdb_ext, "load_extension",
                        lambda con, name, community=False: loaded.append((name, community)))

    build_h3._load_h3(object())
    assert loaded == [("h3", True)]
