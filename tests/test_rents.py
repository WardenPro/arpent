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
    # Corsica: a letter in the code.
    "9006;2A004;Ajaccio;200066819;2A;94;13,0;10,0;16,8;commune;2100;2100;0,7",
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
    assert len(rows) == 9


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
    assert by_seg == {"apartment": 5, "apartment_12": 1, "apartment_3": 9}
    assert con.execute("SELECT DISTINCT year FROM ref_rents").fetchall() == [(2025,)]
    con.close()

    # A truncated file the next time: the previous rows of that segment stay.
    bodies["https://h/pred-app3-mef-dhup.csv"] = _cp1252(HEADER + "\n")
    assert build_rents.build(db, download=bodies.get, min_rows=1) == 1
    con = duckdb.connect(str(db))
    assert con.execute("SELECT count(*) FROM ref_rents WHERE segment = 'apartment_3'"
                       ).fetchone()[0] == 9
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


SOURCE = ("Carte des loyers (ANIL / ministère du Logement), "
          "loyers d'annonce leboncoin et SeLoger")
ALWAYS = [
    "loyer d'annonce CHARGES COMPRISES : pour rental_cashflow (loyer hors charges), "
    "passe ses charges récupérables en rent_charges_monthly, ou compte les charges "
    "de copropriété entières dans co_ownership_annual",
    "location VIDE (non meublée) : un meublé se loue plus cher, ce chiffre ne le dit pas",
    "modèle statistique sur les annonces, pas un bail signé : les loyers signés "
    "sont en général un peu plus bas",
]


# No rental in cache there: the national premium, shown beside the unfurnished rent.
NATIONAL = {"pct": 10.0, "origin": "national", "source": rents.PREMIUM_SOURCE,
            "source_url": rents.PREMIUM_URL, "n_furnished": 0, "n_unfurnished": 0,
            "note": "trop peu d'annonces comparables dans la commune (0 meublée(s), "
                    "0 non meublée(s), 10 de chaque au moins)"}


def test_a_t3_in_mulhouse_gets_its_monthly_rent_and_interval(reference):
    assert rents.reference("68224", "apartment", rooms=3, surface=69.74) == {
        "source": SOURCE, "year": 2025, "insee": "68224", "commune": "Mulhouse",
        "segment": "apartment_3", "segment_label": "appartements T3 et plus",
        "charges": "comprises", "furnished": None, "premium": NATIONAL,
        "rent_ppsqm": 10.66, "unfurnished_rent_ppsqm": 10.66, "reference_surface": 72.0,
        "interval_ppsqm": [8.18, 13.89], "scope": "commune", "n_obs_commune": 13598,
        "n_obs_maille": 13598, "r2_adj": 0.703,
        "estimate": {"surface": 69.7, "rent_monthly": 743, "low": 570, "high": 969},
        "caveats": ALWAYS,
    }


@pytest.mark.parametrize("ptype,rooms,segment,label,rent", [
    ("apartment", 1, "apartment_12", "appartements T1-T2", 13.9),
    ("apartment", 2, "apartment_12", "appartements T1-T2", 13.9),
    ("apartment", 3, "apartment_3", "appartements T3 et plus", 10.66),
    ("apartment", 0, "apartment", "appartements", 11.4),
    ("apartment", None, "apartment", "appartements", 11.4),
    (None, None, "apartment", "appartements", 11.4),
    ("house", 5, "house", "maisons", 9.1),
])
def test_the_segment_follows_the_type_and_the_rooms(reference, ptype, rooms, segment, label,
                                                    rent):
    ref = rents.reference("68224", ptype, rooms=rooms)
    assert (ref["segment"], ref["segment_label"], ref["rent_ppsqm"]) == (segment, label, rent)
    assert "estimate" not in ref


