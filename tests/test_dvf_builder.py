"""Offline tests for the DVF DuckDB builder's year selection.

DVF is a rolling window: Etalab drops the oldest year each spring. The
shipped DB ended up holding a single year because the builder had the
years hardcoded and a failed download was only a scrolled-off warning.
Then the file tree it probed was archived at 2025 while data.gouv.fr went on
publishing 2026: the years and their URLs now come from the dataset's API.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from contextlib import closing
from pathlib import Path

import duckdb
import pytest

from arpent import opendata

from .conftest import require_h3

_SPEC = importlib.util.spec_from_file_location(
    "build_dvf", Path(__file__).resolve().parent.parent / "docker" / "dvf" / "build_dvf.py"
)
build_dvf = importlib.util.module_from_spec(_SPEC)
sys.modules["build_dvf"] = build_dvf
_SPEC.loader.exec_module(build_dvf)


API = "https://static.data.gouv.fr/resources/demandes-de-valeurs-foncieres-geolocalisees"


def resource(name: str, title: str = "DVF") -> dict:
    return {"title": title, "url": f"{API}/20261020-114825/{name}"}


# The dataset as data.gouv.fr listed it in December 2026.
RELEASE = [
    resource("full-2021-s2.csv.gz"),
    resource("full-2022.csv.gz"),
    resource("full-2023.csv.gz"),
    resource("full-2024.csv.gz"),
    resource("full-2025.csv.gz"),
    resource("full-2026-s1.csv.gz"),
    resource("dvf.csv.gz", "DVF juillet 2021 - juin 2026 - fichier unique"),
    {"title": "Documentation", "url": "https://www.data.gouv.fr/fr/datasets/x/#/resources/y"},
    {"title": "[ARCHIVE] CSV", "url": "https://files.data.gouv.fr/geo-dvf/latest/csv/"},
]


def test_every_published_year_is_found_including_a_half_year():
    files = build_dvf.published_files(RELEASE)
    assert list(files) == [2021, 2022, 2023, 2024, 2025, 2026]
    assert files[2026].endswith("/full-2026-s1.csv.gz")
    assert files[2021].endswith("/full-2021-s2.csv.gz")


def test_the_single_file_export_and_other_resources_are_ignored():
    files = build_dvf.published_files(RELEASE)
    assert not any(url.endswith("/dvf.csv.gz") for url in files.values())
    assert all("/full-" in url for url in files.values())


def test_years_come_out_oldest_first_whatever_the_listing_order():
    files = build_dvf.published_files(list(reversed(RELEASE)))
    assert list(files) == sorted(files)


@pytest.mark.parametrize("order", [1, -1])
def test_a_whole_year_wins_over_its_half_year(order):
    both = [resource("full-2026-s1.csv.gz"), resource("full-2026.csv.gz")][::order]
    assert build_dvf.published_files(both)[2026].endswith("/full-2026.csv.gz")


def test_a_resource_without_url_is_skipped():
    assert build_dvf.published_files([{"title": "x"}, {"url": None}]) == {}


class FakeResponse:
    def __init__(self, payload: dict):
        self.payload = json.dumps(payload).encode()

    def read(self, *args):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_discover_reads_the_dataset_api(monkeypatch):
    seen: list[str] = []

    def fake(url, timeout=None):
        seen.append(url)
        return FakeResponse({"resources": RELEASE})

    monkeypatch.setattr(build_dvf.urllib.request, "urlopen", fake)
    assert build_dvf.discover_years() == [2021, 2022, 2023, 2024, 2025, 2026]
    assert seen == [build_dvf.DATASET_API]


def test_discover_returns_empty_when_the_api_is_unreachable(monkeypatch, capsys):
    def fake(url, timeout=None):
        raise OSError("network down")

    monkeypatch.setattr(build_dvf.urllib.request, "urlopen", fake)
    assert build_dvf.discover_years() == []
    assert "listing failed" in capsys.readouterr().out


def test_discover_returns_empty_when_nothing_is_published(monkeypatch):
    monkeypatch.setattr(build_dvf.urllib.request, "urlopen",
                        lambda url, timeout=None: FakeResponse({"resources": []}))
    assert build_dvf.discover_years() == []


def test_the_archived_tree_is_no_longer_the_source():
    """files.data.gouv.fr/geo-dvf/latest is frozen at 2025 and due to go."""
    assert "files.data.gouv.fr/geo-dvf" not in build_dvf.DATASET_API
    assert not hasattr(build_dvf, "BASE")


def test_default_is_auto_discovery():
    assert build_dvf.DEFAULT_YEARS == "auto"


@pytest.mark.parametrize("raw,expected", [
    ("2023,2024", [2023, 2024]),
    (" 2025 ", [2025]),
    ("2021,,2022", [2021, 2022]),
])
def test_explicit_year_list_is_parsed(raw, expected):
    assert [int(y) for y in raw.split(",") if y.strip()] == expected


async def test_search_reads_the_built_schema_and_limits_the_filtered_sales(tmp_path, monkeypatch):
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._init_schema(con)
        con.execute("""
            INSERT INTO dvf (date_mutation, year, nature_mutation, code_commune, code_postal,
                             nom_commune, type_local, adresse_nom_voie, price_per_sqm) VALUES
            ('2024-01-02', 2024, 'Vente', '54395', '54000', 'Nancy', 'Appartement', 'RUE A', 1800),
            ('2024-06-03', 2024, 'Vente', '54395', '54000', 'Nancy', 'Appartement', 'RUE B', 2100),
            ('2024-11-04', 2024, 'Vente', '54395', '54000', 'Nancy', 'Maison', 'RUE C', 2400)
        """)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    sale, = await opendata.dvf_search(
        code_insee="54395", code_postal="54000", nom_commune="nancy",
        type_local="appartement", year_min=2024, year_max=2024, limit=1,
    )
    assert (sale.date, sale.adresse, sale.price_per_sqm) == ("2024-06-03", "RUE B", 2100)
    assert await opendata.dvf_search(code_insee="99999") == []


def test_rebuild_regenerates_the_h3_grid(tmp_path):
    """The map reads `dvf_h3`; a DVF rebuild has to refresh it in the same run,
    or the grid silently describes last year's sales."""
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


