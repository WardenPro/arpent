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


# ------------------------------------------------------------ row order
#
# DuckDB skips the row groups whose min and max a filter cannot match, so the
# order the rows are stored in decides what a query reads. The builders write
# both tables in the order of their readers and mark them once they are.

def _load_h3_builder():
    spec = importlib.util.spec_from_file_location(
        "build_h3_order", Path(build_dvf.__file__).with_name("build_h3.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# (commune, parcel, date, year): in the order Etalab publishes them, a year
# after the other, and not in the order of the communes inside a year.
SCATTERED = [
    ("69123", "69123000AB0002", "2024-03-01", 2024),
    ("54395", "54395000AC0009", "2024-05-02", 2024),
    ("54395", "54395000AB0001", "2024-07-03", 2024),
    (None, None, "2024-08-08", 2024),
    ("69123", "69123000AB0002", "2023-01-04", 2023),
    ("54395", "54395000AB0001", "2025-02-05", 2025),
    ("54395", "54395000AB0001", "2023-09-06", 2023),
    ("01001", None, "2025-04-07", 2025),
]
IN_ORDER = [
    ("01001", None, "2025-04-07"),
    ("54395", "54395000AB0001", "2023-09-06"),
    ("54395", "54395000AB0001", "2024-07-03"),
    ("54395", "54395000AB0001", "2025-02-05"),
    ("54395", "54395000AC0009", "2024-05-02"),
    ("69123", "69123000AB0002", "2023-01-04"),
    ("69123", "69123000AB0002", "2024-03-01"),
    (None, None, "2024-08-08"),
]
_STORED = ("SELECT code_commune, id_parcelle, strftime(date_mutation, '%Y-%m-%d') "
           "FROM dvf ORDER BY rowid")


def _scatter(con, rows=SCATTERED) -> None:
    con.executemany(
        "INSERT INTO dvf (code_commune, id_parcelle, date_mutation, year, valeur_fonciere) "
        "VALUES (?, ?, ?, ?, 1000.0)", rows)


def _indexes(con) -> list[str]:
    return [r[0] for r in con.execute(
        "SELECT index_name FROM duckdb_indexes() ORDER BY index_name").fetchall()]


SALES_INDEXES = ["idx_dvf_code_commune", "idx_dvf_code_postal", "idx_dvf_type_local",
                 "idx_dvf_year"]


def _sales_file(tmp_path, rows=SCATTERED) -> Path:
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._init_schema(con)
        _scatter(con, rows)
    return db


def _beside(db: Path) -> list[str]:
    return sorted(p.name for p in db.parent.iterdir())


def test_the_sales_order_is_the_one_the_readers_were_measured_on():
    assert build_dvf.ORDER == "code_commune, id_parcelle, date_mutation"
    assert build_dvf.MARK == "rows ordered by code_commune, id_parcelle, date_mutation"


def test_sorting_stores_the_sales_by_commune_then_parcel_then_date(tmp_path):
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(str(db))) as con:
        assert not build_dvf.is_tidy(con)
        build_dvf.sort(con)
        assert con.execute(_STORED).fetchall() == IN_ORDER
        assert build_dvf.is_tidy(con)
        assert _indexes(con) == SALES_INDEXES
        # Every column came back, not only the three of the order.
        assert con.execute("SELECT count(*), sum(valeur_fonciere), count(DISTINCT year) "
                           "FROM dvf").fetchone() == (8, 8000.0, 3)
    # The rows waited in a file next to the base: nothing of it is left.
    assert _beside(db) == ["dvf.duckdb"]
    # Checkpointed: the order and the mark are in the file, not in a WAL.
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == IN_ORDER
        assert build_dvf.is_tidy(con)


def test_sorting_a_department_at_a_time_is_the_order_by_of_the_whole_table(tmp_path):
    # Codes of every shape, several of them sharing their first two characters
    # and some shorter than that: the pieces put end to end are one ORDER BY.
    codes = ["75101", "2A004", "2B033", "97101", "97411", "01001", "01002", "0", "", "7",
             "75", "751", "2a004", "99", None, "54395", "54", "69123", "69", "é1", None]
    rows = [(code, f"P{(i * 7) % 5}" if i % 4 else None, f"2024-0{1 + i % 9}-1{i % 9}", 2024)
            for i, code in enumerate(codes * 3)]
    db = _sales_file(tmp_path, rows)
    with closing(duckdb.connect(str(db))) as con:
        expected = con.execute(
            "SELECT code_commune, id_parcelle, strftime(date_mutation, '%Y-%m-%d') FROM dvf "
            f"ORDER BY {build_dvf.ORDER}").fetchall()
        build_dvf.sort(con)
        assert con.execute(_STORED).fetchall() == expected
        assert len(expected) == 63 and expected[-1][0] is None and expected[0][0] == ""


def test_sorting_a_table_without_any_sale_leaves_it_empty_and_marked(tmp_path):
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._init_schema(con)
        build_dvf.sort(con)
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (0,)
        assert build_dvf.is_tidy(con) and _indexes(con) == SALES_INDEXES
    assert _beside(db) == ["dvf.duckdb"]


def test_a_file_without_sales_table_is_not_tidy(tmp_path):
    with closing(duckdb.connect(str(tmp_path / "empty.duckdb"))) as con:
        assert build_dvf.is_tidy(con) is False
        con.execute("CREATE TABLE dvf (code_commune VARCHAR)")
        con.execute("COMMENT ON TABLE dvf IS 'rows ordered by something else'")
        assert build_dvf.is_tidy(con) is False
        # The mark of another table is not this one's.
        con.execute("CREATE TABLE other (i INTEGER)")
        con.execute(f"COMMENT ON TABLE other IS '{build_dvf.MARK}'")
        con.execute("DROP TABLE dvf")
        assert build_dvf.is_tidy(con) is False


def test_sorting_twice_changes_nothing(tmp_path):
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(str(db))) as con:
        build_dvf.sort(con)
        build_dvf.sort(con)
        assert con.execute(_STORED).fetchall() == IN_ORDER
        assert _indexes(con) == SALES_INDEXES and build_dvf.is_tidy(con)


