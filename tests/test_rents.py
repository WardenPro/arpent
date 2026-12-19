"""The rents reference: « Carte des loyers » built into the DVF file, then read.

The CSV below is the real export's shape: its header, `;`, decimal comma,
Windows-1252, and real rows of the T3+ file (Mulhouse, Saint-Étienne, Paris,
La Garde predicted on a « maille »). Nothing reaches the network: `download`
is replaced, and the reference is built into a temporary DuckDB file.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import duckdb
import pytest

from arpent import opendata, rents, yields

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_rents = _load("build_rents")

HEADER = ("id_zone;INSEE_C;LIBGEO;EPCI;DEP;REG;loypredm2;lwr.IPm2;upr.IPm2;TYPPRED;"
          "nbobs_com;nbobs_mail;R2_adj")

APP3 = "\r\n".join([
    HEADER,
    "2094;68224;Mulhouse;200066009;68;44;10,6606628397485;8,18363057162397;"
    "13,8874465542059;commune;13598;13598;0,703400016686569",
    "1525;42218;Saint-Étienne;244200770;42;84;9,05869347094799;6,73227909067562;"
    "12,1890263750727;commune;25927;25955;0,596427020628834",
    "1042;38177;La Garde;243800745;38;84;12,4185898778482;9,68846566278645;"
    "15,9180390292925;maille;2;461;0,717423874946852",
    "2061;75101;Paris 1er Arrondissement;200054781;75;11;36,1090263681564;"
    "21,9852596232995;59,3061809410889;commune;1046;1046;0,817332559681851",
    "1133;75120;Paris 20e Arrondissement;200054781;75;11;26,5133278425993;"
    "20,884184334497;33,6597562073798;commune;2357;2799;0,717496808146647",
    # Two communes of the same name: the name alone is ambiguous.
    "9001;01338;Sainte-Colombe;200071751;01;84;9,1;7,0;11,9;maille;0;210;0,41",
    "9002;69189;Sainte-Colombe;200077162;69;84;11,2;8,6;14,4;epci;3;0;0,62",
    # Leading zero lost, as some exports do.
    "9003;1053;Bourg-en-Bresse;200071751;1;84;10,2;7,9;13,1;commune;1800;1800;0,66",
    # A decimal comma misread upstream: 1 052 €/m² is no rent, dropped.
    "9004;99999;Nulle-Part;0;99;0;1052;1;2;commune;1;1;0,5",
    # No prediction at all: dropped.
    "9005;99998;Sans-Loyer;0;99;0;NA;NA;NA;commune;0;0;NA",
]) + "\r\n"

APP = "\r\n".join([
    HEADER,
    "2094;68224;Mulhouse;200066009;68;44;11,4;8,7;14,9;commune;30000;30000;0,7",
    "1525;42218;Saint-Étienne;244200770;42;84;9,8;7,3;13,2;commune;52000;52000;0,62",
    # In the all-flats file only: a T1-T2 / T3+ asked here falls back to it.
    "7001;76575;Saint-Étienne-du-Rouvray;200023414;76;28;11,9;9,1;15,5;commune;"
    "1200;1200;0,66",
    # The edges of the warnings: 29 and 30 ads, R² 0,5 exactly, no interval.
    "7002;01001;L'Abergement-Clémenciat;1;01;84;8,0;6,0;10,0;commune;29;400;0,5",
    "7003;01002;L'Abergement-de-Varey;1;01;84;8,0;;;commune;30;400;0,499",
])

HOUSE = "\n".join([
    HEADER,
    "2094;68224;Mulhouse;200066009;68;44;9,1;6,9;12,0;commune;900;900;0,58",
])

APP12 = "\n".join([HEADER, "2094;68224;Mulhouse;200066009;68;44;13,9;10,6;18,2;commune;"
                           "9000;9000;0,71"])


def _cp1252(text: str) -> bytes:
    return text.encode("cp1252")


@pytest.fixture
def reference(tmp_path, monkeypatch):
    """A DVF file holding only the rents reference, built from the four files."""
    files = {}
    for seg, text in (("apartment", APP), ("apartment_12", APP12), ("apartment_3", APP3),
                      ("house", HOUSE)):
        path = tmp_path / f"{seg}.csv"
        path.write_bytes(_cp1252(text))
        files[seg] = path
    db = tmp_path / "dvf.duckdb"
    assert build_rents.build(db, files=files, year=2025, min_rows=1) == 0
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    return db


# ------------------------------------------------------------------ builder


def test_the_real_export_is_read_in_windows_1252_with_decimal_commas():
    rows = {r[0]: r for r in build_rents.parse(_cp1252(APP3), "apartment_3", 2025)}
    code, name, dep, seg, rent, low, high, scope, n_com, n_mail, r2, year = rows["42218"]
    assert name == "Saint-Étienne" and dep == "42" and seg == "apartment_3"
    assert (rent, low, high) == (9.06, 6.73, 12.19)
    assert (scope, n_com, n_mail, r2, year) == ("commune", 25927, 25955, 0.596, 2025)
    assert rows["38177"][7] == "maille"
    assert rows["69189"][7] == "epci"


def test_a_lost_leading_zero_comes_back_and_the_garbage_rows_are_dropped():
    rows = {r[0] for r in build_rents.parse(_cp1252(APP3), "apartment_3", None)}
    assert "01053" in rows
    assert not {"99999", "99998"} & rows
    assert len(rows) == 8


def test_utf8_with_a_byte_order_mark_and_commas_are_read_too():
    # A comma-separated export cannot also use decimal commas: points.
    text = "\n".join([HEADER.replace(";", ","),
                      "1,68224,Mulhouse,1,68,44,11.4,8.7,14.9,commune,30000,30000,0.7"])
    rows = build_rents.parse(("\ufeff" + text).encode("utf-8"), "apartment", 2025)
    assert rows[0][0] == "68224" and rows[0][4] == 11.4


@pytest.mark.parametrize("name,segment", [
    ("https://static.data.gouv.fr/resources/x/20251211-145010/pred-app-mef-dhup.csv",
     "apartment"),
    ("https://static.data.gouv.fr/resources/x/20251211-144934/pred-app12-mef-dhup.csv",
     "apartment_12"),
    ("https://static.data.gouv.fr/resources/x/20251211-144951/pred-app3-mef-dhup.csv",
     "apartment_3"),
    ("https://static.data.gouv.fr/resources/x/20251211-145039/pred-mai-mef-dhup.csv",
     "house"),
    ("Indicateurs de loyers des appartements T1-T2", "apartment_12"),
    ("notice-methodologique.pdf", None),
])
def test_each_file_is_told_apart_by_its_name(name, segment):
    assert build_rents.segment_of(name) == segment


def test_the_newest_edition_is_chosen_and_its_csv_files_mapped():
    listing = {"data": [
        {"title": "Carte des loyers : indicateurs de loyers d'annonce par commune en 2023",
         "resources": []},
        {"title": "Carte des loyers - Indicateurs de loyers d'annonce par commune en 2025",
         "slug": "carte-des-loyers-indicateurs-de-loyers-dannonce-par-commune-en-2025",
         "resources": [
             {"url": "https://h/pred-app-mef-dhup.csv", "format": "csv"},
             {"url": "https://h/pred-app12-mef-dhup.csv", "format": "csv"},
             {"url": "https://h/pred-app3-mef-dhup.csv", "format": "csv"},
             {"url": "https://h/pred-mai-mef-dhup.csv", "format": "csv"},
             {"url": "https://h/notice.pdf", "format": "pdf"},
         ]},
        {"title": "Carte des loyers en 2026", "archived": "2026-01-01", "resources": []},
        {"title": "Loyers des HLM en 2027", "resources": []},
    ]}
    ds = build_rents.latest_dataset(listing)
    assert build_rents.dataset_year(ds) == 2025
    assert build_rents.resources(ds) == {
        "apartment": "https://h/pred-app-mef-dhup.csv",
        "apartment_12": "https://h/pred-app12-mef-dhup.csv",
        "apartment_3": "https://h/pred-app3-mef-dhup.csv",
        "house": "https://h/pred-mai-mef-dhup.csv",
    }


def test_build_downloads_the_edition_and_a_short_file_keeps_the_old_rows(tmp_path):
    import json

    bodies = {
        build_rents.SEARCH_URL: json.dumps({"data": [{
            "title": "Carte des loyers : loyers d'annonce par commune en 2025",
            "resources": [{"url": f"https://h/pred-{s}-mef-dhup.csv", "format": "csv"}
                          for s in ("app", "app12", "app3", "mai")]}]}).encode(),
        "https://h/pred-app-mef-dhup.csv": _cp1252(APP),
        "https://h/pred-app12-mef-dhup.csv": _cp1252(APP12),
        "https://h/pred-app3-mef-dhup.csv": _cp1252(APP3),
        "https://h/pred-mai-mef-dhup.csv": None,          # download failed
    }
    db = tmp_path / "dvf.duckdb"
    assert build_rents.build(db, download=bodies.get, min_rows=1) == 1
    con = duckdb.connect(str(db))
    by_seg = dict(con.execute(
        "SELECT segment, count(*) FROM ref_rents GROUP BY segment").fetchall())
    assert by_seg == {"apartment": 5, "apartment_12": 1, "apartment_3": 8}
    assert con.execute("SELECT DISTINCT year FROM ref_rents").fetchall() == [(2025,)]
    con.close()

    # A truncated file the next time: the previous rows of that segment stay.
    bodies["https://h/pred-app3-mef-dhup.csv"] = _cp1252(HEADER + "\n")
    assert build_rents.build(db, download=bodies.get, min_rows=1) == 1
    con = duckdb.connect(str(db))
    assert con.execute("SELECT count(*) FROM ref_rents WHERE segment = 'apartment_3'"
                       ).fetchone()[0] == 8
    con.close()


def test_no_dataset_found_writes_nothing(tmp_path):
    db = tmp_path / "dvf.duckdb"
    assert build_rents.build(db, download=lambda url: None) == 1
    assert not db.exists()


def test_the_real_threshold_refuses_a_file_of_a_few_communes(tmp_path):
    con = duckdb.connect(str(tmp_path / "x.duckdb"))
    rows = build_rents.parse(_cp1252(APP3), "apartment_3", 2025)
    assert build_rents.write_segment(con, "apartment_3", rows, "u", 2025) == 0
    con.close()


# ------------------------------------------------------------------ reading


def test_a_t3_in_mulhouse_gets_its_monthly_rent_and_interval(reference):
    ref = rents.reference("68224", "apartment", rooms=3, surface=70)
    assert ref["segment"] == "apartment_3" and ref["segment_label"] == "appartements T3 et plus"
    assert ref["rent_ppsqm"] == 10.66 and ref["interval_ppsqm"] == [8.18, 13.89]
    assert ref["estimate"] == {"surface": 70.0, "rent_monthly": 746, "low": 573, "high": 972}
    assert ref["charges"] == "comprises" and ref["year"] == 2025
    assert ref["reference_surface"] == 72.0
    text = " ".join(ref["caveats"])
    assert "CHARGES COMPRISES" in text and "non meublée" in text
    assert "maille" not in text and "plus petit" not in text


@pytest.mark.parametrize("ptype,rooms,segment,rent", [
    ("apartment", 1, "apartment_12", 13.9),
    ("apartment", 2, "apartment_12", 13.9),
    ("apartment", 3, "apartment_3", 10.66),
    ("apartment", None, "apartment", 11.4),
    (None, None, "apartment", 11.4),
    ("house", 5, "house", 9.1),
])
def test_the_segment_follows_the_type_and_the_rooms(reference, ptype, rooms, segment, rent):
    ref = rents.reference("68224", ptype, rooms=rooms)
    assert (ref["segment"], ref["rent_ppsqm"]) == (segment, rent)
    assert "estimate" not in ref


def test_a_missing_t1_t2_falls_back_to_all_flats_and_says_so(reference):
    ref = rents.reference("76575", "apartment", rooms=2, surface=31)
    assert ref["segment"] == "apartment" and ref["rent_ppsqm"] == 11.9
    assert any("T1-T2" in c and "tous les appartements" in c for c in ref["caveats"])
    # 31 m² against a 52 m² flat of reference: the €/m² is likely higher.
    assert any("plus petit" in c for c in ref["caveats"])


def test_a_maille_a_weak_model_and_a_big_house_are_flagged(reference):
    garde = rents.reference("38177", "apartment", rooms=4)
    assert garde["scope"] == "maille"
    assert any("maille" in c for c in garde["caveats"])
    colombe = rents.reference("01338", "apartment", rooms=3)
    assert any("R² ajusté 0.41" in c for c in colombe["caveats"])
    epci = rents.reference("69189", "apartment", rooms=3)
    assert any("EPCI" in c for c in epci["caveats"])
    house = rents.reference("68224", "house", surface=200)
    assert any("plus grand" in c and "92" in c for c in house["caveats"])


def test_the_edges_of_each_warning(reference):
    thin = rents.reference("01001", "apartment")
    assert any("seulement 29 annonce(s)" in c for c in thin["caveats"])
    assert not any("R²" in c for c in thin["caveats"])        # 0,5 is not weak
    enough = rents.reference("01002", "apartment")
    assert not any("annonce(s) dans la commune" in c for c in enough["caveats"])
    assert any("R² ajusté 0.50" in c for c in enough["caveats"])   # 0,499 is
    assert enough["interval_ppsqm"] is None
    assert rents.reference("01002", "apartment", surface=50)["estimate"] == {
        "surface": 50.0, "rent_monthly": 400, "low": None, "high": None}


@pytest.mark.parametrize("surface,small,big", [
    (31.1, True, False), (31.2, False, False),     # 52 × 0,6 = 31,2
    (83.2, False, False), (83.3, False, True),     # 52 × 1,6 = 83,2
])
def test_the_surface_warning_starts_at_six_tenths_and_sixteen_tenths(
        reference, surface, small, big):
    caveats = rents.reference("68224", "apartment", surface=surface)["caveats"]
    assert any("plus petit" in c for c in caveats) is small
    assert any("plus grand" in c for c in caveats) is big


@pytest.mark.parametrize("surface", [0, -5, None])
def test_no_surface_no_monthly_figure(reference, surface):
    assert "estimate" not in rents.reference("68224", "apartment", surface=surface)


def test_rooms_zero_is_unknown_and_codes_are_read_in_any_case(reference):
    assert rents.segment_for("apartment", 0) == "apartment"
    assert rents.reference(" 68224 ", "apartment")["insee"] == "68224"


def test_an_apostrophe_in_a_name_is_folded_like_a_space(reference):
    assert rents.resolve("l abergement clemenciat")[0]["insee"] == "01001"


def test_paris_by_its_commune_code_is_the_mean_of_its_arrondissements(reference):
    ref = rents.reference("75056", "apartment", rooms=3, surface=72)
    assert ref["commune"] == "Paris"
    assert ref["rent_ppsqm"] == round((36.1090263681564 + 26.5133278425993) / 2, 2)
    assert ref["scope"] == "moyenne de 2 arrondissements"
    assert any("arrondissement" in c for c in ref["caveats"])
    assert rents.reference("75101", "apartment", rooms=3)["rent_ppsqm"] == 36.11


def test_an_unknown_commune_or_an_unbuilt_reference_is_none(reference, tmp_path, monkeypatch):
    assert rents.reference("12345", "apartment") is None
    empty = tmp_path / "empty.duckdb"
    duckdb.connect(str(empty)).close()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(empty))
    assert rents.reference("68224", "apartment") is None
    assert rents.resolve("Mulhouse") == []


def test_a_name_is_resolved_accents_and_hyphens_aside(reference):
    assert rents.resolve("saint etienne") == [
        {"insee": "42218", "commune": "Saint-Étienne", "department": "42"}]
    assert len(rents.resolve("Sainte-Colombe")) == 2
    assert rents.resolve("Sainte-Colombe", "69")[0]["insee"] == "69189"
    assert rents.resolve("paris")[0]["insee"] == "75056"


def test_estimate_answers_by_name_and_refuses_what_it_cannot_say(reference):
    out = rents.estimate(city="Saint-Étienne", property_type="apartment", rooms=2,
                         surface=45)
    assert out["insee"] == "42218" and out["estimate"]["rent_monthly"] == round(9.8 * 45)
    ambiguous = rents.estimate(city="Sainte-Colombe")
    assert "2 communes" in ambiguous["error"] and len(ambiguous["candidates"]) == 2
    assert "commune inconnue" in rents.estimate(city="Atlantide")["error"]
    assert "pas de loyer" in rents.estimate(insee="12345")["error"]
    assert "required" in rents.estimate()["error"]
    assert "logements" in rents.estimate(insee="68224", property_type="land")["error"]


async def test_the_mcp_tool_returns_the_estimate_or_a_hint(reference, tmp_path, monkeypatch):
    from arpent import server

    out = await server.rent_estimate(insee="68224", property_type="house", surface=100)
    assert out["estimate"]["rent_monthly"] == 910
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    missing = await server.rent_estimate(insee="68224")
    assert "RuntimeError" in missing["error"] and "build_rents" in missing["hint"]


# --------------------------------------------------------- yield fallback


def _fake_market(n_rent: int, n_sales: int = 40, sale_ppsqm: float = 1500.0):
    """`yields.query` answering without the listings cache or DVF sales."""
    def query(sql, params=()):
        if "FROM lbc.listings" in sql:
            return [{"n_rent": n_rent, "rent_ppsqm": 12.0 if n_rent else None,
                     "rent_median": 600 if n_rent else None, "rent_surface": 50,
                     "rent_type": "apartment" if n_rent else None, "city": None,
                     "insee": None}]
        if "AS name FROM dvf" in sql:
            return [{"name": "Mulhouse"}]
        assert "FROM dvf" in sql
        return [{"n_sales": n_sales, "sale_ppsqm": sale_ppsqm, "p25_ppsqm": 1200,
                 "p75_ppsqm": 1900, "median_surface": 60}]
    return query


def test_with_no_cached_rental_the_yield_comes_from_the_reference(reference, monkeypatch):
    monkeypatch.setattr(yields, "query", _fake_market(0))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["rents"]["n"] == 0
    assert y["rent_source"] == "carte des loyers"
    assert y["reference"]["segment"] == "apartment"
    assert y["gross_yield_pct"] == round(11.4 * 12 * 100 / 1500, 2)
    # Priced against flats, like the reference, not all dwellings.
    assert y["sales"]["basis"] == "Appartement"
    assert any("Carte des loyers 2025" in c for c in y["caveats"])


def test_enough_cached_rentals_keep_the_yield_on_our_own_ads(reference, monkeypatch):
    monkeypatch.setattr(yields, "query", _fake_market(6))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["rent_source"] == "annonces en cache"
    assert y["gross_yield_pct"] == round(12.0 * 12 * 100 / 1500, 2)
    assert y["reference"]["rent_ppsqm"] == 11.4      # still shown, for comparison


def test_too_few_sales_yield_nothing_even_with_a_reference(reference, monkeypatch):
    monkeypatch.setattr(yields, "query", _fake_market(0, n_sales=2))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["gross_yield_pct"] is None and y["rent_source"] is None
    assert y["reference"] is not None


def test_a_city_name_finds_its_code_in_the_reference(reference, monkeypatch):
    monkeypatch.setattr(yields, "query", _fake_market(0))
    y = yields.commune_yield(city="Mulhouse", with_cells=False)
    assert y["insee"] == "68224" and y["rent_source"] == "carte des loyers"


def test_without_the_reference_the_yield_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(yields, "query", _fake_market(0))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["gross_yield_pct"] is None and y["reference"] is None
    y = yields.commune_yield(city="Mulhouse", with_cells=False)
    assert y["insee"] is None