def test_a_missing_t1_t2_falls_back_to_all_flats_and_says_so(reference):
    ref = rents.reference("76575", "apartment", rooms=2, surface=31)
    assert ref["segment"] == "apartment" and ref["rent_ppsqm"] == 11.9
    assert ref["caveats"] == ALWAYS + [
        "pas d'indicateur « appartements T1-T2 » pour cette commune : "
        "chiffre de tous les appartements",
        "31 m² est bien plus petit que le logement type du modèle (~52 m²) : "
        "le loyer réel au m² est sans doute plus haut",
    ]


def test_a_maille_an_epci_a_weak_model_and_a_big_house_are_said(reference):
    garde = rents.reference("38177", "apartment", rooms=4)
    assert (garde["scope"], garde["n_obs_commune"], garde["n_obs_maille"]) == ("maille", 2, 461)
    assert garde["caveats"] == ALWAYS + [
        "trop peu d'annonces dans la commune : loyer prédit pour un groupe "
        "de communes voisines (maille)"]
    colombe = rents.reference("01338", "apartment", rooms=3)
    assert colombe["caveats"][-1] == ("modèle peu explicatif ici (R² ajusté 0.41) : "
                                      "ordre de grandeur seulement")
    epci = rents.reference("69189", "apartment", rooms=3)
    assert epci["caveats"] == ALWAYS + [
        "trop peu d'annonces dans la commune : loyer prédit pour "
        "l'intercommunalité entière (EPCI)"]
    house = rents.reference("68224", "house", surface=200)
    assert house["caveats"][-1] == (
        "200 m² est bien plus grand que le logement type du modèle (~92 m²) : "
        "le loyer réel au m² est sans doute plus bas")


def test_the_edges_of_each_warning(reference):
    thin = rents.reference("01001", "apartment")
    assert thin["caveats"] == ALWAYS + ["seulement 29 annonce(s) dans la commune"]
    enough = rents.reference("01002", "apartment")
    assert enough["caveats"] == ALWAYS + [
        "modèle peu explicatif ici (R² ajusté 0.50) : ordre de grandeur seulement"]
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


@pytest.mark.parametrize("surface,monthly", [(0, None), (-5, None), (None, None), (1, 11)])
def test_a_monthly_figure_needs_a_positive_surface(reference, surface, monthly):
    ref = rents.reference("68224", "apartment", surface=surface)
    assert ref.get("estimate", {}).get("rent_monthly") == monthly


def test_codes_are_read_trimmed_and_in_any_case(reference):
    assert rents.reference(" 68224 ", "apartment")["insee"] == "68224"
    assert rents.reference("2a004", "apartment", rooms=3)["commune"] == "Ajaccio"


def test_an_apostrophe_in_a_name_is_folded_like_a_space(reference):
    assert rents.resolve("L'Abergement-Clémenciat") == [
        {"insee": "01001", "commune": "L'Abergement-Clémenciat", "department": "01"}]


def test_paris_by_its_commune_code_is_the_mean_of_its_arrondissements(reference):
    ref = rents.reference("75056", "apartment", rooms=3, surface=72)
    assert {k: ref[k] for k in ("insee", "commune", "rent_ppsqm", "interval_ppsqm", "scope",
                                "n_obs_commune", "n_obs_maille", "r2_adj", "year")} == {
        "insee": "75056", "commune": "Paris",
        # The means of the stored figures (36,11 and 26,51; 21,99 and 20,88…),
        # halves rounded away from zero as SQL does.
        "rent_ppsqm": 31.31, "interval_ppsqm": [21.44, 46.49],
        "scope": "arrondissements", "n_obs_commune": 1046 + 2357, "n_obs_maille": None,
        "r2_adj": 0.717, "year": 2025}
    assert ref["caveats"] == ALWAYS + [
        "ville publiée par arrondissement : moyenne de 2 arrondissements, l'écart entre "
        "eux est large — passe le code de l'arrondissement"]
    assert rents.reference("75101", "apartment", rooms=3)["rent_ppsqm"] == 36.11
    assert rents.reference("69123", "apartment", rooms=3) is None   # no Lyon here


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
    assert rents.resolve("Sainte-Colombe", "69") == [
        {"insee": "69189", "commune": "Sainte-Colombe", "department": "69"}]
    assert rents.resolve("paris") == [{"insee": "75056", "commune": "Paris", "department": "75"}]
    assert rents.resolve("Marseille") == [
        {"insee": "13055", "commune": "Marseille", "department": "13"}]