def test_missing_builders_still_report_the_existing_sales(tmp_path, monkeypatch, capsys):
    db = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(db))
    build_dvf._init_schema(con)
    con.execute("INSERT INTO dvf (year) VALUES (2024), (2024), (2025)")
    con.close()
    monkeypatch.setattr(build_dvf, "__file__", str(tmp_path / "build_dvf.py"))
    monkeypatch.setattr(build_dvf, "fetch_published_files", lambda: {2025: "unused"})
    monkeypatch.setattr(build_dvf, "_download", lambda *a: False)
    monkeypatch.setenv("DVF_DB_PATH", str(db))
    monkeypatch.setenv("DVF_TMP_DIR", str(tmp_path))
    monkeypatch.setenv("DVF_YEARS", "auto")
    for step in ("H3", "SECTIONS", "POIS", "PLACES", "RENTS"):
        monkeypatch.delenv(f"DVF_SKIP_{step}", raising=False)

    assert build_dvf.main() == 0
    out = capsys.readouterr().out
    assert "build_h3.py missing — skipping the H3 grid" in out
    assert "build_sections.py missing — skipping the cadastral sections" in out
    assert "build_pois.py missing — skipping stations and schools" in out
    assert "build_places.py missing — skipping shops, health and stops" in out
    assert "build_rents.py missing — skipping the rents per commune" in out
    assert "DONE — DB total: 3 rows over 2 year(s)" in out