def test_tidying_a_file_built_before_the_order_keeps_every_sale(tmp_path):
    # Such a file may also predate `id_parcelle`.
    db = tmp_path / "old.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        con.execute("CREATE TABLE dvf (date_mutation DATE, year INTEGER, code_commune VARCHAR, "
                    "code_postal VARCHAR, type_local VARCHAR, valeur_fonciere DOUBLE, "
                    "nom_commune VARCHAR)")
        con.execute("INSERT INTO dvf VALUES "
                    "('2024-03-01', 2024, '69123', '69001', 'Maison', 3.0, 'Lyon'), "
                    "('2024-05-02', 2024, '54395', '54000', 'Appartement', 1.0, 'Nancy'), "
                    "('2023-05-02', 2023, '54395', '54000', 'Appartement', 2.0, 'Nancy')")
    build_dvf.tidy(db)
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute("SELECT code_commune, year, valeur_fonciere, id_parcelle FROM dvf "
                           "ORDER BY rowid").fetchall() == [
            ("54395", 2023, 2.0, None), ("54395", 2024, 1.0, None), ("69123", 2024, 3.0, None)]
        assert build_dvf.is_tidy(con) and _indexes(con) == SALES_INDEXES
        assert con.execute("SELECT * FROM dvf_communes").fetchall() == [
            ("54395", "Nancy"), ("69123", "Lyon")]
    assert _beside(db) == ["old.duckdb"]


