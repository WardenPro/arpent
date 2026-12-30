"""The taxe foncière per commune: the REI built into the DVF file, then read.

The CSV below has the real REI's shape — `;`, Latin-1, a point as decimal
mark, CRLF, coded column names among others the parser must skip — and real
2025 rows: Mulhouse, Paris, Algolsheim (no TEOM), Altenach (its second homes
masked by statistical secrecy), Champagnac (vacant homes taxed on the EPCI's
vote), Les Abymes (an overseas code of three + two characters). Nothing
reaches the network: `download` is replaced, the reference is built into a
temporary DuckDB file.
"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
import zipfile
from pathlib import Path

import duckdb
import pytest

from arpent import opendata, property_tax
from arpent.tools import borrowing
from arpent.tools.cashflow import Rental, Tax, rental_cashflow

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "docker" / "dvf" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build = _load("build_property_tax")

HEADER = ("DEP;DIR;COM;REC;LIBCOM;Q02;SIREPCI;Q03;B11;E11;E12;E12VOTE;E13;E14;E22;E32;E52;"
          "E52A;E52gGEMAPI;E52TASA;F21;F22;F71;H11THS;H11LV;H14;J13;K43;K93;H31LV;K103")


def _row(dep, com, name, epci, e11, e12, e14, e22, e32, e52, e52a, gemapi, tasa, f22, f71,
         ths, lv, j13, k93, h31lv, k103):
    return ";".join(str(v) for v in (
        dep, "0", com, "R", name, "000000", "200066009", epci, "999", e11, e12, e12, "0",
        e14, e22, e32, e52, e52a, gemapi, tasa, "0", f22, f71, ths, lv, "0", j13, j13, k93,
        h31lv, k103))


ROWS = [
    _row("68", "224", "MULHOUSE", "CA Mulhouse Alsace Agglomération", "132396550",
         "43.01000", "30772", "0.00000", "3.58000", "0.21200", "0.00000", "0.11400",
         "0.00000", "12.14000", "3", "3599718", "5592941", "2182", "2191", "", "0"),
    _row("68", "001", "ALGOLSHEIM", "CC Alsace Rhin Brisach", "1715818", "24.00000", "421",
         "0.00000", "0.65700", "0.21200", "0.00000", "0.04700", "0.00000", "0.00000", "0",
         "60909", "57537", "19", "15", "0", "0"),
    # Second homes masked (statistical secrecy): the department stands in.
    _row("68", "002", "ALTENACH", "CC Sud Alsace Largue", "355193", "21.60000", "159",
         "0.00000", "7.54000", "0.21200", "0.00000", "0.30200", "0.00000", "0.00000", "0",
         "", "", "18", "", "0", "0"),
    _row("75", "056", "VILLE DE PARIS", "Métropole du Grand Paris", "8980537164", "20.50000",
         "1028222", "0.00000", "0.00000", "0.22100", "0.15600", "0.14300", "0.18900",
         "6.21000", "1", "789170445", "0", "163111", "0", "0", "0"),
    # Vacant homes taxed on the intercommunality's vote.
    _row("15", "037", "CHAMPAGNAC", "CC Sumène - Artense", "910896", "45.91000", "592",
         "0.00000", "6.10000", "0.20700", "0.00000", "0.33800", "0.00000", "11.50000", "3",
         "246381", "0", "195", "0", "62859", "53"),
    _row("971", "01", "LES ABYMES", "CA CAP Excellence", "69462650", "53.06000", "17655",
         "0.00000", "0.50000", "0.11400", "0.80900", "0.37700", "0.00000", "17.56000", "3",
         "4788459", "", "1798", "", "", ""),
    # Two communes of one name.
    _row("17", "319", "SAINTE COLOMBE", "CC", "1", "20.00000", "1", "0", "0", "0", "0", "0",
         "0", "0", "0", "100000", "", "40", "", "", ""),
    _row("69", "189", "SAINTE-COLOMBE", "CC", "1", "21.00000", "1", "0", "0", "0", "0", "0",
         "0", "0", "0", "100000", "", "40", "", "", ""),
    # A mean VLC of 50 € a dwelling is a misread column: dropped, not believed.
    _row("01", "053", "BOURG EN BRESSE", "CA", "1", "39.07000", "1", "0", "0", "0", "0", "0",
         "0", "9.95000", "3", "1000", "", "20", "", "", ""),
    # No rate: not a commune of the file.
    _row("99", "999", "NULLE PART", "", "", "", "", "", "", "", "", "", "", "", "", "", "",
         "", "", "", ""),
    # A code of four characters (Saint-Barthélemy's oddity): skipped.
    _row("977", "1", "SAINT BARTHELEMY", "", "1", "10.00000", "1", "0", "0", "0", "0", "0",
         "0", "0", "0", "", "", "", "", "", ""),
]

CSV = ("\r\n".join([HEADER, *ROWS]) + "\r\n").encode("latin-1")


def _zip(csv: bytes = CSV) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Notice_explicative_REI_2025.pdf", b"%PDF")
        z.writestr("REI_2025.csv", csv)
    return buf.getvalue()


def _sales(db: Path) -> None:
    """DVF sales: 30 flats in Mulhouse (median 60 m²), Paris by arrondissement,
    houses elsewhere in the Haut-Rhin, and rows the median must not see."""
    con = duckdb.connect(str(db))
    con.execute("""CREATE TABLE dvf AS
        SELECT '68224' AS code_commune, '68' AS code_departement,
               'Appartement' AS type_local, (45 + i)::DOUBLE AS surface_reelle_bati
        FROM range(31) t(i)
        UNION ALL SELECT '68224', '68', 'Local industriel. commercial ou assimilé', 900
        UNION ALL SELECT '68224', '68', 'Appartement', 2
        UNION ALL SELECT '68001', '68', 'Maison', 120 FROM range(10)
        UNION ALL SELECT '75111', '75', 'Appartement', 40 FROM range(20)
        UNION ALL SELECT '75120', '75', 'Appartement', 50 FROM range(20)""")
    con.close()


@pytest.fixture
def reference(tmp_path, monkeypatch):
    db = tmp_path / "dvf.duckdb"
    _sales(db)
    rei = tmp_path / "REI_2025.zip"
    rei.write_bytes(_zip())
    assert build.build(db, file=rei, min_rows=1) == 0
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    return db


def _table(db: Path, sql: str, *params):
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(sql, list(params)).fetchall()
    finally:
        con.close()


# ------------------------------------------------------------------ build

def test_the_zip_is_read_and_every_commune_kept(reference):
    rows = _table(reference, "SELECT code_commune, commune, departement, year "
                             "FROM ref_property_tax ORDER BY code_commune")
    assert [r[0] for r in rows] == ["01053", "15037", "17319", "68001", "68002", "68224",
                                    "69189", "75056", "97101"]
    assert ("97101", "LES ABYMES", "971", 2025) in rows
    meta = _table(reference, "SELECT url, year, rows FROM ref_property_tax_meta")
    assert meta == [(str(reference.parent / "REI_2025.zip"), 2025, 9)]


def test_a_row_holds_the_rates_and_the_dwellings(reference):
    (row,) = _table(reference, "SELECT * FROM ref_property_tax WHERE code_commune = '68224'")
    assert row == ("68224", "MULHOUSE", "68", "CA Mulhouse Alsace Agglomération", 2025,
                   43.01, 0.0, 3.58, 0.212, 0.0, 0.114, 0.0, 12.14, "3",
                   3599718.0, 2182, 5592941.0, 2191, 132396550.0, 30772, 60.0, 31)


def test_masked_absent_and_epci_voted_cells(reference):
    rows = {r[0]: r[1:] for r in _table(
        reference, "SELECT code_commune, rate_teom, teom_levier, vlc_second_homes, "
                   "n_second_homes, vlc_vacant, n_vacant FROM ref_property_tax")}
    # No TEOM levied: no TEOM rate, whatever the cell says.
    assert rows["68001"] == (0.0, "0", 60909.0, 19, 57537.0, 15)
    # Masked base: no second homes, even with a count.
    assert rows["68002"][2:] == (None, None, None, None)
    # Vacant homes on the EPCI's vote.
    assert rows["15037"][4:] == (62859.0, 53)
    # 1 000 € over 20 dwellings is no VLC.
    assert rows["01053"][2:4] == (None, None)


def test_paris_gets_the_surfaces_of_its_arrondissements(reference):
    rows = dict(_table(reference, "SELECT code_commune, surface_median FROM ref_property_tax "
                                  "WHERE surface_median IS NOT NULL"))
    assert rows == {"68224": 60.0, "68001": 120.0, "75056": 45.0}


def test_the_department_sums_its_communes(reference):
    rows = {r[0]: r[1:] for r in _table(reference, "SELECT * FROM ref_property_tax_dept")}
    total = 3599718 + 5592941 + 60909 + 57537
    assert rows["68"][0] == pytest.approx(total / (4373 + 34))
    # 31 flats of 45 to 75 m² and 10 houses of 120 m²: the 21st of 41 is 65 m².
    assert rows["68"][1:] == (4407, 65.0, 41, 2025)
    assert rows["75"][1:] == (163111, 45.0, 40, 2025)
    assert rows["01"][:2] == (None, 0)


def test_a_bare_csv_reads_too(tmp_path):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    csv = tmp_path / "rei.csv"
    csv.write_bytes(CSV)
    assert build.build(db, file=csv, year=2024, min_rows=1) == 0
    assert _table(db, "SELECT DISTINCT year FROM ref_property_tax") == [(2024,)]
    # No sales in the file: no surfaces, and no failure.
    assert _table(db, "SELECT count(surface_median) FROM ref_property_tax") == [(0,)]


def test_too_few_rows_keep_the_previous_reference(reference, capsys):
    before = _table(reference, "SELECT count(*) FROM ref_property_tax")
    short = tmp = reference.parent / "short.zip"
    tmp.write_bytes(_zip(("\r\n".join([HEADER, ROWS[0]])).encode("latin-1")))
    assert build.build(reference, file=short, min_rows=2) == 1
    assert _table(reference, "SELECT count(*) FROM ref_property_tax") == before
    assert "1 usable row(s)" in capsys.readouterr().out


@pytest.mark.parametrize("body", [b"PK\x03\x04 broken", b"DEP;COM;LIBCOM\r\n68;224;X\r\n"])
def test_an_unreadable_file_keeps_the_previous_reference(reference, body, capsys):
    bad = reference.parent / "bad_2025.zip"
    bad.write_bytes(body)
    assert build.build(reference, file=bad, min_rows=1) == 1
    assert _table(reference, "SELECT count(*) FROM ref_property_tax") == [(9,)]
    assert "unreadable" in capsys.readouterr().out


def test_a_zip_without_csv_is_unreadable(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("notice.pdf", b"%PDF")
    with pytest.raises(ValueError, match="aucun CSV"):
        build.parse(buf.getvalue(), 2025)


ATTACHMENTS = {"attachments": [
    {"href": "h", "metas": {"title": "REI-2024-fichier-notice-trace.zip", "url": "u2024"}},
    {"href": "h", "metas": {"title": "REI-2025-fichier-notice-trace.zip", "url": "u2025"}},
    {"href": "h", "metas": {"title": "notice explicative", "url": "doc"}},
    {"href": "h", "metas": {"title": "REI-2009-fichier-trace.zip"}},
    "garbage",
]}


def test_the_newest_rei_is_found_and_downloaded(tmp_path):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    asked = []

    def download(url):
        asked.append(url)
        return json.dumps(ATTACHMENTS).encode() if url == build.ATTACHMENTS else _zip()

    assert build.build(db, download=download, min_rows=1) == 0
    assert asked == [build.ATTACHMENTS, "u2025"]
    assert _table(db, "SELECT url, year FROM ref_property_tax_meta") == [("u2025", 2025)]


@pytest.mark.parametrize("listing", [None, b"not json", b'{"attachments": []}'])
def test_no_rei_listed_keeps_the_previous_reference(tmp_path, listing, capsys):
    db = tmp_path / "dvf.duckdb"
    assert build.build(db, download=lambda url: listing, min_rows=1) == 1
    assert "no REI file found" in capsys.readouterr().out
    assert not db.exists()


def test_a_pinned_url_skips_the_listing(monkeypatch):
    monkeypatch.setattr(build, "PINNED", "https://example.org/rei_2023_fichier.zip")
    assert build.find_source(lambda url: pytest.fail("listed")) == (
        2023, "https://example.org/rei_2023_fichier.zip")
    monkeypatch.setattr(build, "PINNED", "https://example.org/rei.zip")
    assert build.find_source(lambda url: None) == (None, "https://example.org/rei.zip")


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_retries_a_server_error_then_gives_up_on_a_client_one(capsys):
    answers = [urllib.error.HTTPError("u", 503, "busy", {}, None), _Response(b"ok")]

    def opener(req, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    url = "https://example.org/rei.zip"
    assert build.fetch(url, pause_s=0, opener=opener) == b"ok"

    def failing(error):
        def opener(req, timeout):
            raise error
        return opener

    gone = urllib.error.HTTPError(url, 404, "gone", {}, None)
    assert build.fetch(url, pause_s=0, opener=failing(gone)) is None
    assert build.fetch(url, retries=2, pause_s=0, opener=failing(OSError("no route"))) is None
    out = capsys.readouterr().out
    assert "HTTP 503 (try 1/4)" in out and "HTTP 404" in out and "OSError: no route (try 2/2)" in out


def test_main_needs_the_dvf_file(tmp_path, capsys):
    assert build.main([str(tmp_path / "none.duckdb")]) == 1
    assert "run build_dvf.py first" in capsys.readouterr().err


# ------------------------------------------------------------------- read

MULHOUSE_FB = 43.01 * 1.03 + 3.58 * 1.03 + 0.114 * 1.03 + 0.212 * 1.09
MULHOUSE_VLC = (3599718 + 5592941) / (2182 + 2191)


def test_a_building_in_mulhouse_is_worked_out_from_its_commune(reference):
    out = property_tax.estimate(insee="68224", surface=180, units=3)
    base = MULHOUSE_VLC / 2 / 60 * 180
    assert out["commune"] == "Mulhouse" and out["year"] == 2025
    assert out["basis"] == {"vlc_per_dwelling": 2102, "dwellings_sampled": 4373,
                            "vlc_scope": "commune", "surface_reference": 60.0,
                            "surface_scope": "commune",
                            "base_ppsqm": round(MULHOUSE_VLC / 2 / 60, 2)}
    rates = out["rates_pct"]
    assert rates["property_tax"] == 46.916 and rates["teom"] == 12.14
    assert rates["property_tax_with_fees"] == round(MULHOUSE_FB, 3)
    assert rates["teom_with_fees"] == round(12.14 * 1.08, 3)
    est = out["estimate"]
    tax, teom = base * rates["property_tax_with_fees"] / 100, base * 12.14 * 1.08 / 100
    assert est["base"] == round(base)
    assert est["property_tax"] == round(tax) and est["teom"] == round(teom)
    assert est["total"] == round(tax + teom)
    assert (est["low"], est["high"]) == (round((tax + teom) * 0.65), round((tax + teom) * 1.35))
    assert (est["property_tax_low"], est["property_tax_high"]) == (round(tax * 0.65),
                                                                   round(tax * 1.35))
    assert est["total_per_unit"] == round((tax + teom) / 3) and est["spread_pct"] == 35
    eur = property_tax._eur
    assert out["summary"] == (
        f"Taxe foncière estimée {eur(est['total'])} par an, dont TEOM {eur(est['teom'])}, "
        f"fourchette {eur(est['low'])} – {eur(est['high'])} : taux Mulhouse 2025 (46,92 % de "
        "foncier bâti + 12,14 % de TEOM) appliqués à la valeur locative moyenne d'un "
        "logement de la commune.")
    assert eur(1938) == "1\u202f938 €"
    assert out["caveats"][0].startswith("ESTIMATION : la valeur locative cadastrale")
    assert any("récupère sur le locataire" in c for c in out["caveats"])


def test_without_a_surface_the_commune_mean_dwelling_is_taken(reference):
    one = property_tax.estimate(insee="68224")["estimate"]
    three = property_tax.estimate(insee="68224", units=3)["estimate"]
    assert one["base"] == round(MULHOUSE_VLC / 2) and one["surface"] is None
    assert three["base"] == round(MULHOUSE_VLC / 2 * 3) and "total_per_unit" not in one
    out = property_tax.estimate(insee="68224")
    assert out["basis"]["surface_scope"] == "non utilisée" and out["estimate"]["spread_pct"] == 35


def test_a_commune_without_dwellings_of_its_own_borrows_its_department(reference):
    out = property_tax.estimate(insee="68002", surface=100)
    dept = (3599718 + 5592941 + 60909 + 57537) / 4407
    assert out["basis"]["vlc_scope"] == "departement"
    assert out["basis"]["vlc_per_dwelling"] == round(dept)
    assert out["basis"]["dwellings_sampled"] == 4407
    # Ten sales in Altenach's neighbour, none in Altenach: the department's median.
    assert out["basis"]["surface_scope"] == "departement"
    assert out["estimate"]["spread_pct"] == 50
    caveats = " ".join(out["caveats"])
    assert ("seulement 0 logement(s) taxé(s) à la taxe d'habitation dans la commune : "
            "valeur locative moyenne du département") in caveats
    assert "pas de TEOM" in caveats and out["estimate"]["teom"] == 0
    assert "TEOM" not in out["summary"]


def test_few_sales_widen_the_range_and_say_why(reference):
    out = property_tax.estimate(insee="68001", surface=100)
    assert out["basis"]["vlc_scope"] == "commune"
    assert out["basis"]["surface_scope"] == "departement"
    assert out["estimate"]["spread_pct"] == 50
    assert any("ventes dans la commune" in c for c in out["caveats"])


def test_no_sales_at_all_take_the_national_surface(reference):
    out = property_tax.estimate(insee="15037", surface=65)
    assert out["basis"]["surface_scope"] == "national"
    assert out["basis"]["surface_reference"] == property_tax.NATIONAL_SURFACE
    assert out["estimate"]["base"] == round((246381 + 62859) / (195 + 53) / 2)
    assert any("référence nationale (65 m²)" in c for c in out["caveats"])


def test_an_arrondissement_is_answered_with_its_city(reference):
    out = property_tax.estimate(insee="75111", surface=45)
    assert out["insee"] == "75056" and out["commune"] == "Paris"
    assert out["basis"]["surface_reference"] == 45.0
    assert out["rates_pct"]["tse"] == 0.377 and out["rates_pct"]["tasa"] == 0.189
    assert any("arrondissements" in c for c in out["caveats"])
    assert not any("arrondissements" in c for c in
                   property_tax.estimate(insee="75056", surface=45)["caveats"])


def test_city_names_resolve_whatever_their_spelling(reference):
    assert property_tax.estimate(city="mulhouse", surface=60)["insee"] == "68224"
    assert property_tax.estimate(city="Paris")["insee"] == "75056"
    assert property_tax.resolve("Lyon") == [{"insee": "69123", "commune": "Lyon",
                                             "department": "69"}]
    ambiguous = property_tax.estimate(city="Sainte-Colombe")
    assert ambiguous["error"].startswith("2 communes s'appellent Sainte-Colombe")
    assert [c["insee"] for c in ambiguous["candidates"]] == ["17319", "69189"]
    assert property_tax.estimate(city="Sainte Colombe", department="69")["insee"] == "69189"
    unknown = property_tax.estimate(city="Atlantis")
    assert unknown["error"] == "commune inconnue du REI : Atlantis"


def test_a_name_from_the_rents_reference_is_preferred(reference):
    con = duckdb.connect(str(reference))
    con.execute("CREATE TABLE ref_rents AS SELECT '68224' AS code_commune, "
                "'Mulhouse (68)' AS commune")
    con.close()
    assert property_tax.estimate(insee="68224")["commune"] == "Mulhouse (68)"
    assert property_tax.estimate(insee="15037")["commune"] == "Champagnac"


@pytest.mark.parametrize("order", [1, -1])
def test_two_spellings_in_the_rents_reference_give_one_name(reference, order):
    """A segment kept from an older edition may write the commune otherwise."""
    names = ["Mulhausen", "Mulhouse (68)", "Mulhouse (68)"]
    con = duckdb.connect(str(reference))
    con.execute("CREATE TABLE ref_rents (code_commune VARCHAR, commune VARCHAR)")
    con.executemany("INSERT INTO ref_rents VALUES ('68224', ?)", [(n,) for n in names[::order]])
    con.close()
    assert property_tax.estimate(insee="68224")["commune"] == "Mulhouse (68)"


@pytest.mark.parametrize("kwargs, message", [
    ({"insee": "68224", "surface": 0}, "surface : des m² habitables"),
    ({"insee": "68224", "surface": float("nan")}, "surface : des m² habitables"),
    ({"insee": "68224", "surface": 5001}, "surface : des m² habitables"),
    ({"insee": "68224", "units": 2.5}, "units : nombre de logements"),
    ({"insee": "68224", "units": 51}, "units : nombre de logements"),
    ({}, "city or insee is required"),
])
def test_bad_input_is_refused(reference, kwargs, message):
    assert property_tax.estimate(**kwargs)["error"].startswith(message)


def test_the_edges_are_accepted(reference):
    assert "error" not in property_tax.estimate(insee="68224", surface=5000, units=50)


def test_an_unknown_commune_or_a_file_without_the_rei(reference, tmp_path, monkeypatch):
    assert property_tax.estimate(insee="01053")["error"] == (
        "pas de taxe foncière de référence pour la commune 01053")
    assert "error" in property_tax.estimate(insee="12345")
    bare = tmp_path / "bare.duckdb"
    duckdb.connect(str(bare)).close()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(bare))
    assert "arpent-init" in property_tax.estimate(insee="68224")["hint"]
    assert property_tax.resolve("Mulhouse") == []


# ------------------------------------------------------------ cash-flow

def _cashflow(**kw):
    home = Rental(150_000, 1_500, units=3)
    return rental_cashflow(home, Tax(), borrowing.LoanTerms(rate_pct=3.5), None, 900.0, **kw)


def test_the_cashflow_takes_the_estimate_without_its_teom(reference):
    est = property_tax.estimate(insee="68224", surface=180, units=3)
    out = _cashflow(property_tax_estimate=est)
    assert out["annual"]["owner_costs_detail"]["property_tax"] == est["estimate"]["property_tax"]
    assert "property_tax_annual" in out["defaults_used"]
    e = est["estimate"]
    assert out["property_tax_estimate"] == {
        "commune": "Mulhouse", "insee": "68224", "year": 2025,
        "low": e["property_tax_low"], "high": e["property_tax_high"], "teom": e["teom"],
        "source": property_tax.SOURCE}
    line = next(a for a in out["assumptions"] if a.startswith("Taxe foncière"))
    eur = property_tax._eur
    assert line == (f"Taxe foncière estimée {eur(e['property_tax'])} par an (taux Mulhouse "
                    f"2025, fourchette {eur(e['property_tax_low'])} – "
                    f"{eur(e['property_tax_high'])}), hors TEOM de {eur(e['teom'])} "
                    "récupérable sur les locataires.")
    assert "hypothèse par défaut" not in line


def test_a_given_tax_wins_over_the_estimate(reference):
    est = property_tax.estimate(insee="68224", surface=180)
    home = Rental(150_000, 1_500, property_tax_annual=2_000)
    out = rental_cashflow(home, Tax(), borrowing.LoanTerms(rate_pct=3.5), None, 900.0,
                          property_tax_estimate=est)
    assert out["annual"]["owner_costs_detail"]["property_tax"] == 2_000
    assert "property_tax_estimate" not in out


async def test_the_mcp_tools_estimate_and_pass_it_on(reference):
    from arpent import server

    out = await server.property_tax_estimate(insee="68224", surface=180, units=3)
    assert out["estimate"]["property_tax"] > 0
    flow = await server.rental_cashflow(150_000, 1_500, units=3, insee="68224", surface=180,
                                        monthly_payment=900)
    tax = flow["annual"]["owner_costs_detail"]["property_tax"]
    assert tax == out["estimate"]["property_tax"] and flow["property_tax_estimate"]
    # Given, the tax is not looked up at all.
    given = await server.rental_cashflow(150_000, 1_500, insee="99999", monthly_payment=900,
                                         property_tax_annual=1_234)
    assert given["annual"]["owner_costs_detail"]["property_tax"] == 1_234
    assert not any("non estimée" in w for w in given["warnings"])


async def test_without_an_estimate_the_month_of_rent_stays_and_says_why(reference, monkeypatch):
    from arpent import server

    flow = await server.rental_cashflow(150_000, 1_500, insee="99999", monthly_payment=900)
    assert flow["annual"]["owner_costs_detail"]["property_tax"] == 1_500
    assert ("Taxe foncière non estimée (pas de taxe foncière de référence pour la commune "
            "99999) : un mois de loyer retenu.") in flow["warnings"]
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(reference.parent / "missing.duckdb"))
    flow = await server.rental_cashflow(150_000, 1_500, insee="68224", monthly_payment=900)
    assert any(w.startswith("Taxe foncière non estimée (RuntimeError: DVF DuckDB file not")
               for w in flow["warnings"])
    out = await server.property_tax_estimate(insee="68224")
    assert out["error"].startswith("RuntimeError") and "arpent-init" in out["hint"]
    bad = await server.rental_cashflow(150_000, 1_500, insee="68224", units=0)
    assert bad["error"].startswith("invalid input")


# ------------------------------------------- houses, buildings, lots, works

THREE_FLATS = [{"kind": "logement", "label": f"T{n}", "rent_monthly": 450, "source": "estime"}
               for n in (2, 3, 4)] + [
    {"kind": "garage", "label": "garage", "rent_monthly": 60, "source": "utilisateur"}]


def _tax(flow):
    return flow["annual"]["owner_costs_detail"]["property_tax"]


async def test_a_house_is_taxed_on_its_own_surface_as_one_dwelling(reference):
    from arpent import server

    house = await server.rental_cashflow(200_000, 1_100, property_type="house", insee="68224",
                                         surface=110, monthly_payment=900)
    est = property_tax.estimate(insee="68224", surface=110)["estimate"]
    assert _tax(house) == est["property_tax"] == round(MULHOUSE_VLC / 2 / 60 * 110
                                                       * MULHOUSE_FB / 100)
    assert house["property_type"] == "house" and est["units"] == 1
    assumptions = " ".join(house["assumptions"])
    assert "Maison : pas de copropriété" in assumptions
    assert f"Taxe foncière estimée {property_tax._eur(est['property_tax'])}" in assumptions
    # Works at purchase move the loan, not the taxe foncière of the commune.
    worked = await server.rental_cashflow(200_000, 1_100, property_type="house", insee="68224",
                                          surface=110, works_cost=30_000)
    assert _tax(worked) == _tax(house) and worked["works"]["cost"] == 30_000


async def test_a_building_without_a_surface_counts_its_dwellings(reference):
    from arpent import server

    one = property_tax.estimate(insee="68224")["estimate"]["property_tax"]
    three = property_tax.estimate(insee="68224", units=3)["estimate"]["property_tax"]
    assert three == round(MULHOUSE_VLC / 2 * 3 * MULHOUSE_FB / 100) and three > one
    building = await server.rental_cashflow(240_000, 1_400, units=3, property_type="building",
                                            insee="68224", monthly_payment=900)
    assert building["property_type"] == "building" and _tax(building) == three


async def test_a_building_let_by_lots_is_taxed_on_the_lots_dwellings(reference):
    from arpent import server

    # No `units`: the three dwellings of the lots make it, the garage does not.
    flow = await server.rental_cashflow(240_000, lots=THREE_FLATS, insee="68224",
                                        monthly_payment=900)
    assert flow["property_type"] == "building" and len(flow["lots"]) == 4
    assert _tax(flow) == property_tax.estimate(insee="68224", units=3)["estimate"]["property_tax"]
    assert flow["property_tax_estimate"]["commune"] == "Mulhouse"
    sized = await server.rental_cashflow(240_000, lots=THREE_FLATS, insee="68224", surface=180,
                                         monthly_payment=900)
    est = property_tax.estimate(insee="68224", surface=180, units=3)["estimate"]
    assert _tax(sized) == est["property_tax"]
    assert sized["property_tax_estimate"]["low"] == est["property_tax_low"]
    # Without the commune, the month of rent of the lots, hors charges.
    bare = await server.rental_cashflow(240_000, lots=THREE_FLATS, monthly_payment=900)
    assert _tax(bare) == 3 * 450 + 60 and "property_tax_estimate" not in bare


# ------------------------------------------------------- exact answers

BASE_CAVEATS = [
    "ESTIMATION : la valeur locative cadastrale du bien n'est pas publique ; c'est celle d'un "
    "logement moyen de la commune (résidences secondaires et logements vacants taxés), ramenée "
    "au m² — l'avis de taxe foncière du vendeur donne le vrai montant",
    "un logement neuf, rénové ou de standing a souvent une valeur locative plus haute, un "
    "logement ancien non rénové une plus basse",
    "taux et valeurs locatives 2025 : l'année suivante, les bases sont revalorisées et les taux "
    "peuvent être revotés",
    "exonérations non comptées (construction neuve les 2 premières années, logement social, "
    "propriétaires âgés ou modestes)",
]
TEOM_CAVEAT = ("TEOM au taux plein de la commune (certaines zones ont un taux réduit) ; elle se "
               "récupère sur le locataire avec les charges")
NO_TEOM_CAVEAT = ("pas de TEOM dans la commune : une redevance d'ordures ménagères est facturée "
                  "à part, non comptée ici")
FEW_SALES_CAVEAT = ("trop peu de ventes dans la commune : surface médiane des logements vendus "
                    "dans le département")


def _sql(db, *statements):
    con = duckdb.connect(str(db))
    try:
        for s in statements:
            con.execute(s)
    finally:
        con.close()


def test_the_rates_are_the_notices_to_the_third_decimal():
    row = {"rate_commune": 40.0, "rate_epci": 3.0, "rate_gemapi": 0.1,
           "rate_syndicates": 1.5, "rate_tasa": 0.25, "rate_tse": 0.21234,
           "rate_tse_other": 0.1, "rate_teom": 10.0}
    # main 43.1 (+3 %), other 1.75 (+8 %), TSE 0.31234 (+9 %), TEOM +8 %.
    assert property_tax._rates(row) == {
        "commune": 40.0, "epci": 3.0, "syndicates": 1.5, "tse": 0.312, "gemapi": 0.1,
        "tasa": 0.25, "property_tax": 45.162, "teom": 10.0,
        "property_tax_with_fees": 46.623, "teom_with_fees": 10.8}


def test_the_mean_vlc_takes_both_kinds_of_dwellings_and_its_edges():
    vlc = property_tax._vlc
    blank = {"n_second_homes": None, "n_vacant": None, "vlc_second_homes": None,
             "vlc_vacant": None}
    # Thirty dwellings, either kind alone, are enough; a masked cell counts nothing.
    assert vlc({**blank, "n_vacant": 30, "vlc_vacant": 60_000.0}, None) == (2000.0, 30, "commune")
    assert vlc({**blank, "n_second_homes": 30, "vlc_second_homes": 60_000.0}, None) == (
        2000.0, 30, "commune")
    assert vlc({**blank, "n_vacant": 29}, None) == (None, 29, "commune")
    dept = {"n_dwellings": 30, "vlc_dwellings": 1800.0}
    assert vlc({**blank, "n_vacant": 5}, dept) == (1800.0, 30, "departement")
    assert vlc({**blank, "n_vacant": 5}, {**dept, "n_dwellings": 29}) == (None, 5, "commune")


def test_thirty_sales_make_a_median():
    surface = property_tax._surface
    commune = {"surface_n": 30, "surface_median": 61.0}
    dept = {"surface_n": 30, "surface_median": 70.0}
    assert surface(commune, dept) == (61.0, "commune")
    assert surface({**commune, "surface_n": 29}, dept) == (70.0, "departement")
    assert surface({**commune, "surface_n": 29}, {**dept, "surface_n": 29}) == (
        property_tax.NATIONAL_SURFACE, "national")


def test_the_smallest_surface_and_a_single_dwelling_are_accepted(reference):
    for kwargs in ({"surface": 1}, {"surface": 0.5}, {"units": 1}):
        assert "error" not in property_tax.estimate(insee="68224", **kwargs)


def test_mulhouse_whole(reference):
    out = property_tax.estimate(insee="68224", surface=180.26, units=2)
    assert out["epci"] == "CA Mulhouse Alsace Agglomération"
    assert out["caveats"] == [*BASE_CAVEATS, TEOM_CAVEAT]
    est = out["estimate"]
    assert est["surface"] == 180.3 and est["units"] == 2 and est["spread_pct"] == 35
    assert est["total_per_unit"] == round(est["total"] / 2)
    assert property_tax.estimate(insee="68224", surface=180)["estimate"]["surface"] == 180.0


def test_the_reference_surface_keeps_one_decimal(reference):
    _sql(reference, "UPDATE ref_property_tax SET surface_median = 61.27 "
                    "WHERE code_commune = '68224'")
    out = property_tax.estimate(insee="68224", surface=60)
    assert out["basis"]["surface_reference"] == 61.3
    assert out["basis"]["base_ppsqm"] == round(MULHOUSE_VLC / 2 / 61.27, 2)


def test_a_commune_without_teom_and_with_a_borrowed_vlc_says_all(reference):
    _sql(reference, "UPDATE ref_property_tax SET n_second_homes = 5, n_vacant = 10 "
                    "WHERE code_commune = '68002'")
    out = property_tax.estimate(insee="68002", surface=100)
    assert out["caveats"] == [
        *BASE_CAVEATS, NO_TEOM_CAVEAT,
        "seulement 15 logement(s) taxé(s) à la taxe d'habitation dans la commune : valeur "
        "locative moyenne du département",
        FEW_SALES_CAVEAT]
    assert out["summary"] == (
        "Taxe foncière estimée 497 € par an, fourchette 248 € – 745 € : taux Altenach 2025 "
        "(29,65 % de foncier bâti) appliqués à la valeur locative moyenne d'un logement de la "
        "commune.")


def test_few_sales_and_an_arrondissement_say_so_word_for_word(reference):
    assert property_tax.estimate(insee="68001", surface=100)["caveats"] == [
        *BASE_CAVEATS, NO_TEOM_CAVEAT, FEW_SALES_CAVEAT]
    assert property_tax.estimate(insee="75111", surface=45)["caveats"] == [
        *BASE_CAVEATS, TEOM_CAVEAT,
        "le REI ne détaille pas les arrondissements : taux et valeur locative de la ville "
        "entière"]


def test_the_national_surface_widens_the_range(reference):
    out = property_tax.estimate(insee="15037", surface=65)
    assert out["basis"]["vlc_scope"] == "commune"
    assert out["estimate"]["spread_pct"] == 50


def test_a_corsican_code_is_read_in_capitals(reference):
    _sql(reference, "INSERT INTO ref_property_tax SELECT * REPLACE ('2A004' AS code_commune) "
                    "FROM ref_property_tax WHERE code_commune = '68224'")
    assert property_tax.city_code(" 2a004 ") == "2A004"
    out = property_tax.estimate(insee="2a004", surface=60)
    assert out["insee"] == "2A004"
    assert not any("arrondissements" in c for c in out["caveats"])


def test_resolve_names_and_departments(reference):
    assert property_tax.resolve("Sainte-Colombe") == [
        {"insee": "17319", "commune": "Sainte Colombe", "department": "17"},
        {"insee": "69189", "commune": "Sainte-Colombe", "department": "69"}]
    assert property_tax._name(None) is None
    assert property_tax._name("SAINT ETIENNE") == "Saint Etienne"


def test_percentages_are_written_the_french_way():
    assert [property_tax._pct(v) for v in (46.916, 12.1, 20.0, 0.5)] == [
        "46,92 %", "12,1 %", "20 %", "0,5 %"]


def test_the_errors_say_what_to_do(reference):
    assert property_tax.estimate(city="Atlantis") == {
        "error": "commune inconnue du REI : Atlantis",
        "hint": "passe le code INSEE (geocode le donne), ou construis la référence : "
                "arpent-init --refresh"}
    assert property_tax.estimate(insee="01053") == {
        "error": "pas de taxe foncière de référence pour la commune 01053",
        "hint": "le REI n'est peut-être pas encore construit dans ce fichier DVF "
                "(arpent-init --status le dit)"}