def test_estimate_answers_by_name_and_refuses_what_it_cannot_say(reference):
    out = rents.estimate(city="Mulhouse", property_type="apartment", rooms=2, surface=45)
    assert out["insee"] == "68224" and out["estimate"]["rent_monthly"] == round(13.9 * 45)
    by_dep = rents.estimate(city="Sainte-Colombe", department="69", rooms=3)
    assert by_dep["insee"] == "69189"
    candidates = rents.resolve("Sainte-Colombe")
    assert rents.estimate(city="Sainte-Colombe") == {
        "error": "2 communes s'appellent Sainte-Colombe : précise insee ou department",
        "candidates": candidates}
    assert rents.estimate(city="Atlantide") == {
        "error": "commune inconnue de la carte des loyers : Atlantide",
        "hint": "passe le code INSEE (geocode le donne), ou reconstruis la référence : "
                "arpent-init --refresh"}
    assert rents.estimate(insee="12345") == {
        "error": "pas de loyer de référence pour la commune 12345",
        "hint": "la référence n'est peut-être pas encore construite dans ce "
                "fichier DVF (arpent-init --status le dit)"}
    assert rents.estimate() == {"error": "city or insee is required"}
    assert rents.estimate(insee="68224", property_type="land") == {
        "error": "property_type : apartment ou house (la carte des loyers "
                 "ne couvre que les logements)"}


def test_several_dwellings_of_one_commune_are_priced_in_one_call(reference):
    out = rents.estimate_many(
        [{"id": "a", "surface": 45, "rooms": 2},
         {"id": "b", "surface": 69.74, "rooms": 3},
         {"id": "c", "surface": 100, "property_type": "house"},
         {"surface": 20, "rooms": 1}],
        city="Mulhouse", property_type="apartment")
    # The commune and the caveats every dwelling shares, said once.
    assert {k: out[k] for k in ("source", "year", "insee", "commune", "charges", "caveats")} == {
        "source": SOURCE, "year": 2025, "insee": "68224", "commune": "Mulhouse",
        "charges": "comprises", "caveats": ALWAYS}
    a, b, c, d = out["estimates"]
    assert (a["id"], a["segment"], a["estimate"]["rent_monthly"]) == ("a", "apartment_12",
                                                                     round(13.9 * 45))
    assert b == {
        "id": "b", "segment": "apartment_3", "segment_label": "appartements T3 et plus",
        "premium": NATIONAL,
        "furnished": None, "rent_ppsqm": 10.66, "unfurnished_rent_ppsqm": 10.66,
        "reference_surface": 72.0, "interval_ppsqm": [8.18, 13.89],
        "scope": "commune", "n_obs_commune": 13598, "n_obs_maille": 13598, "r2_adj": 0.703,
        "estimate": {"surface": 69.7, "rent_monthly": 743, "low": 570, "high": 969},
        "caveats": []}
    assert (c["segment"], c["estimate"]["rent_monthly"]) == ("house", 910)
    # Its own caveat stays with the dwelling it is about; no id, none echoed.
    assert "id" not in d and d["caveats"] == [
        "20 m² est bien plus petit que le logement type du modèle (~37 m²) : "
        "le loyer réel au m² est sans doute plus haut"]
    # One dwelling at a time gives the same figures.
    single = rents.estimate(insee="68224", property_type="apartment", rooms=3, surface=69.74)
    assert {k: single[k] for k in b if k not in ("id", "caveats")} == \
        {k: v for k, v in b.items() if k not in ("id", "caveats")}