def test_tidy_closes_the_file_even_when_it_fails(tmp_path, monkeypatch):
    db = _sales_file(tmp_path)
    monkeypatch.setattr(build_dvf, "sort", lambda con: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        build_dvf.tidy(db)
    # A second writer can open it: the first one let go.
    with closing(duckdb.connect(str(db))) as con:
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (8,)


def _dvf_csv(path: Path, rows: list[tuple]) -> Path:
    import gzip

    header = ("date_mutation,nature_mutation,valeur_fonciere,adresse_numero,adresse_suffixe,"
              "adresse_nom_voie,adresse_code_voie,code_postal,code_commune,nom_commune,"
              "code_departement,type_local,surface_reelle_bati,nombre_pieces_principales,"
              "surface_terrain,longitude,latitude,id_parcelle")
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(header + "\n")
        for date, commune, parcel in rows:
            fh.write(f"{date},Vente,120000,1,,RUE A,0001,{commune[:2]}000,{commune},Ville,"
                     f"{commune[:2]},Appartement,60,3,,6.18,48.69,{parcel}\n")
    return path


def _build(monkeypatch, tmp_path, years: dict[int, list[tuple]], requested: str = "auto") -> int:
    """`build_dvf.main()` on year files written here instead of downloaded."""
    monkeypatch.setattr(build_dvf, "fetch_published_files",
                        lambda: {y: f"{API}/full-{y}.csv.gz" for y in years})

    def download(year, url, dest):
        if years[year] is None:
            return False
        _dvf_csv(dest, years[year])
        return True

    monkeypatch.setattr(build_dvf, "_download", download)
    monkeypatch.setenv("DVF_YEARS", requested)
    monkeypatch.setenv("DVF_DB_PATH", str(tmp_path / "dvf.duckdb"))
    monkeypatch.setenv("DVF_TMP_DIR", str(tmp_path / "dl"))
    for step in ("H3", "SECTIONS", "POIS", "PLACES", "RENTS"):
        monkeypatch.setenv(f"DVF_SKIP_{step}", "1")
    return build_dvf.main()


YEAR_2024 = [("2024-03-01", "69123", "69123000AB0002"), ("2024-05-02", "54395", "54395000AC0009"),
             ("2024-07-03", "54395", "54395000AB0001")]
YEAR_2025 = [("2025-02-05", "54395", "54395000AB0001"), ("2025-04-07", "01001", "01001000ZA0001")]


def test_a_build_leaves_the_sales_in_order_with_their_indexes(monkeypatch, tmp_path, capsys):
    assert _build(monkeypatch, tmp_path, {2024: YEAR_2024, 2025: YEAR_2025}) == 0
    assert "[dvf] rows ordered by code_commune, id_parcelle, date_mutation in " in (
        capsys.readouterr().out)
    with closing(duckdb.connect(str(tmp_path / "dvf.duckdb"), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == [
            ("01001", "01001000ZA0001", "2025-04-07"),
            ("54395", "54395000AB0001", "2024-07-03"),
            ("54395", "54395000AB0001", "2025-02-05"),
            ("54395", "54395000AC0009", "2024-05-02"),
            ("69123", "69123000AB0002", "2024-03-01"),
        ]
        assert build_dvf.is_tidy(con) and _indexes(con) == SALES_INDEXES
        assert con.execute("SELECT price_per_sqm, code_postal FROM dvf "
                           "WHERE code_commune = '01001'").fetchone() == (2000.0, "01000")
    assert _beside(tmp_path / "dvf.duckdb") == ["dl", "dvf.duckdb"]


def test_a_refreshed_year_is_put_back_in_order(monkeypatch, tmp_path):
    assert _build(monkeypatch, tmp_path, {2024: YEAR_2024, 2025: YEAR_2025}) == 0
    # Etalab republishes 2025, with one more sale: it lands after every other row.
    more = YEAR_2025 + [("2025-11-11", "01001", "01001000AA0001")]
    assert _build(monkeypatch, tmp_path, {2025: more}) == 0
    with closing(duckdb.connect(str(tmp_path / "dvf.duckdb"), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == [
            ("01001", "01001000AA0001", "2025-11-11"),
            ("01001", "01001000ZA0001", "2025-04-07"),
            ("54395", "54395000AB0001", "2024-07-03"),
            ("54395", "54395000AB0001", "2025-02-05"),
            ("54395", "54395000AC0009", "2024-05-02"),
            ("69123", "69123000AB0002", "2024-03-01"),
        ]
        assert build_dvf.is_tidy(con) and _indexes(con) == SALES_INDEXES


def test_an_ingested_year_takes_the_mark_away_until_the_sort(tmp_path):
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(str(db))) as con:
        build_dvf.sort(con)
        assert build_dvf._ingest(con, 2025, _dvf_csv(tmp_path / "y.csv.gz", YEAR_2025)) == 2
        # Killed here, the file says the truth: its rows are not in order.
        assert not build_dvf.is_tidy(con)
        assert _indexes(con) == []
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (8,)  # 6 kept, 2 of 2025


def test_a_run_that_brings_no_year_does_not_rewrite_sales_already_in_order(
        monkeypatch, tmp_path, capsys):
    assert _build(monkeypatch, tmp_path, {2024: YEAR_2024}) == 0
    capsys.readouterr()
    monkeypatch.setattr(build_dvf, "sort", lambda con: pytest.fail("sorted again"))
    # data.gouv.fr answers, the file does not come.
    assert _build(monkeypatch, tmp_path, {2024: None}) == 0
    assert "rows ordered by" not in capsys.readouterr().out


def test_a_run_that_brings_no_year_still_orders_a_file_that_is_not(monkeypatch, tmp_path):
    db = _sales_file(tmp_path)
    assert _build(monkeypatch, tmp_path, {2024: None}) == 0
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == IN_ORDER and build_dvf.is_tidy(con)


# A sort empties the table once every row is safe in the file next to it, then
# fills it again. Killed in between, the sales are in that file alone.

def _killed_mid_sort(tmp_path) -> Path:
    """The file of a sort killed after it emptied the table."""
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(str(db))) as con:
        con.execute(f"ATTACH '{db}.sorting' AS sorting")
        build_dvf._sorted_copy(con)
        con.execute("DETACH sorting")
        con.execute("TRUNCATE dvf")
    return db


def test_the_sales_of_a_sort_killed_halfway_are_put_back(tmp_path, capsys):
    db = _killed_mid_sort(tmp_path)
    assert _beside(db) == ["dvf.duckdb", "dvf.duckdb.sorting"]
    build_dvf.tidy(db)
    assert "[dvf] sales restored from an interrupted sort" in capsys.readouterr().out
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == IN_ORDER and build_dvf.is_tidy(con)
        assert con.execute("SELECT sum(valeur_fonciere) FROM dvf").fetchone() == (8000.0,)
    assert _beside(db) == ["dvf.duckdb"]


def test_a_build_puts_them_back_before_it_ingests(monkeypatch, tmp_path):
    db = _killed_mid_sort(tmp_path)
    assert _build(monkeypatch, tmp_path, {2026: [("2026-01-05", "54395", "54395000AB0001")]}) == 0
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute("SELECT year, count(*) FROM dvf GROUP BY year ORDER BY year"
                           ).fetchall() == [(2023, 2), (2024, 4), (2025, 2), (2026, 1)]
        assert build_dvf.is_tidy(con)
    assert _beside(db) == ["dl", "dvf.duckdb"]


def test_a_leftover_next_to_a_whole_table_is_removed_not_read(tmp_path, capsys):
    # Killed before the table was emptied (or after it was filled again): the
    # leftover holds what the table holds, or less. Reading it would double the sales.
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(f"{db}.sorting")) as scratch:
        scratch.execute("CREATE TABLE dvf AS SELECT '99999' AS code_commune")
    Path(f"{db}.sorting.wal").write_bytes(b"")
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._recover(con)
        assert con.execute("SELECT count(*) FROM dvf WHERE code_commune = '99999'"
                           ).fetchone() == (0,)
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (8,)
    assert "restored" not in capsys.readouterr().out
    assert _beside(db) == ["dvf.duckdb"]


def test_an_unreadable_leftover_is_reported_and_removed(tmp_path, capsys):
    # Killed while the sorted rows were being written: nothing was emptied yet.
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._init_schema(con)
        Path(f"{db}.sorting").write_bytes(b"not a database")
        build_dvf._recover(con)
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (0,)
        # The connection is still usable: the leftover is not attached any more.
        con.execute(f"ATTACH '{db}.sorting' AS sorting")
    assert "[dvf] leftover dvf.duckdb.sorting ignored (" in capsys.readouterr().out


def test_a_leftover_without_the_sales_table_is_reported_and_removed(tmp_path, capsys):
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(f"{db}.sorting")) as scratch:
        scratch.execute("CREATE TABLE other AS SELECT 1 AS i")
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._init_schema(con)
        build_dvf._recover(con)
        build_dvf._recover(con)  # nothing left: nothing to do, nothing to say
    assert capsys.readouterr().out.count("leftover dvf.duckdb.sorting ignored") == 1
    assert _beside(db) == ["dvf.duckdb"]


def test_no_leftover_means_nothing_is_touched(tmp_path, capsys):
    db = _sales_file(tmp_path)
    with closing(duckdb.connect(str(db))) as con:
        build_dvf._recover(con)
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (8,)
    assert capsys.readouterr().out == ""


def test_a_sort_that_fails_leaves_the_table_whole_and_its_scratch_detached(tmp_path):
    db = tmp_path / "dvf.duckdb"
    with closing(duckdb.connect(str(db))) as con:
        # No `id_parcelle`: the ORDER BY fails before anything is emptied.
        con.execute("CREATE TABLE dvf (code_commune VARCHAR, date_mutation DATE)")
        con.execute("INSERT INTO dvf VALUES ('54395', '2024-01-01')")
        with pytest.raises(duckdb.Error):
            build_dvf.sort(con)
        assert con.execute("SELECT count(*) FROM dvf").fetchone() == (1,)
        assert not build_dvf.is_tidy(con)
        assert con.execute("SELECT count(*) FROM duckdb_databases() "
                           "WHERE database_name = 'sorting'").fetchone() == (0,)


def test_the_tidy_command_orders_the_file_of_dvf_db_path(tmp_path):
    import os
    import subprocess

    db = _sales_file(tmp_path)
    done = subprocess.run(
        [sys.executable, build_dvf.__file__, "--tidy"], capture_output=True, text=True,
        env={**os.environ, "DVF_DB_PATH": str(db)}, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "published years" not in done.stdout  # no listing asked, nothing downloaded
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        assert con.execute(_STORED).fetchall() == IN_ORDER and build_dvf.is_tidy(con)


# ----------------------------------------------------------------- the grid

def _grid_file(tmp_path) -> Path:
    """Sales of two towns, as `test_rebuild_regenerates_the_h3_grid` writes them."""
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
        [("2024-06-01", 2024, "Vente", 2000.0 * 60, code, town, "RUE T",
          str(i), "Appartement", 60.0, lng + i * 0.004, lat + (i % 7) * 0.003, 2000.0)
         for code, town, lng, lat in (("54395", "Nancy", 6.18, 48.69),
                                      ("33063", "Bordeaux", -0.58, 44.84))
         for i in range(40)],
    )
    con.close()
    return db


_GRID = "SELECT res, cell FROM dvf_h3 ORDER BY rowid"


def test_the_grid_order_is_the_one_the_map_was_measured_on():
    build_h3 = _load_h3_builder()
    assert build_h3.ORDER == "res, cell"
    assert build_h3.MARK == "rows ordered by res, cell"


def test_the_grid_is_stored_by_resolution_then_cell_without_an_index(tmp_path):
    require_h3()
    build_h3 = _load_h3_builder()
    db = _grid_file(tmp_path)
    assert build_h3.build(db) == 0
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        stored = con.execute(_GRID).fetchall()
        assert len(stored) > 40 and stored == sorted(stored)
        assert {res for res, _ in stored} == {5, 6, 7, 8, 9, 10}
        assert build_h3.is_tidy(con)
        # DuckDB never read `dvf_h3_res_bbox`, and it weighed as much as the table.
        assert _indexes(con) == []


def test_a_grid_built_before_the_order_is_tidied_without_reading_a_sale(tmp_path):
    require_h3()
    build_h3 = _load_h3_builder()
    db = _grid_file(tmp_path)
    assert build_h3.build(db) == 0
    with closing(duckdb.connect(str(db))) as con:
        # As the builder left it until now: in the order of the hashes of a
        # GROUP BY, with its index, and nothing saying so.
        con.execute("CREATE OR REPLACE TABLE dvf_h3 AS SELECT * FROM dvf_h3 "
                    "ORDER BY hash(cell), res DESC")
        con.execute("CREATE INDEX dvf_h3_res_bbox ON dvf_h3 (res, lat, lng)")
        con.execute("DROP TABLE dvf")
        before = con.execute("SELECT * FROM dvf_h3 ORDER BY res, cell").fetchall()
        scattered = con.execute(_GRID).fetchall()
        assert scattered != sorted(scattered) and not build_h3.is_tidy(con)
    build_h3.tidy(db)
    with closing(duckdb.connect(str(db), read_only=True)) as con:
        stored = con.execute(_GRID).fetchall()
        assert stored == sorted(stored) and build_h3.is_tidy(con)
        assert con.execute("SELECT * FROM dvf_h3 ORDER BY rowid").fetchall() == before
        assert _indexes(con) == []


def test_a_file_without_grid_is_not_tidy(tmp_path):
    build_h3 = _load_h3_builder()
    with closing(duckdb.connect(str(tmp_path / "empty.duckdb"))) as con:
        assert build_h3.is_tidy(con) is False
        con.execute("CREATE TABLE dvf_h3 (res INTEGER, cell UBIGINT)")
        assert build_h3.is_tidy(con) is False
        con.execute("CREATE TABLE dvf (i INTEGER)")
        con.execute(f"COMMENT ON TABLE dvf IS '{build_h3.MARK}'")
        assert build_h3.is_tidy(con) is False


def test_tidying_the_grid_closes_the_file_even_when_it_fails(tmp_path):
    build_h3 = _load_h3_builder()
    db = tmp_path / "nogrid.duckdb"
    duckdb.connect(str(db)).close()
    with pytest.raises(duckdb.Error):
        build_h3.tidy(db)
    duckdb.connect(str(db)).close()  # not held


def test_the_grid_command_tidies_on_request_and_builds_otherwise(tmp_path, monkeypatch):
    build_h3 = _load_h3_builder()
    asked = []
    monkeypatch.setattr(build_h3, "tidy", lambda path: asked.append(("tidy", path)))
    monkeypatch.setattr(build_h3, "build", lambda path: asked.append(("build", path)) or 7)
    db = tmp_path / "dvf.duckdb"
    db.write_bytes(b"")
    monkeypatch.setattr(sys, "argv", ["build_h3.py", str(db), "--tidy"])
    assert build_h3.main() == 0
    monkeypatch.setattr(sys, "argv", ["build_h3.py", str(db)])
    assert build_h3.main() == 7
    assert asked == [("tidy", db), ("build", db)]
    monkeypatch.setattr(sys, "argv", ["build_h3.py", str(tmp_path / "absent.duckdb"), "--tidy"])
    assert build_h3.main() == 1
    assert len(asked) == 2