def test_a_failed_rents_reference_does_not_fail_the_sales_build(monkeypatch, tmp_path, capsys):
    """build_rents.py is loaded by path and its failure only reported, like the grid.
    Its `build` is swapped for one that fails as an unreachable data.gouv.fr would."""
    import importlib.util

    original = importlib.util.spec_from_file_location

    def spec(name, path, *a, **kw):
        found = original(name, path, *a, **kw)
        if name == "build_rents":
            load = found.loader.exec_module

            def exec_module(module):
                load(module)
                module.build = lambda db_path: (_ for _ in ()).throw(
                    OSError("data.gouv.fr unreachable"))
            found.loader.exec_module = exec_module
        return found

    monkeypatch.setattr(importlib.util, "spec_from_file_location", spec)
    build_dvf._build_rents(tmp_path / "dvf.duckdb")
    out = capsys.readouterr().out
    assert "rents failed (OSError: data.gouv.fr unreachable)" in out
    assert "build_rents.py" in out


def test_a_places_failure_is_reported_not_raised(monkeypatch, tmp_path, capsys):
    import importlib.util

    original = importlib.util.spec_from_file_location

    def spec(name, path, *a, **kw):
        found = original(name, path, *a, **kw)
        if name == "build_places":
            load = found.loader.exec_module

            def exec_module(module):
                load(module)
                module.build = lambda db_path: (_ for _ in ()).throw(
                    OSError("insee.fr unreachable"))
            found.loader.exec_module = exec_module
        return found

    monkeypatch.setattr(importlib.util, "spec_from_file_location", spec)
    build_dvf._build_places(tmp_path / "dvf.duckdb")
    out = capsys.readouterr().out
    assert "shops, health and stops failed (OSError: insee.fr unreachable)" in out
    assert "build_places.py" in out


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


def test_a_requested_year_that_is_not_published_is_reported(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build_dvf, "fetch_published_files", lambda: {2025: f"{API}/full-2025.csv.gz"})
    monkeypatch.setattr(build_dvf, "_download", lambda *a: pytest.fail("nothing to download"))
    monkeypatch.setenv("DVF_YEARS", "1999")
    monkeypatch.setenv("DVF_DB_PATH", str(tmp_path / "dvf.duckdb"))
    for step in ("H3", "SECTIONS", "POIS", "PLACES", "RENTS"):
        monkeypatch.setenv(f"DVF_SKIP_{step}", "1")
    assert build_dvf.main() == 1
    out = capsys.readouterr().out
    assert "1999: not published on data.gouv.fr" in out
    assert "requested but absent: [1999]" in out


def test_the_build_aborts_when_the_listing_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(build_dvf, "fetch_published_files", dict)
    monkeypatch.setenv("DVF_DB_PATH", str(tmp_path / "dvf.duckdb"))
    assert build_dvf.main() == 1
    assert not (tmp_path / "dvf.duckdb").exists()


def test_downloads_go_to_dvf_tmp_dir(monkeypatch, tmp_path):
    # A few GB of .csv.gz: `arpent-init` puts them on the data disk, not in the
    # container's 256 MB /tmp.
    seen = []
    monkeypatch.setattr(build_dvf, "fetch_published_files", lambda: {2025: f"{API}/full-2025.csv.gz"})
    monkeypatch.setattr(build_dvf, "_download", lambda y, url, dest: seen.append(dest) or False)
    monkeypatch.setenv("DVF_YEARS", "2025")
    monkeypatch.setenv("DVF_DB_PATH", str(tmp_path / "dvf.duckdb"))
    monkeypatch.setenv("DVF_TMP_DIR", str(tmp_path / "dl"))
    for step in ("H3", "SECTIONS", "POIS", "PLACES", "RENTS"):
        monkeypatch.setenv(f"DVF_SKIP_{step}", "1")
    assert build_dvf.main() == 1
    assert seen == [tmp_path / "dl" / "dvf-2025.csv.gz"]
    assert (tmp_path / "dl").is_dir()