def test_the_top_level_type_and_rooms_are_the_items_defaults(reference):
    out = rents.estimate_many([{"surface": 50}, {"surface": 50, "rooms": 2}],
                              insee=" 68224 ", rooms=3)
    assert out["insee"] == "68224"
    assert [e["segment"] for e in out["estimates"]] == ["apartment_3", "apartment_12"]
    houses = rents.estimate_many([{"surface": 90}], insee="68224", property_type="house")
    assert houses["estimates"][0]["segment"] == "house"


def test_a_dwelling_the_reference_cannot_price_is_an_entry_not_a_failure(reference):
    # La Garde has no house reference, and land is no dwelling.
    out = rents.estimate_many(
        [{"id": "m", "surface": 90, "property_type": "house"},
         {"id": "t", "surface": 500, "property_type": "land"},
         {"id": "f", "surface": 70, "rooms": 4}], insee="38177")
    m, t, f = out["estimates"]
    assert m == {"id": "m", "error": "pas de loyer de référence « maisons » ici"}
    assert t == {"id": "t", "error": "property_type : apartment ou house (la carte des loyers "
                                     "ne couvre que les logements)"}
    assert f["id"] == "f" and f["estimate"]["rent_monthly"] == round(12.42 * 70)
    # The maille caveat is shared by every priced dwelling: said once, at the top.
    assert out["caveats"][-1].startswith("trop peu d'annonces") and f["caveats"] == []
    nothing = rents.estimate_many([{"id": "m", "surface": 90, "property_type": "house"}],
                                  insee="38177")
    assert nothing["error"] == "pas de loyer de référence pour la commune 38177"
    assert nothing["estimates"] == [m]


def test_a_batch_refuses_what_it_cannot_say(reference, tmp_path, monkeypatch):
    assert rents.estimate_many([], insee="68224") == {
        "error": "items est vide : un objet {surface, rooms, property_type, furnished, id} par logement"}
    assert rents.estimate_many([{"surface": 1}] * (rents.MAX_ITEMS + 1), insee="68224") == {
        "error": f"{rents.MAX_ITEMS + 1} logements : {rents.MAX_ITEMS} au plus par appel"}
    assert "estimates" in rents.estimate_many([{"surface": 1}] * rents.MAX_ITEMS, insee="68224")
    assert rents.estimate_many([{"surface": 50}], city="Sainte-Colombe")["candidates"]
    assert rents.estimate_many([{"surface": 50, "rooms": 3}], city="Sainte-Colombe",
                               department="69")["insee"] == "69189"
    # Codes read in any case: Corsica's carries a letter.
    assert rents.estimate_many([{"surface": 50, "rooms": 3}],
                               insee=" 2a004 ")["commune"] == "Ajaccio"
    assert rents.estimate_many([{"surface": 50}]) == {"error": "city or insee is required"}
    empty = tmp_path / "empty.duckdb"
    duckdb.connect(str(empty)).close()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(empty))
    assert rents.estimate_many([{"surface": 50}], insee="68224") == {
        "error": "pas de loyer de référence pour la commune 68224",
        "hint": "la référence n'est peut-être pas encore construite dans ce "
                "fichier DVF (arpent-init --status le dit)"}


def test_numbers_sent_as_text_are_read_and_anything_else_is_said(reference):
    out = rents.estimate_many(
        [{"id": "s", "surface": "45", "rooms": "2.0"}, {"id": "w", "surface": "grand"},
         {"id": "b", "surface": 45, "rooms": True}, "pas un objet"], insee="68224")
    s, w, b, junk = out["estimates"]
    assert (s["segment"], s["estimate"]["surface"]) == ("apartment_12", 45.0)
    # A surface keeps its decimals; rooms are whole.
    half = rents.estimate_many([{"surface": "45.5", "rooms": 2.9}], insee="68224")
    assert (half["estimates"][0]["estimate"]["surface"],
            half["estimates"][0]["segment"]) == (45.5, "apartment_12")
    assert w == {"id": "w", "error": "surface et rooms : des nombres"}
    assert b == {"id": "b", "error": "surface et rooms : des nombres"}
    assert junk["segment"] == "apartment" and "estimate" not in junk


async def test_the_mcp_tool_takes_several_dwellings(reference):
    from arpent import server

    out = await server.rent_estimate(city="Mulhouse", property_type="apartment", items=[
        {"id": "a", "surface": 45, "rooms": 2}, {"id": "b", "surface": 70}])
    assert [(e["id"], e["estimate"]["rent_monthly"]) for e in out["estimates"]] == [
        ("a", round(13.9 * 45)), ("b", round(11.4 * 70))]


async def test_the_mcp_tool_returns_the_estimate_or_a_hint(reference, tmp_path, monkeypatch):
    from arpent import server

    out = await server.rent_estimate(insee="68224", property_type="house", surface=100)
    assert out["estimate"]["rent_monthly"] == 910
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    missing = await server.rent_estimate(insee="68224")
    assert "RuntimeError" in missing["error"] and "arpent-init" in missing["hint"]


# --------------------------------------------------------- yield fallback

BASE_CAVEATS = [
    "loyers demandés (annonces) contre prix signés (DVF) : "
    "le rendement est un plafond, pas une promesse",
    "charges parfois comprises dans le loyer affiché, l'annonce ne le dit pas",
    "rendement BRUT : hors charges, taxe foncière, vacance et gestion",
]


@pytest.fixture(autouse=True)
def _no_listings_file(monkeypatch):
    """`_fake_market` stands for the cache: no file to look the column up in."""
    monkeypatch.setattr(yields, "furnished_sql", lambda: "NULL::INTEGER")


def _fake_market(n_rent: int, n_sales: int = 40, sale_ppsqm: float | None = 1700.0,
                 rent_type: str | None = "apartment", city: str | None = None,
                 seen: list | None = None):
    """`yields.query` answering without the listings cache or DVF sales;
    `seen` collects the parameters of the sales query."""
    unsaid = {f"{side}_{k}": 0 if k == "n" else None
              for side in ("furnished", "unfurnished") for k in ("n", "ppsqm", "rent", "type")}

    def query(sql, params=()):
        if "FROM lbc.listings" in sql:
            return [{"n_rent": n_rent, "rent_ppsqm": 12.0 if n_rent else None,
                     "rent_median": 600 if n_rent else None, "rent_surface": 50,
                     "rent_type": rent_type if n_rent else None, "city": city,
                     "insee": None, **unsaid}]
        if "FROM dvf_communes" in sql:
            return [{"code_commune": "68224", "nom_commune": "Mulhouse"}]
        assert "FROM dvf" in sql
        if seen is not None:
            seen.append(params)
        return [{"n_sales": n_sales, "sale_ppsqm": sale_ppsqm, "p25_ppsqm": 1200,
                 "p75_ppsqm": 1900, "median_surface": 60}]
    return query


def test_with_no_cached_rental_the_yield_comes_from_the_reference(reference, monkeypatch):
    seen: list = []
    monkeypatch.setattr(yields, "query", _fake_market(0, seen=seen))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["rents"]["n"] == 0
    assert y["rent_source"] == "carte des loyers"
    assert y["reference"]["segment"] == "apartment"
    assert y["gross_yield_pct"] == 8.05          # 11,4 × 12 / 1 700 = 8,047
    # Priced against flats, like the reference, not all dwellings.
    assert y["sales"]["basis"] == "Appartement"
    assert seen == [("68224", "Appartement")]
    assert y["caveats"] == BASE_CAVEATS + [
        "seulement 0 location(s) en cache : médiane non significative (minimum 3)",
        "loyer pris dans la Carte des loyers (appartements, 11.4 €/m² charges comprises, "
        "location vide) : voir `reference`"]


def test_a_house_is_priced_on_the_house_reference(reference, monkeypatch):
    seen: list = []
    monkeypatch.setattr(yields, "query", _fake_market(0, seen=seen))
    y = yields.commune_yield(insee="68224", property_type="house", with_cells=False)
    assert y["reference"]["segment"] == "house"
    assert y["gross_yield_pct"] == 6.42          # 9,1 × 12 / 1 700 = 6,424
    assert seen == [("68224", "Maison")]


def test_three_cached_rentals_keep_the_yield_on_our_own_ads(reference, monkeypatch):
    monkeypatch.setattr(yields, "query", _fake_market(3))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["rent_source"] == "annonces en cache"
    assert y["gross_yield_pct"] == 8.47          # 12 × 12 / 1 700 = 8,471
    assert y["reference"]["rent_ppsqm"] == 11.4      # still shown, for comparison
    assert y["caveats"] == BASE_CAVEATS + [
        "loyer toutes locations confondues : 0 meublée(s), 0 non meublée(s), 3 sans "
        "indication ; un meublé se loue en général plus cher"]


def test_three_rentals_of_no_known_type_are_priced_on_all_dwellings(reference, monkeypatch):
    seen: list = []
    monkeypatch.setattr(yields, "query", _fake_market(3, rent_type=None, seen=seen))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert seen == [("68224",)] and y["sales"]["basis"] == "tous logements"


@pytest.mark.parametrize("n_sales,sale_ppsqm,expected", [
    (5, 1700.0, 8.05), (4, 1700.0, None), (40, None, None)])
def test_the_yield_needs_five_sales_and_a_median(reference, monkeypatch, n_sales, sale_ppsqm,
                                                 expected):
    monkeypatch.setattr(yields, "query", _fake_market(0, n_sales=n_sales, sale_ppsqm=sale_ppsqm))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["gross_yield_pct"] == expected
    assert y["rent_source"] == ("carte des loyers" if expected else None)
    assert y["reference"] is not None


def test_a_city_name_finds_its_code_in_the_reference(reference, monkeypatch):
    seen: list = []
    monkeypatch.setattr(yields, "query", _fake_market(0, seen=seen))
    y = yields.commune_yield(city="Mulhouse", with_cells=False)
    assert y["insee"] == "68224" and y["rent_source"] == "carte des loyers"
    assert seen == [("68224", "Appartement")]


def _named(asked: list):
    """`yields.dvf_named` without a DVF file: two communes carry any name."""
    def dvf_named(name):
        asked.append(name)
        return "code_commune IN (?, ?)", ["00001", "00002"]
    return dvf_named


def test_an_ambiguous_name_resolves_to_no_code(reference, monkeypatch):
    seen: list = []
    asked: list = []
    monkeypatch.setattr(yields, "query", _fake_market(0, seen=seen))
    monkeypatch.setattr(yields, "dvf_named", _named(asked))
    y = yields.commune_yield(city="Sainte-Colombe", with_cells=False)
    assert y["insee"] is None and y["reference"] is None
    # No code: the sales are those of the communes DVF files under the name.
    assert asked == ["Sainte-Colombe"]
    assert seen == [("00001", "00002", "Appartement")]


def test_without_the_reference_the_sales_are_found_by_the_cached_city(tmp_path, monkeypatch):
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    monkeypatch.setattr(yields, "query", _fake_market(0))
    y = yields.commune_yield(insee="68224", with_cells=False)
    assert y["gross_yield_pct"] is None and y["reference"] is None
    seen: list = []
    asked: list = []
    monkeypatch.setattr(yields, "query", _fake_market(3, city="Mulhouse", seen=seen))
    monkeypatch.setattr(yields, "dvf_named", _named(asked))
    y = yields.commune_yield(city="mulhouse", with_cells=False)
    assert y["insee"] is None
    assert asked == ["Mulhouse"]                 # the town as the cached ads write it
    assert seen == [("00001", "00002", "Appartement")]
