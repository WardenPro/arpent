"""Un nom de commune se compare partout sous une seule clé : `duck.commune_key`.

L'INSEE écrit « Œuilly », « Schœneck », « Vandœuvre-lès-Nancy » ; un clavier
écrit « Oeuilly », « Schoeneck », « Vandoeuvre les Nancy ». Chaque module qui
cherchait une commune par son nom avait son propre repli (accents, casse,
tirets), et la plupart oubliaient la ligature : la commune restait introuvable
dans un sens ou dans l'autre.

Le monde ci-dessous est un vrai fichier DuckDB + SQLite, construit par les
vrais constructeurs (`build_rents`, `build_property_tax`, `build_h3`) : les
références y gardent le nom tel que la source l'écrit, jamais une clé repliée.
Chaque test passe par la fonction que l'outil appelle. Rien ne sort sur le
réseau.
"""
from __future__ import annotations

import copy
import os
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import duckdb
import pytest
from hypothesis import given, settings, strategies as st

from arpent import (
    coverage,
    dblock,
    duck,
    insee,
    opendata,
    property_tax,
    rent_market,
    rents,
    store,
    yields,
)
from arpent.adapters.leboncoin import listing_from_ad
from arpent.duck import commune_key, commune_sql
from arpent.indexer.area import _extra
from arpent.text import fold
from arpent.tools import map_communes, price_history, query_parse
from arpent.web import data

from . import test_property_tax as rei
from .conftest import require_h3
from .fixtures import AD_FULL
from .hypothesis_profiles import examples
from .test_rents import HEADER as RENTS_HEADER, build_rents
from .test_web import DVF_COLUMNS, DVF_DDL, RENT_COLUMNS, build_h3

LAT, LNG = 48.66, 6.17

RENTS_CSV = "\r\n".join([
    RENTS_HEADER,
    # Two communes are called Œuilly: the Aisne's and the Marne's.
    "1;02565;Œuilly;1;02;32;8,0;6,0;10,0;commune;40;40;0,6",
    "2;51410;Œuilly;1;51;44;9,0;7,0;11,0;commune;40;40;0,6",
    "3;57638;Schœneck;1;57;44;8,5;6,5;10,5;commune;40;40;0,6",
    "4;54547;Vandœuvre-lès-Nancy;1;54;44;11,0;9,0;13,0;commune;400;400;0,7",
    "5;94038;L'Haÿ-les-Roses;1;94;11;18,0;15,0;21,0;commune;400;400;0,7",
    "6;54395;Nancy;1;54;44;12,0;10,0;14,0;commune;900;900;0,7",
]) + "\r\n"


def _rei_row(dep: str, com: str, name: str) -> str:
    """A commune of the REI with a rate and a VLC, written in capitals as the
    DGFiP does. Its file is Latin-1, which has no « Œ » : the ligature is
    always unfolded there."""
    return rei._row(dep, com, name, "CC", "1", "20.00000", "1", "0", "0", "0", "0", "0",
                    "0", "0", "0", "100000", "", "40", "", "", "")


REI_CSV = ("\r\n".join([
    rei.HEADER,
    _rei_row("02", "565", "OEUILLY"),
    _rei_row("51", "410", "OEUILLY"),
    _rei_row("57", "638", "SCHOENECK"),
    _rei_row("54", "547", "VANDOEUVRE LES NANCY"),
    _rei_row("94", "038", "L'HAY-LES-ROSES"),
    _rei_row("54", "395", "NANCY"),
]) + "\r\n").encode("latin-1")

# (code, name as DVF writes it, flats sold, €/m²)
TOWNS = [
    ("54547", "Vandœuvre-lès-Nancy", 8, 2000.0),
    ("54395", "Nancy", 6, 3000.0),
    ("02565", "Œuilly", 5, 1000.0),
    ("51410", "Œuilly", 5, 1500.0),
    ("94038", "L'Haÿ-les-Roses", 5, 5000.0),
]


def _sales() -> list[tuple]:
    rows: list[tuple] = []
    for t, (code, name, sold, ppsqm) in enumerate(TOWNS):
        for i in range(sold):
            rows.append(("2024-06-01", 2024, "Vente", ppsqm * 50.0, code, name, "RUE TEST",
                         str(len(rows) + 1), "Appartement", 50.0, None,
                         LNG + t * 0.05 + i * 0.0012, LAT + t * 0.05, ppsqm))
    return rows


def _rental(lid: str, city: str, *, insee: str | None = None, department: str = "54",
            price: float = 600.0) -> tuple:
    now = int(time.time())
    return (lid, "leboncoin", "for_rent", "apartment", 50.0, 2, price, "particulier",
            f"Location {lid}", f"https://example.test/{lid}", LAT, LNG, "54500", city,
            department, insee, now - 86400 * 3, now)


RENTALS = [
    # Indexed before the INSEE code was deduced: only the town and the department.
    *[_rental(f"oe-{i}", "Vandœuvre-lès-Nancy") for i in range(4)],
    # The same town, typed on a keyboard by another site.
    *[_rental(f"kb-{i}", "Vandoeuvre les Nancy", price=660.0) for i in range(3)],
    _rental("nancy-0", "Nancy", insee="54395", price=900.0),
    _rental("nancy-1", "Nancy", insee="54395", price=900.0),
    # A homonym's neighbour: one more word is another commune.
    _rental("other", "Vandœuvre-lès-Nancy-le-Haut"),
    # The same name in another department is another commune.
    _rental("far", "Vandœuvre-lès-Nancy", department="10"),
]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """One DVF file with the two references and the sales, and a listings cache."""
    require_h3()
    db = tmp_path / "dvf.duckdb"
    # The REI first: with no sales in the file yet, it reads no surface.
    rei_zip = tmp_path / "REI_2025.zip"
    rei_zip.write_bytes(rei._zip(REI_CSV))
    assert rei.build.build(db, file=rei_zip, min_rows=1) == 0
    files = {}
    for segment in ("apartment", "apartment_12", "apartment_3", "house"):
        files[segment] = tmp_path / f"{segment}.csv"
        files[segment].write_bytes(RENTS_CSV.encode("cp1252"))
    assert build_rents.build(db, files=files, year=2025, min_rows=1) == 0
    con = duckdb.connect(str(db))
    con.execute(DVF_DDL)
    con.execute("ALTER TABLE dvf ADD COLUMN code_postal VARCHAR")
    con.execute("ALTER TABLE dvf ADD COLUMN nombre_pieces_principales INTEGER")
    con.executemany(f"INSERT INTO dvf ({DVF_COLUMNS}) VALUES ({','.join('?' * 14)})", _sales())
    con.close()
    assert build_h3.build(db) == 0

    listings = tmp_path / "listings.db"
    conn = sqlite3.connect(listings)
    conn.executescript(store._SCHEMA)
    conn.executemany(
        f"INSERT INTO listings ({RENT_COLUMNS}) VALUES ({','.join('?' * 18)})", RENTALS)
    conn.commit()
    conn.close()

    monkeypatch.setattr(duck, "DVF_DB_PATH", str(db))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(db))
    monkeypatch.setattr(duck, "_con", None)
    yield db
    duck.close()


# ------------------------------------------------------------------ the key

# (a spelling, the key every spelling of that name must give)
SPELLINGS = [
    ("Œuilly", "oeuilly"), ("ŒUILLY", "oeuilly"), ("Oeuilly", "oeuilly"), ("OEUILLY", "oeuilly"),
    ("Schœneck", "schoeneck"), ("schoeneck", "schoeneck"),
    ("Vandœuvre-lès-Nancy", "vandoeuvre les nancy"),
    ("VANDOEUVRE LES NANCY", "vandoeuvre les nancy"),
    ("  Vandoeuvre - lès \t Nancy ", "vandoeuvre les nancy"),
    ("L'Haÿ-les-Roses", "l hay les roses"), ("L’Haÿ-les-Roses", "l hay les roses"),
    ("L HAY LES ROSES", "l hay les roses"),
    ("Saint-Étienne", "saint etienne"), ("SAINT ETIENNE", "saint etienne"),
    # What the key does not do, on purpose: « St » is not spelled out (only
    # insee.normalize_name does, for the ads), and no commune of France is
    # written with « æ », which stays as it is.
    ("St-Étienne", "st etienne"), ("Ærø", "ærø"),
    ("", ""), ("-", ""),
    # Copied from a web page: the spaces and the hyphen that do not break a line.
    ("Vandœuvre\u00a0lès\u202fNancy", "vandoeuvre les nancy"),
    ("\u00a0Saint\u2011Étienne\u2009", "saint etienne"), ("Saint\u2010Étienne", "saint etienne"),
    ("L'Haÿ\u2003les\u3000Roses", "l hay les roses"),
    ("Nancy\x1c\x1d\x1e\x1f\x85", "nancy"),
]


@pytest.mark.parametrize("name,key", SPELLINGS)
def test_python_and_sql_fold_a_name_to_the_same_key(name, key):
    assert commune_key(name) == key
    con = duckdb.connect()
    for column in ("commune", "city"):
        # B608: `commune_sql` is a fixed fragment, the name is bound.
        (folded,), = con.execute(
            f"SELECT {commune_sql(column)} FROM (SELECT ? AS {column})",  # nosec B608
            [name]).fetchall()
        assert folded == key
    con.close()


def test_the_key_of_no_name_is_empty():
    assert commune_key(None) == ""


# The characters of the names the two sides are held to agree on: Latin letters
# with their accents, composed or not, digits and punctuation (U+0020 to U+024F,
# the combining accents), every space Unicode knows, the typographic punctuation
# and what Unicode keeps for compatibility of the Latin script (superscripts and
# letter-like signs, ligatures, full width), and the separators Python alone
# reads as spaces. Other scripts are out: no name of a commune is written in one.
_NAME_ALPHABET = sorted(
    {chr(c) for block in (range(0x20, 0x250), range(0x300, 0x34f), range(0x2000, 0x20a0),
                          range(0x2100, 0x2190), range(0xfb00, 0xfb07), range(0xff00, 0xff5f))
     for c in block if unicodedata.category(chr(c)) != "Cn"}
    | set("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f\x85\u1680\u3000"))
_SEPARATORS = " \u00a0\u202f\u2009\t-\u2010\u2011'’"
_NAMES = st.lists(
    st.text(st.sampled_from(_NAME_ALPHABET), max_size=12) | st.sampled_from(_SEPARATORS),
    max_size=8).map("".join)
_PARITY = duckdb.connect()


@settings(max_examples=examples(400), deadline=None)
@given(name=_NAMES)
def test_python_and_sql_give_any_name_the_same_key(name):
    """A stored name and a typed one are compared across the two: a gap between
    them is a commune that cannot be found."""
    # B608: `commune_sql` is a fixed fragment, the name is bound.
    (folded,), = _PARITY.execute(
        f"SELECT {commune_sql('commune')} FROM (SELECT ? AS commune)",  # nosec B608
        [name]).fetchall()
    assert folded == commune_key(name)


def test_the_alphabet_of_the_property_holds_what_a_web_page_writes():
    """The property above proves nothing on a character it never draws."""
    for char in "\u00a0\u202f\u2009\u2011\u2010œŒÿÉ’'-\u0301ﬁ²Ĳª½№Ａ":
        assert char in _NAME_ALPHABET


def _sql_keys(name: str) -> tuple:
    """Every way DuckDB keys a name: of a commune, of an ad's town, each with
    an arrondissement read as its city or not."""
    fragments = [commune_sql("commune"), commune_sql("commune", parent=True),
                 duck.town_sql("city"), duck.town_sql("city", parent=True)]
    # B608: fixed fragments, the name is bound.
    return _PARITY.execute(
        f"SELECT {', '.join(fragments)} FROM (SELECT ? AS commune, ? AS city)",  # nosec B608
        [name, name]).fetchone()


def _python_keys(name: str) -> tuple:
    def city(key):
        return re.sub(duck._ARRONDISSEMENT_OF, r"\1", key)

    return (commune_key(name), city(commune_key(name)),
            duck.town_key(name), city(duck.town_key(name)))


# Names a page or a source writes that a keyboard does not.
@pytest.mark.parametrize("name,key", [
    ("Saint\u00a0Étienne", "saint etienne"), ("Saint\u202fLô", "saint lo"),
    ("Paris\u00a08e arrondissement", "paris 8e arrondissement"),
    ("Sainte\u2011Foy", "sainte foy"), ("Ａix", "aix"), ("ﬁ", "fi"),
    ("Ｓｔ－Ｄｉé ８８１００", "st die 88100"), ("Ĳ½ Cedex", "ij1⁄2 cedex"),
    ("\u00a8Œ\u2026", "oe..."),
])
def test_python_and_duckdb_key_what_a_page_writes_alike(name, key):
    assert commune_key(name) == key
    assert _sql_keys(name) == _python_keys(name)


@settings(max_examples=examples(400))
@given(name=_NAMES)
def test_every_key_of_duckdb_is_pythons(name):
    assert _sql_keys(name) == _python_keys(name)


def test_every_character_of_a_name_folds_alike():
    """A property draws a few hundred names; the characters are few enough to
    be read one by one."""
    names = [f"a{char}a" for char in _NAME_ALPHABET]
    # B608: `commune_sql` is a fixed fragment, the names are bound.
    folded = _PARITY.execute(
        f"SELECT {commune_sql('commune')} FROM (SELECT unnest(?) AS commune)",  # nosec B608
        [names]).fetchall()
    assert [n for n, (f,) in zip(names, folded, strict=True) if f != commune_key(n)] == []


def test_a_reference_name_written_with_odd_spaces_is_found(world):
    """The Carte des loyers and the REI may write two spaces, or one that does
    not break: the name is read under the key of every commune."""
    con = duckdb.connect(str(world))
    for table, name in (("ref_rents", "Schœneck\u00a0 Le  Haut"),
                        ("ref_property_tax", "SCHOENECK\u202f\u00a0LE  HAUT")):
        con.execute(f"UPDATE {table} SET commune = ? WHERE code_commune = '57638'", [name])  # nosec B608
    con.close()
    for module in (rents, property_tax):
        assert [c["insee"] for c in module.resolve("Schoeneck le Haut")] == ["57638"]


# ------------------------------------------------------ the town of an ad

# (the town as a site or a keyboard writes it, its key)
LABELS = [
    # leboncoin: the postcode, often the neighbourhood after it.
    ("Nantes 44000", "nantes"), ("NANTES", "nantes"),
    ("Thonon-les-Bains 74200 Ouest", "thonon les bains"),
    ("Roanne 42300 Centre-ville - Varenne", "roanne"),
    ("Vandœuvre-lès-Nancy\u00a054500", "vandoeuvre les nancy"),
    ("Nantes  44000", "nantes"), ("Bourg 12345 54321", "bourg"),
    # A business address, and « St » for « Saint ».
    ("Saint-Denis Cedex", "saint denis"), ("Lyon CEDEX 03", "lyon"),
    ("St-Étienne", "saint etienne"), ("Ste Colombe 69560", "sainte colombe"),
    ("Estrées-St-Denis 60190", "estrees saint denis"), ("St", "saint"),
    # An arrondissement is kept: only `parent` reads it as its city.
    ("Paris 15e Arrondissement", "paris 15e arrondissement"),
    ("Lyon 3e Arrondissement 69003", "lyon 3e arrondissement"),
    # Not a postcode: nothing before it, four or six figures, a figure in the name.
    ("44000", "44000"), ("44000 Nantes", "44000 nantes"), ("Arc 1800", "arc 1800"),
    ("Nantes 440001", "nantes 440001"), ("Nantes 4400", "nantes 4400"),
    ("Paris 15", "paris 15"), ("Villeneuve 2 59650", "villeneuve 2"),
    # Not « St »: the letters inside a word, and a postcode glued to the name.
    ("Le Bost", "le bost"), ("Est", "est"), ("Stains 93240", "stains"), ("Nantes44000", "nantes44000"),
    # What RE2 calls a word is ASCII: both sides read « st » after any other letter.
    ("Øst", "øsaint"),
    ("", ""), ("-", ""), ("Cedex", "cedex"),
]


def _town_sql(label, *, parent: bool = False):
    # B608: `town_sql` is a fixed fragment, the label is bound.
    (key,), = _PARITY.execute(
        f"SELECT {duck.town_sql('city', parent=parent)} FROM (SELECT ? AS city)",  # nosec B608
        [label]).fetchall()
    return key


@pytest.mark.parametrize("label,key", LABELS)
def test_python_duckdb_and_sqlite_read_the_town_of_an_ad_alike(label, key, tmp_path):
    assert duck.town_key(label) == store.town_key(label) == key
    assert _town_sql(label) == key
    with store._connect(tmp_path / "listings.db") as conn:
        assert conn.execute("SELECT town_key(?)", (label,)).fetchone()[0] == key


def test_the_town_of_no_ad_is_empty():
    assert duck.town_key(None) == "" and _town_sql(None) is None


@pytest.mark.parametrize("label,city", [
    ("Paris 15e Arrondissement", "paris"), ("Paris 15e Arrondissement 75015", "paris"),
    ("Lyon 3e Arrondissement 69003 Part-Dieu", "lyon"), ("Marseille 1er Arrondissement", "marseille"),
    ("Paris 75015", "paris"), ("Nancy 54000", "nancy"),
    # Only the three cities that have communes of their own under them.
    ("Toulouse 3e Arrondissement", "toulouse 3e arrondissement"),
])
def test_the_town_of_an_ad_names_its_city_when_asked(label, city):
    assert _town_sql(label, parent=True) == city
    # What the resolution of an ad's commune compares (insee.py), every city alike.
    assert insee.normalize_name(label) == city.removesuffix(" 3e arrondissement")


# What a label is made of, beside any text: the pieces the patterns look for.
_PIECES = ["St", "Ste", "ST", "Cedex", "CEDEX", "44000", "75015", "1234", "123456", "03", "15e",
           "1er", "Arrondissement", "Paris", "Lyon", "Saint"]
_LABELS = st.lists(
    st.text(st.sampled_from(_NAME_ALPHABET), max_size=6) | st.sampled_from(_SEPARATORS)
    | st.sampled_from(_PIECES), max_size=10).map("".join)


@settings(max_examples=examples(400), deadline=None)
@given(label=_LABELS)
def test_python_and_sql_give_any_label_the_same_town(label):
    """An ad is filed by one side and looked for by the other."""
    assert _town_sql(label) == duck.town_key(label)


def test_the_references_keep_the_name_as_their_source_writes_it(world):
    """No folded key is stored: a file built before this rule reads the same."""
    con = duckdb.connect(str(world), read_only=True)
    assert con.execute("SELECT DISTINCT commune FROM ref_rents WHERE code_commune = '57638'"
                       ).fetchall() == [("Schœneck",)]
    assert con.execute("SELECT commune FROM ref_property_tax WHERE code_commune = '57638'"
                       ).fetchall() == [("SCHOENECK",)]
    con.close()


# ------------------------------------------------------------ rent_estimate

@pytest.mark.parametrize("typed", ["Schœneck", "Schoeneck", "SCHŒNECK", "schoeneck"])
def test_the_rent_of_a_commune_with_a_ligature_whatever_the_keyboard(world, typed):
    out = rents.estimate(city=typed, property_type="apartment", surface=50)
    assert (out["insee"], out["commune"]) == ("57638", "Schœneck")
    assert out["estimate"]["rent_monthly"] == round(8.5 * 50)


def test_the_rent_tells_two_communes_of_one_ligature_name_apart(world):
    both = [{"insee": "02565", "commune": "Œuilly", "department": "02"},
            {"insee": "51410", "commune": "Œuilly", "department": "51"}]
    assert rents.resolve("Oeuilly") == rents.resolve("Œuilly") == both
    assert rents.estimate(city="Oeuilly") == {
        "error": "2 communes s'appellent Oeuilly : précise insee ou department",
        "candidates": both}
    assert rents.estimate(city="oeuilly", department="51")["insee"] == "51410"


def test_the_rent_reads_hyphens_and_both_apostrophes_as_spaces(world):
    for typed in ("L'Haÿ-les-Roses", "L’Haÿ-les-Roses", "l hay les roses", "L' Hay  les Roses"):
        assert [c["insee"] for c in rents.resolve(typed)] == ["94038"]
    assert rents.resolve("Vandoeuvre") == []     # a name, not the start of one


def test_a_city_published_by_arrondissement_is_named_with_any_spelling(world):
    for typed in ("Paris", " PARIS ", "paris"):
        assert rents.resolve(typed) == [{"insee": "75056", "commune": "Paris",
                                         "department": "75"}]


def test_several_dwellings_are_priced_in_a_commune_typed_without_its_ligature(world):
    out = rents.estimate_many([{"id": "a", "surface": 40}, {"id": "b", "surface": 60}],
                              city="Vandoeuvre les Nancy", property_type="apartment")
    assert (out["insee"], out["commune"]) == ("54547", "Vandœuvre-lès-Nancy")
    assert [e["estimate"]["rent_monthly"] for e in out["estimates"]] == [440, 660]


async def test_the_rent_tool_finds_the_commune_typed_on_a_keyboard(world):
    from arpent import server

    out = await server.rent_estimate(city="Oeuilly", department="02", surface=50)
    assert (out["insee"], out["estimate"]["rent_monthly"]) == ("02565", 400)


# ---------------------------------------------------- property_tax_estimate

@pytest.mark.parametrize("typed", ["Vandœuvre-lès-Nancy", "Vandoeuvre-lès-Nancy",
                                   "VANDŒUVRE LES NANCY", "vandoeuvre les nancy"])
def test_the_property_tax_of_a_commune_with_a_ligature_whatever_the_keyboard(world, typed):
    out = property_tax.estimate(city=typed, surface=60)
    assert out["insee"] == "54547"
    # The usual name comes from the Carte des loyers, the REI is in capitals.
    assert out["commune"] == "Vandœuvre-lès-Nancy"


def test_the_property_tax_tells_two_communes_of_one_ligature_name_apart(world):
    ambiguous = property_tax.estimate(city="Œuilly")
    assert ambiguous["error"] == "2 communes s'appellent Œuilly : précise insee ou department"
    assert ambiguous["candidates"] == property_tax.resolve("OEUILLY") == [
        {"insee": "02565", "commune": "Oeuilly", "department": "02"},
        {"insee": "51410", "commune": "Oeuilly", "department": "51"}]
    assert property_tax.estimate(city="Œuilly", department="51")["insee"] == "51410"


def test_the_property_tax_reads_hyphens_and_both_apostrophes_as_spaces(world):
    for typed in ("L'Haÿ-les-Roses", "L’Haÿ-les-Roses", "l hay les roses"):
        assert [c["insee"] for c in property_tax.resolve(typed)] == ["94038"]
    assert property_tax.resolve("Vandoeuvre") == []


def test_the_three_cities_of_the_rei_are_named_with_any_spelling(world):
    for typed, code in (("Paris", "75056"), (" LYON ", "69123"), ("marseille", "13055")):
        assert [c["insee"] for c in property_tax.resolve(typed)] == [code]


async def test_the_property_tax_tool_finds_the_commune_typed_with_its_ligature(world):
    from arpent import server

    out = await server.property_tax_estimate(city="Schœneck", surface=60)
    assert out["insee"] == "57638"


# ------------------------------------------------------------- rental_yield

def test_the_yield_by_code_counts_the_rentals_of_every_spelling(world):
    """DVF says « Vandœuvre-lès-Nancy » ; the ads without a code say it with or
    without the ligature and the hyphens."""
    y = yields.commune_yield(insee="54547", with_cells=False)
    assert y["rents"]["n"] == 7
    assert y["rents"]["median_ppsqm"] == 12.0
    assert y["sales"]["n_sales"] == 8
    assert y["gross_yield_pct"] == 7.2           # 12 × 12 / 2 000


@pytest.mark.parametrize("typed", ["Vandœuvre-lès-Nancy", "Vandoeuvre-lès-Nancy",
                                   "vandoeuvre les nancy", "VANDŒUVRE LÈS NANCY"])
def test_the_yield_by_name_finds_rentals_sales_and_code_whatever_the_keyboard(world, typed):
    y = yields.commune_yield(city=typed, with_cells=False)
    assert y["insee"] == "54547"
    # A name alone cannot tell the homonym of another department apart: 7 + 1.
    assert y["rents"]["n"] == 8
    assert (y["sales"]["n_sales"], y["sales"]["sale_ppsqm"]) == (8, 2000.0)
    assert y["gross_yield_pct"] == 7.2


def test_the_yield_by_name_leaves_the_other_communes_out(world):
    nancy = yields.commune_yield(city="nancy", with_cells=False)
    assert (nancy["insee"], nancy["rents"]["n"], nancy["sales"]["n_sales"]) == ("54395", 2, 6)
    assert yields.commune_yield(city="Vandoeuvre", with_cells=False)["rents"]["n"] == 0


@pytest.mark.parametrize("typed", ["Œuilly", "Oeuilly", "OEUILLY"])
def test_an_ambiguous_name_is_priced_on_the_sales_of_that_name(world, typed):
    """Two Œuilly: no code, so the sales are found by the name, in DVF itself."""
    y = yields.commune_yield(city=typed, with_cells=False)
    assert y["insee"] is None
    assert (y["sales"]["n_sales"], y["sales"]["sale_ppsqm"]) == (10, 1250.0)


def test_without_the_reference_the_sales_are_found_by_the_typed_name(world, monkeypatch):
    monkeypatch.setattr(yields, "_insee_of", lambda city: None)
    for typed in ("Vandoeuvre les Nancy", "L’Haÿ les Roses"):
        y = yields.commune_yield(city=typed, with_cells=False)
        assert y["insee"] is None and y["sales"]["n_sales"] in (8, 5)
    assert yields.commune_yield(city="Vandoeuvre", with_cells=False)["sales"]["n_sales"] == 0


async def test_the_yield_tool_finds_the_commune_typed_on_a_keyboard(world):
    from arpent import server

    out = await server.rental_yield(city="Vandoeuvre les Nancy")
    assert (out["insee"], out["rents"]["n"], out["gross_yield_pct"]) == ("54547", 8, 7.2)


# ------------------------------------------------- the INSEE code of an ad

@pytest.mark.parametrize("city", ["Vandœuvre-lès-Nancy", "Vandoeuvre-lès-Nancy",
                                  "VANDOEUVRE LES NANCY", "Vandœuvre lès Nancy 54500 Brabois"])
def test_an_ad_gets_its_code_whatever_the_spelling_of_its_town(city):
    index = insee.CommuneIndex()
    index.add("54500", "54547", "Vandœuvre-lès-Nancy", None)
    index.add("54500", "54578", "Villers-lès-Nancy", None)
    assert index.resolve("54500", city) == "54547"
    # The name alone in the department, under another of its postcodes.
    assert index.resolve("54510", city) == "54547"


def test_an_ads_town_is_keyed_like_every_commune_then_stripped_of_its_tail():
    for written, read in [
        ("Schœneck", "schoeneck"), ("L’Haÿ-les-Roses", "l hay les roses"),
        ("L'Haÿ-les-Roses 94240 Centre", "l hay les roses"),
        ("St-Étienne", "saint etienne"), ("Ste Colombe", "sainte colombe"),
        ("Paris 15e Arrondissement", "paris"), ("Nancy CEDEX 2", "nancy"), (None, ""),
    ]:
        assert insee.normalize_name(written) == read
    # A town with nothing to strip reads as its key.
    for name, key in SPELLINGS:
        if not name.startswith("St"):
            assert insee.normalize_name(name) == key


# ---------------------------------------------- DVF sales asked by the name

@pytest.mark.parametrize("typed", ["Vandœuvre-lès-Nancy", "Vandoeuvre les Nancy",
                                   "vandoeuvre-les-nancy", "VANDŒUVRE LÈS NANCY"])
async def test_the_sales_of_a_commune_are_found_whatever_the_keyboard(world, typed):
    sales = await opendata.dvf_search(nom_commune=typed)
    assert len(sales) == 8 and {s.commune for s in sales} == {"Vandœuvre-lès-Nancy"}


async def test_the_sales_by_name_are_those_of_the_whole_name_and_of_every_homonym(world):
    assert await opendata.dvf_search(nom_commune="Vandoeuvre") == []
    assert await opendata.dvf_search(nom_commune="Nancy-sur-Mer") == []
    assert len(await opendata.dvf_search(nom_commune="nancy")) == 6
    assert len(await opendata.dvf_search(nom_commune="Oeuilly")) == 10
    # The other filters still narrow it.
    assert len(await opendata.dvf_search(nom_commune="Oeuilly", code_insee="51410")) == 5
    assert len(await opendata.dvf_search(nom_commune="l’hay les roses", limit=3)) == 3


@pytest.mark.parametrize("typed", ["Vandœuvre-lès-Nancy", "Vandoeuvre les Nancy",
                                   " vandoeuvre-les-nancy ", "VANDŒUVRE LÈS NANCY"])
def test_the_price_chart_resolves_a_commune_whatever_the_keyboard(world, typed):
    town, = price_history.resolve(typed)
    assert (town["code_commune"], town["commune"], town["n"]) == (
        "54547", "Vandœuvre-lès-Nancy", 8)


def test_the_price_chart_resolves_a_whole_name_a_code_and_every_homonym(world):
    assert price_history.resolve("Vandoeuvre") == []
    assert [t["code_commune"] for t in price_history.resolve("54547")] == ["54547"]
    assert sorted(t["code_commune"] for t in price_history.resolve("oeuilly")) == [
        "02565", "51410"]
    # A % is a character of the name, not a wildcard.
    assert price_history.resolve("%") == [] and price_history.resolve("Nanc_") == []


LYON = ("('2024-06-01', 2024, 'Vente', 250000, '{code}', '{name}', 'RUE L', '{n}', "
        "'Appartement', 50, NULL, 4.83, 45.77, 5000)")


def _add_sales(db, *towns: tuple[str, str]) -> None:
    con = duckdb.connect(str(db))
    for n, (code, name) in enumerate(towns):
        # Test constants only.
        con.execute(f"INSERT INTO dvf ({DVF_COLUMNS}) VALUES "  # nosec B608
                    + LYON.format(code=code, name=name.replace("'", "''"), n=n))
    con.close()
    duck.close()


def test_a_city_names_its_arrondissements_only_when_asked(world):
    _add_sales(world, ("69382", "Lyon 2e Arrondissement"), ("69381", "Lyon 1er Arrondissement"),
               # One commune under two spellings of its name: one code, once.
               ("69381", "LYON 1ER ARRONDISSEMENT"), ("69381", "Lyon 1 Arrondissement"))
    assert duck.commune_codes("Lyon", parent=True) == ["69381", "69382"]
    assert duck.commune_codes("lyon") == duck.commune_codes("lyon", parent=False) == []
    assert duck.dvf_named("Lyon") == ("FALSE", [])
    assert duck.dvf_named("Lyon", parent=True) == ("code_commune IN (?, ?)", ["69381", "69382"])
    assert duck.commune_codes("Lyon 2e Arrondissement") == ["69382"]
    assert duck.commune_codes("lyon 1er arrondissement") == ["69381"]
    # An arrondissement keeps its own name beside its city's.
    assert duck.commune_codes("Lyon 2e Arrondissement", parent=True) == ["69382"]
    assert duck.commune_codes("lyon 1 arrondissement", parent=True) == ["69381"]
    # A town without arrondissements is itself either way; homonyms come in order.
    assert duck.commune_codes("OEUILLY") == duck.commune_codes("Œuilly", parent=True) == [
        "02565", "51410"]
    assert duck.commune_codes("Vandoeuvre") == duck.commune_codes(None) == []
    assert [t["code_commune"] for t in price_history.resolve("Lyon")] == ["69381", "69382"]
    assert price_history.resolve("Lyon 2e Arrondissement")[0]["code_commune"] == "69382"


def test_the_sales_of_a_name_are_asked_by_the_codes_it_stands_for(world):
    assert duck.dvf_named("Vandoeuvre les Nancy") == ("code_commune IN (?)", ["54547"])
    assert duck.dvf_named("oeuilly") == ("code_commune IN (?, ?)", ["02565", "51410"])
    # No such name: a clause that reads no sale, and still reads the file.
    clause, codes = duck.dvf_named("Atlantide")
    assert codes == [] and duck.query(f"SELECT count(*) AS n FROM dvf WHERE {clause}") == [{"n": 0}]


def test_the_names_of_a_file_are_read_once(world, monkeypatch):
    reads: list[object] = []
    cursors: list[str] = []
    read, reader = duck._read_names, duck.reader
    monkeypatch.setattr(duck, "_read_names", lambda con: reads.append(con) or read(con))
    monkeypatch.setattr(duck, "reader", lambda path: cursors.append(path) or reader(path))
    assert duck.query("SELECT count(*) AS n FROM dvf") == [{"n": 29}]
    for typed in ("Nancy", "Oeuilly", "Atlantide", "Nancy"):
        duck.commune_codes(typed)
        duck.commune_codes(typed, parent=True)
    assert duck.commune_codes("nancy") == ["54395"] and len(reads) == 1
    # Names already known take no read: nothing to wait for.
    assert cursors == [str(world)]


def test_two_threads_asking_at_once_read_the_names_once(world, monkeypatch):
    import threading

    reads: list[object] = []
    read = duck._read_names
    started, go = threading.Event(), threading.Event()

    def slow(con):
        reads.append(con)
        started.set()
        assert go.wait(10)
        return read(con)

    monkeypatch.setattr(duck, "_read_names", slow)
    found: list[list[str]] = []
    threads = [threading.Thread(target=lambda: found.append(duck.commune_codes("nancy")))
               for _ in range(2)]
    threads[0].start()
    assert started.wait(10)
    threads[1].start()          # arrives while the first one is still reading
    threads[1].join(0.2)
    assert threads[1].is_alive() and len(reads) == 1
    go.set()
    for t in threads:
        t.join(10)
    assert found == [["54395"], ["54395"]] and len(reads) == 1


async def test_a_replaced_dvf_file_brings_its_own_communes(world, tmp_path):
    """`arpent-init` swaps a new file in (bootstrap._swap): the commune it adds
    is found, the one it no longer holds is not."""
    import os

    assert len(await opendata.dvf_search(nom_commune="Nancy")) == 6
    assert await opendata.dvf_search(nom_commune="Schoeneck") == []
    assert yields._commune_sales(None, "nancy", "apartment")["n_sales"] == 6

    fresh = tmp_path / "fresh.duckdb"
    con = duckdb.connect(str(fresh))
    con.execute(DVF_DDL)
    con.execute("ALTER TABLE dvf ADD COLUMN code_postal VARCHAR")
    con.execute("ALTER TABLE dvf ADD COLUMN nombre_pieces_principales INTEGER")
    con.close()
    _add_sales(fresh, ("57638", "Schœneck"), ("57638", "Schœneck"))
    os.replace(fresh, world)

    assert await opendata.dvf_search(nom_commune="Nancy") == []
    assert [s.commune for s in await opendata.dvf_search(nom_commune="Schoeneck")] == [
        "Schœneck"] * 2
    assert duck.commune_codes("SCHŒNECK") == ["57638"] and duck.commune_codes("nancy") == []
    assert yields._commune_sales(None, "nancy", "apartment")["n_sales"] == 0
    assert yields._commune_sales(None, "Schoeneck", "apartment")["n_sales"] == 2
    assert [t["code_commune"] for t in price_history.resolve("schoeneck")] == ["57638"]


def test_the_names_of_a_file_swapped_under_the_shared_connection_are_those_of_the_new_one(
        world, tmp_path):
    """The names are the first thing asked after a swap, while the process still
    holds the replaced file: a connection of their own would be handed that one
    (DuckDB keeps one instance per path)."""
    import os
    import shutil

    assert duck.commune_codes("Schoeneck") == []
    assert duck.query("SELECT count(*) AS n FROM dvf") == [{"n": 29}]  # held open from here
    fresh = tmp_path / "fresh.duckdb"
    shutil.copyfile(world, fresh)
    con = duckdb.connect(str(fresh))
    # Test constants only.
    con.execute(f"INSERT INTO dvf ({DVF_COLUMNS}) VALUES "  # nosec B608
                + LYON.format(code="57638", name="Schœneck", n=0))
    con.close()
    os.replace(fresh, world)

    assert duck.commune_codes("Schoeneck") == ["57638"]
    assert duck.query("SELECT count(*) AS n FROM dvf") == [{"n": 30}]


async def test_each_reader_asks_the_names_of_its_own_file(world, tmp_path, monkeypatch):
    """`dvf_search` reads `opendata.DVF_DB_PATH`, the map `duck.DVF_DB_PATH`."""
    other = tmp_path / "other.duckdb"
    con = duckdb.connect(str(other))
    con.execute(DVF_DDL)
    con.execute("ALTER TABLE dvf ADD COLUMN code_postal VARCHAR")
    con.execute("ALTER TABLE dvf ADD COLUMN nombre_pieces_principales INTEGER")
    con.close()
    _add_sales(other, ("57638", "Schœneck"))
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(other))
    assert len(await opendata.dvf_search(nom_commune="Schoeneck")) == 1
    assert await opendata.dvf_search(nom_commune="Nancy") == []
    assert duck.commune_codes("nancy") == ["54395"]                  # this module's file
    assert duck.commune_codes("nancy", path=str(other)) == []
    assert duck.dvf_named("Schoeneck", path=str(other)) == ("code_commune IN (?)", ["57638"])


async def test_without_a_dvf_file_no_name_is_known_and_the_read_says_why(tmp_path, monkeypatch):
    absent = str(tmp_path / "absent.duckdb")
    assert duck.commune_codes("Nancy", path=absent) == []
    assert duck.commune_codes("Paris", parent=True, path=absent) == []
    monkeypatch.setattr(opendata, "DVF_DB_PATH", absent)
    with pytest.raises(RuntimeError, match="DVF DuckDB file not found"):
        await opendata.dvf_search(nom_commune="Nancy")


# -------------------------------------------- the legacy map's search box

@pytest.mark.parametrize("typed", ["vandoeuvre", "Vandœuvre", "VANDOEUVRE LES", "vandœuvre-lès",
                                   "oeuvre les nancy", "  vandoeuvre  "])
def test_the_map_search_finds_a_commune_whatever_the_keyboard(world, typed):
    town, = data.communes(typed)
    assert (town["commune"], town["code_commune"], town["sales"]) == (
        "Vandœuvre-lès-Nancy", "54547", 8)
    assert town["south"] <= town["lat"] <= town["north"]
    assert town["west"] <= town["lng"] <= town["east"]


def test_the_map_search_lists_every_commune_of_a_name_and_needs_two_letters(world):
    assert sorted(t["code_commune"] for t in data.communes("oeuil")) == ["02565", "51410"]
    assert [t["commune"] for t in data.communes("l'hay")] == ["L'Haÿ-les-Roses"]
    assert [t["commune"] for t in data.communes("l’haÿ les")] == ["L'Haÿ-les-Roses"]
    # One letter, with or without what the key drops around it.
    for short in ("", "n", " n ", "l'", "-", "--", None):
        assert data.communes(short) == []
    # A % or a _ is a character, not a wildcard.
    assert data.communes("%%") == [] and data.communes("nanc_") == []


def test_the_map_search_puts_volume_first_with_a_bonus_for_the_start_of_the_name(world):
    # « nancy » : in Nancy (6 sales, starts with it: × 5) and in Vandœuvre-lès-Nancy (8).
    assert [t["code_commune"] for t in data.communes("nancy")] == ["54395", "54547"]
    # « an » starts neither name: volume alone.
    assert [t["code_commune"] for t in data.communes("an")][:2] == ["54547", "54395"]
    assert [t["code_commune"] for t in data.communes("nancy", limit=1)] == ["54395"]


def test_the_map_search_adds_the_cells_of_a_commune_up(world):
    """A commune spreads over several cells: its sales are summed, its box is
    theirs, its point is their mean weighted by sales."""
    cells = duck.query("SELECT n, lat, lng FROM dvf_h3 WHERE res = 8 AND code_commune = '54547'")
    assert len(cells) > 1
    town, = data.communes("vandoeuvre")
    total = sum(c["n"] for c in cells)
    assert town["sales"] == total == 8
    assert town["lat"] == pytest.approx(sum(c["n"] * c["lat"] for c in cells) / total)
    assert town["lng"] == pytest.approx(sum(c["n"] * c["lng"] for c in cells) / total)
    assert (town["south"], town["north"]) == (min(c["lat"] for c in cells),
                                              max(c["lat"] for c in cells))
    assert (town["west"], town["east"]) == (min(c["lng"] for c in cells),
                                            max(c["lng"] for c in cells))


# ------------------------------------------------ the cars of a town (explorer)

BBOX = (LNG - 1.0, LAT - 1.0, LNG + 1.0, LAT + 1.0)


def _car(lid: str, city: str | None) -> tuple:
    now = int(time.time())
    return (lid, "leboncoin", "car", "Citroën", "C3", 2016, 120_000, "Essence", "Manuelle",
            "citadine", 6000.0, "particulier", "Citroën C3", f"https://example.test/{lid}",
            LAT, LNG, "54500", city, "54", None, now - 86400 * 5, now, "")


# leboncoin files a car under its town, postcode and often neighbourhood.
CARS = [
    _car("oe", "Vandœuvre-lès-Nancy 54500"),
    _car("kb", "Vandoeuvre les Nancy"),
    _car("hay", "L'Haÿ-les-Roses 94240 Centre"),
    _car("nancy", "Nancy 54000"),
    _car("nowhere", None),
]


@pytest.fixture
def cars(world, cars_on):
    from .test_web import CAR_COLUMNS

    conn = sqlite3.connect(duck.LISTINGS_DB)
    conn.executemany(f"INSERT INTO listings ({CAR_COLUMNS}) VALUES ({','.join('?' * 23)})", CARS)
    conn.commit()
    conn.close()


def _cars_of(town: str) -> set[str]:
    out = data.listings(BBOX, "car", scored=False, filters={"city": town})
    return {x["id"] for x in out["listings"]}


@pytest.mark.parametrize("typed", [
    "Vandœuvre-lès-Nancy", "Vandoeuvre-lès-Nancy", "vandoeuvre les nancy", "VANDŒUVRE LES NANCY",
    "Vandœuvre\u00a0lès\u2011Nancy",
])
def test_the_cars_of_a_town_whatever_the_keyboard(cars, typed):
    assert _cars_of(typed) == {"oe", "kb"}


def test_the_cars_of_a_town_are_read_inside_the_label_of_the_site(cars):
    """Unlike a flat, a car is looked for by a piece of its town's name, as it
    was: the label carries the postcode, and no INSEE code stands for it."""
    assert _cars_of("l hay les roses") == {"hay"}
    assert _cars_of("L’Haÿ") == {"hay"}
    assert _cars_of("nancy") == {"oe", "kb", "nancy"}
    assert _cars_of("Nancy 54000") == {"nancy"}
    assert _cars_of("Metz") == set()


def test_the_town_of_a_car_narrows_the_other_filters_without_replacing_them(cars):
    def found(**filters) -> set[str]:
        out = data.listings(BBOX, "car", scored=False, filters=filters)
        return {x["id"] for x in out["listings"]}

    assert found(city="nancy", price_min=6000) == {"oe", "kb", "nancy"}
    assert found(city="nancy", price_min=6001) == set()


def test_a_town_that_names_nothing_has_no_car(cars):
    assert _cars_of("-") == set()
    assert len(data.listings(BBOX, "car", scored=False)["listings"]) == len(CARS)


# ------------------------------------- an ad under the label of its site

def _lbc_rental(list_id: int, label: str | None = None, **location):
    """A flat to let as leboncoin's search sends it (tests/fixtures.py: its
    town is « Nantes 44000 », `city_label`), read by the real parser."""
    ad = copy.deepcopy(AD_FULL)
    ad.update(list_id=list_id, category_id="10", category_name="Locations",
              subject="Appartement T2 50 m²", price=[650], price_cents=[65000],
              url=f"https://www.leboncoin.fr/ad/locations/{list_id}")
    ad["attributes"] = [
        {"key": "real_estate_type", "key_label": "Type de bien", "value": "2",
         "value_label": "Appartement"},
        {"key": "square", "key_label": "Surface habitable", "value": "50", "value_label": "50 m²"},
        {"key": "rooms", "key_label": "Pièces", "value": "2", "value_label": "2"},
    ]
    if label is not None:
        ad["location"]["city_label"] = label
    ad["location"].update(location)
    return listing_from_ad(ad)


NANTES = {"100", "101", "102", "103", "200", "201"}
NANTES_BBOX = (-2.6, 46.7, -0.5, 47.7)


@pytest.fixture
def labelled(world, monkeypatch):
    """Rentals of Nantes and Nancy, written by the store as the indexer files
    them: `listings.city` is the label of the site, whatever it carries."""
    nantes = [_lbc_rental(100 + i) for i in range(4)]
    nantes += [_lbc_rental(200, "Nantes 44300 Doulon", zipcode="44300"),
               _lbc_rental(201, "Nantes 44000 Centre-ville")]
    # DVF has no sale in Nantes here: its ads get no INSEE code.
    store.upsert_listings(((ad, _extra(ad, "for_rent", "44")) for ad in nantes),
                          path=duck.LISTINGS_DB)
    # Nancy is known to DVF, but these were written on a machine without the
    # file (insee.resolver() is then None): no code either.
    monkeypatch.setattr(insee, "resolver", lambda: None)
    nancy = [_lbc_rental(300 + i, "Nancy 54000 Centre", zipcode="54000", lat=LAT, lng=LNG)
             for i in range(3)]
    store.upsert_listings(((ad, _extra(ad, "for_rent", "54")) for ad in nancy),
                          path=duck.LISTINGS_DB)
    conn = sqlite3.connect(duck.LISTINGS_DB)
    stored = conn.execute("SELECT DISTINCT city, insee_code FROM listings WHERE id IN "
                          "('100', '200', '300') ORDER BY city").fetchall()
    conn.close()
    # Nothing between the parser and the file cleans the label.
    assert stored == [("Nancy 54000 Centre", None), ("Nantes 44000", None),
                      ("Nantes 44300 Doulon", None)]


def _rentals_of(town: str) -> set[str]:
    out = data.listings(NANTES_BBOX, "for_rent", scored=False, filters={"city": town})
    return {x["id"] for x in out["listings"]}


@pytest.mark.parametrize("typed", ["Nantes", "nantes", "NANTES", "Nantes 44000", "nantes 44300"])
def test_the_explorer_finds_the_ads_of_a_town_under_the_label_of_their_site(labelled, typed):
    assert _rentals_of(typed) == NANTES


def test_the_explorer_still_asks_for_the_whole_name_of_the_town(labelled):
    assert _rentals_of("Nant") == _rentals_of("Nantes-sur-Loire") == _rentals_of("-") == set()
    box = (LNG - 1.0, LAT - 1.0, LNG + 1.0, LAT + 1.0)
    nancy = data.listings(box, "for_rent", scored=False, filters={"city": "nancy"})
    assert {x["id"] for x in nancy["listings"]} == {"nancy-0", "nancy-1", "300", "301", "302"}


def test_the_coverage_of_a_town_counts_the_ads_the_explorer_lists(labelled):
    """`coverage.by_name` reads the town as the explorer's filter does."""
    town = coverage.by_name("nantes")
    # B608: `town.where` is a fixed fragment, its values are bound.
    found = duck.query(f"SELECT id FROM lbc.listings WHERE {town.where}", town.params)  # nosec B608
    assert {r["id"] for r in found} == NANTES


# The commune of an ad read by the tools: yields, rents around, map, parser.

def _publish(department: str, *ads) -> None:
    store.upsert_listings(((ad, _extra(ad, "for_rent", department)) for ad in ads),
                          path=duck.LISTINGS_DB)


@pytest.mark.parametrize("typed", ["Nantes", "NANTES", "Nantes 44000"])
def test_the_yield_of_a_town_counts_the_ads_under_the_label_of_their_site(labelled, typed):
    y = yields.commune_yield(city=typed, with_cells=False)
    assert (y["rents"]["n"], y["rents"]["median_rent"], y["commune"]) == (6, 650, "Nantes")


def test_the_yield_of_a_city_counts_the_ads_filed_by_arrondissement(labelled):
    _publish("75", _lbc_rental(400, "Paris 15e Arrondissement 75015"),
             _lbc_rental(401, "Paris 75011"))
    assert yields.commune_yield(city="Paris", with_cells=False)["rents"]["n"] == 2
    assert yields.commune_yield(city="Paris 15e Arrondissement",
                                with_cells=False)["rents"]["n"] == 1


def test_the_yield_by_code_counts_the_labelled_ads_that_carry_no_code(labelled):
    y = yields.commune_yield(insee="54395", with_cells=False)
    # nancy-0 and nancy-1 carry the code, 300 to 302 only « Nancy 54000 Centre ».
    assert (y["rents"]["n"], y["commune"]) == (5, "Nancy")


@pytest.mark.parametrize("typed", ["Nancy", "Nancy 54000", "nancy 54000 Centre"])
def test_the_sales_of_a_town_are_found_when_its_name_is_a_label(labelled, typed, monkeypatch):
    found = yields.commune_yield(city=typed, with_cells=False)
    assert (found["insee"], found["commune"], found["sales"]["n_sales"]) == ("54395", "Nancy", 6)
    # Without the reference nor an ad with a code, DVF itself is asked for the town.
    monkeypatch.setattr(yields, "_insee_of", lambda city: None)
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("UPDATE listings SET insee_code = NULL")
    duck.close()
    found = yields.commune_yield(city=typed, with_cells=False)
    # No ad is of that town without a tail: its name is what the ads or the caller write.
    assert (found["insee"], found["commune"]) == (None, "Nancy")
    assert (found["sales"]["n_sales"], found["sales"]["sale_ppsqm"]) == (6, 3000.0)


def test_the_sales_are_asked_by_the_typed_name_when_the_ads_shorten_it(world, monkeypatch):
    """DVF writes « Saint », an ad « St » : the ads count, the sales are still found."""
    _add_sales(world, ("68297", "Saint-Louis"))
    _publish("68", _lbc_rental(400, "St-Louis 68300", zipcode="68300", department_id="68"))
    monkeypatch.setattr(yields, "_insee_of", lambda city: None)
    y = yields.commune_yield(city="Saint-Louis", with_cells=False)
    assert (y["rents"]["n"], y["commune"], y["sales"]["n_sales"]) == (1, "Saint-Louis", 1)
    # By its code no name is asked: the commune is the town as the ads write it.
    y = yields.commune_yield(insee="68297", with_cells=False)
    assert (y["rents"]["n"], y["commune"]) == (1, "St-Louis")


def test_the_commune_of_a_code_dvf_does_not_name_is_the_town_of_its_ads(world):
    _publish("75", _lbc_rental(400, "Paris 75011"))
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("UPDATE listings SET insee_code = '75056' WHERE id = '400'")
    assert yields.commune_yield(insee="75056", with_cells=False)["commune"] == "Paris"
    assert yields.commune_yield(insee="99999", with_cells=False)["commune"] is None


@pytest.mark.parametrize("label,name", [
    ("Nantes 44000 Centre-ville", "Nantes"), ("Lyon Cedex 03", "Lyon"),
    ("St-Étienne", "St-Étienne"), ("L'Haÿ-les-Roses\u00a094240", "L'Haÿ-les-Roses"),
    (None, ""),
    # Whatever stands between the name and what town_key drops after it.
    ("Nantes-44000", "Nantes"), ("Nantes - 44000 - Centre", "Nantes"),
    ("Nantes\u201144000", "Nantes"), ("Nantes\u201044000", "Nantes"),
    ("Nantes'44000", "Nantes"), ("Nantes’44000", "Nantes"), ("Nantes\t44000", "Nantes"),
    ("Lyon-Cedex-03", "Lyon"), ("Lyon Cédex", "Lyon"), ("St-Louis-68300", "St-Louis"),
    # Nothing to drop: only what surrounds the name goes.
    ("Nantes -", "Nantes"), ("- Nantes", "Nantes"), ("-", ""), ("44000", "44000"),
    ("Saint Cedex", "Saint"), ("Villeneuve-d'Ascq", "Villeneuve-d'Ascq"),
])
def test_the_town_of_a_label_is_shown_as_the_site_spells_it(label, name):
    assert duck.town_name(label) == name


@settings(max_examples=examples(400))
@given(label=_LABELS | st.text(max_size=30))
def test_the_name_shown_for_a_label_is_of_the_same_town(label):
    """What is shown is looked up again: in a filter, a reference, a search."""
    shown = duck.town_name(label)
    assert duck.town_key(shown) == duck.town_key(label)
    assert duck.town_name(shown) == shown


# A name typed with what a site writes after it, as an ad's page shows it.
@pytest.mark.parametrize("typed", ["Nancy 54000", "Nancy-54000", "nancy 54000 Centre", "Nancy Cedex"])
def test_the_rent_and_the_property_tax_of_a_town_typed_as_a_label(world, typed):
    assert [c["insee"] for c in rents.resolve(typed)] == ["54395"]
    assert [c["insee"] for c in property_tax.resolve(typed)] == ["54395"]
    assert rents.estimate(city=typed, property_type="apartment", surface=50)["insee"] == "54395"
    assert property_tax.estimate(city=typed, surface=60)["insee"] == "54395"


async def test_the_tools_find_the_commune_typed_with_its_postcode(world):
    from arpent import server

    assert (await server.rent_estimate(city="Nancy 54000", surface=50))["insee"] == "54395"
    assert (await server.property_tax_estimate(city="Nancy 54000", surface=60))["insee"] == "54395"


def test_a_label_of_a_city_of_arrondissements_names_the_city(world):
    assert [c["insee"] for c in rents.resolve("Paris 75011")] == ["75056"]
    assert [c["insee"] for c in property_tax.resolve("Lyon 69003 Part-Dieu")] == ["69123"]


def test_a_typed_label_gets_the_code_of_its_town_without_any_ad(world):
    y = yields.commune_yield(city="L'Haÿ-les-Roses 94240 Centre", with_cells=False)
    assert (y["insee"], y["rents"]["n"], y["sales"]["n_sales"]) == ("94038", 0, 5)


def _ad(lid: str) -> dict:
    row, = duck.query("SELECT * FROM lbc.listings WHERE id = ?", (lid,))
    return {**row, "furnished": None}


@pytest.mark.parametrize("ad", ["100", "200", "201"])
def test_the_rents_around_an_ad_count_its_whole_town(labelled, ad):
    summaries = {s["scope"]: s for s in rent_market.around(_ad(ad))["summaries"]}
    assert summaries["commune"]["n"] == 5          # the town's six, but the ad itself


def test_the_reference_rent_of_an_ad_is_found_under_the_label_of_its_site(labelled):
    found = rent_market.around(_ad("300"))["reference"]
    assert (found["commune"], found["rent"]) == ("Nancy", 600)


@pytest.mark.parametrize("typed", ["Nantes", "nantes 44300"])
def test_the_map_centres_on_a_town_known_by_its_ads_alone(labelled, typed):
    spot = map_communes.place(typed)
    # B608: test constants only.
    want = duck.query("SELECT min(lng) AS w, min(lat) AS s, max(lng) AS e, max(lat) AS n "
                      "FROM lbc.listings WHERE department = '44'")[0]
    assert spot["name"] == typed
    assert spot["bbox"] == [want["w"], want["s"], want["e"], want["n"]]


def test_the_map_centres_on_a_city_whose_ads_name_an_arrondissement(labelled):
    _publish("75", _lbc_rental(400, "Paris 15e Arrondissement 75015", lat=48.84, lng=2.29))
    assert map_communes.place("Paris")["bbox"] == [2.29, 48.84, 2.29, 48.84]
    assert map_communes.place("Atlantide") is None


def test_the_parser_names_a_town_that_only_its_ads_know(labelled):
    for text in ("appartement à louer à nantes", "studio Nantes"):
        assert query_parse.parse(text)["filters"]["city"] == "Nantes"
    assert query_parse.dvf_commune_lookup("NANTES") == "Nantes"
    # DVF's spelling still wins where DVF knows the commune.
    assert query_parse.dvf_commune_lookup("nancy") == "Nancy"
    assert query_parse.dvf_commune_lookup("vandoeuvre les nancy") == "Vandœuvre-lès-Nancy"


@pytest.mark.parametrize("label,typed,spelled", [
    ("Saint-Louis 68300 Bourgfelden", "saint louis", "Saint-Louis"),
    ("Saint-Louis Cedex 2", "saint louis", "Saint-Louis"),
    ("St-Louis", "st louis", "St-Louis"),
    ("Mulhouse\u00a068100", "mulhouse", "Mulhouse"),
    ("Paris 15e Arrondissement 75015", "paris", "Paris"),
])
def test_the_parser_spells_a_town_as_its_ads_do_without_their_tail(
        labelled, label, typed, spelled):
    _publish("68", _lbc_rental(400, label))
    assert query_parse.dvf_commune_lookup(typed) == spelled
    assert query_parse.parse(f"maison {typed}")["filters"]["city"] == spelled


# The labels of the cache are kept for the process: whoever writes is seen.

def _matched(town: str) -> set[str]:
    named, params = duck.town_match(town)
    # B608: `named` is a fixed fragment, its values are bound.
    return {r["id"] for r in duck.query(f"SELECT id FROM lbc.listings WHERE {named}",  # nosec B608
                                        tuple(params))}


def test_an_ad_indexed_under_a_new_label_is_found_at_once(labelled):
    assert _matched("Nantes") == NANTES
    _publish("44", _lbc_rental(400, "Nantes 44100 Chantenay"),
             _lbc_rental(401, "Rezé 44400"))
    assert _matched("Nantes") == NANTES | {"400"}
    assert _matched("reze") == {"401"}
    assert query_parse.dvf_commune_lookup("reze") == "Rezé"


def test_a_label_rewritten_by_another_program_is_read_again(labelled):
    assert _matched("Rezé") == set()
    other = sqlite3.connect(duck.LISTINGS_DB)
    other.execute("UPDATE listings SET city = 'Rezé 44400' WHERE id = '100'")
    other.commit()
    other.close()
    assert (_matched("Rezé"), _matched("Nantes")) == ({"100"}, NANTES - {"100"})


def test_a_label_is_keyed_once_however_often_the_cache_changes(labelled, monkeypatch):
    keyed: list = []
    read = duck._label_keys

    def spy(labels):
        keyed.append(sorted(labels))
        return read(labels)

    duck.town_labels()
    monkeypatch.setattr(duck, "_label_keys", spy)
    for _ in range(3):
        assert _matched("Nantes") == NANTES
    assert keyed == []
    # A commit with no new label: the labels are read again, none is keyed.
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("UPDATE listings SET price = price + 1")
    assert _matched("Nantes") == NANTES and keyed == []
    _publish("44", _lbc_rental(400, "Rezé 44400"))
    assert _matched("Reze") == {"400"} and keyed == [["Rezé 44400"]]
    # A label no ad holds any more is forgotten.
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("DELETE FROM listings WHERE id = '400'")
    assert "Rezé 44400" not in duck.town_labels()


def test_another_cache_file_has_its_own_labels(labelled, tmp_path, monkeypatch):
    def cache(path, lid, label):
        ad = _lbc_rental(lid, label)
        store.upsert_listings([(ad, _extra(ad, "for_rent", "44"))], path=path)
        return path

    assert _matched("Nantes") == NANTES
    # A name a URI has to escape.
    other = cache(tmp_path / "other cache? #1 %20.db", 500, "Rezé 44400")
    monkeypatch.setattr(duck, "LISTINGS_DB", other)
    duck.close()
    assert _matched("Reze") == {"500"} and set(duck.town_labels()) == {"Rezé 44400"}
    # A file swapped in under the same name, as a restored backup is: its ads
    # are read, without opening DuckDB again.
    cache(tmp_path / "newer.db", 501, "Orvault 44700").replace(other)
    assert _matched("Orvault") == {"501"} and set(duck.town_labels()) == {"Orvault 44700"}


# DuckDB reads the cache with a second copy of SQLite, and closing a file there
# drops the locks this process holds on it: another program (the worker, the MCP
# server) then takes itself for alone and removes the write-ahead log. A Python
# connection kept open here kept using that log, and the store's next write
# failed. In a process of its own, with the real scanner, as the site runs.
_AFTER_A_READ_OF_THE_TOWNS = """
import os, subprocess, sys
import duckdb, pytest
from tests import h3_shim
duckdb.connect(os.environ["DVF_DB_PATH"]).close()
h3_shim.install(pytest.MonkeyPatch())
from arpent import duck
from tests.test_commune_names import _lbc_rental, _publish

def found():
    named, params = duck.town_match("Nantes")
    return len(duck.query(f"SELECT id FROM lbc.listings WHERE {named}", tuple(params)))

# The other program: it opens the cache, reads and closes it.
other = ("import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); "
         "print(c.execute('SELECT count(*) FROM listings').fetchone()[0]); c.close()")
for n in range(1, 5):
    _publish("44", _lbc_rental(n, f"Nantes 4400{n}"))
    assert found() == n, (n, found())
    seen = subprocess.run([sys.executable, "-c", other, str(duck.LISTINGS_DB)],
                          capture_output=True, text=True, check=True).stdout
    assert int(seen) == n, (n, seen)
"""


def test_the_store_still_writes_after_the_towns_were_read(tmp_path):
    env = os.environ | {"ARPENT_CACHE_DB": str(tmp_path / "listings.db"),
                        "DVF_DB_PATH": str(tmp_path / "dvf.duckdb")}
    # A fixed script, run by this interpreter.
    ran = subprocess.run([sys.executable, "-c", _AFTER_A_READ_OF_THE_TOWNS],  # nosec B603
                         cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True,
                         timeout=120)
    assert ran.returncode == 0, ran.stderr[-2000:]


def _latin(key: str) -> bool:
    """Whether a key reads in Latin letters, figures and signs (below U+0250)."""
    return all(ord(c) < 0x250 for c in key)


def _sql_and_python_differ(names: list[str]) -> list[tuple[str, str, str]]:
    """The names read in Latin on either side that the two sides key apart."""
    rows = duckdb.execute(
        f"SELECT {commune_sql('commune')} FROM (SELECT unnest(?) AS commune)",  # nosec B608
        [names]).fetchall()
    return [(name.encode("unicode_escape").decode(), key, sql)
            for name, (sql,) in zip(names, rows, strict=True)
            if (key := commune_key(name)) != sql and (_latin(sql) or _latin(key))]


def test_no_character_of_unicode_is_latin_to_one_side_only():
    """`commune_key` and `commune_sql` are the same rule written twice: asked
    about every character there is, so that no list of blocks or of accents
    has to be trusted. The other scripts, which no French commune is written
    in, are left to each side.

    Every character this Python knows, that is: DuckDB carries its own Unicode
    tables, and drops a mark that an older Python (3.11 has Unicode 14) still
    counts as unassigned and so leaves alone. A surrogate is no character."""
    names = [f"a{chr(c)}b" for c in range(1, 0x110000)
             if unicodedata.category(chr(c)) not in ("Cn", "Cs")]
    differing = _sql_and_python_differ(names)
    assert differing == [], (len(differing), differing[:20])


# Where Unicode keeps what reads as Latin without being typed so: Latin itself,
# signs and ligatures, circled and squared forms, full width, the letters of
# formulas; and every mark, which either side may drop.
_LOOKALIKES = st.one_of(
    st.characters(min_codepoint=1, max_codepoint=0x24F),
    st.characters(categories=["Mn", "Mc", "Me"]),
    *(st.characters(min_codepoint=low, max_codepoint=high, exclude_categories=["Cs"])
      for low, high in ((0x1D00, 0x24FF), (0x3250, 0x33FF), (0xA700, 0xA7FF), (0xFB00, 0xFFEF),
                        (0x1D400, 0x1D7FF), (0x1F100, 0x1F1FF), (0x1FBF0, 0x1FBF9))),
).filter(lambda c: _latin(commune_key(f"a{c}b")))


@settings(max_examples=examples(100), deadline=None)
@given(name=st.lists(st.one_of(_LOOKALIKES, st.sampled_from(["st", " ", "-", "oe", "é"])),
                     max_size=12).map("".join))
def test_python_and_sql_give_any_lookalike_name_the_same_key(name):
    assert _sql_and_python_differ([name]) == []


def test_the_table_of_spellings_is_what_fold_makes_of_each_character():
    """Built at import, so called here: DuckDB's side of `commune_key`."""
    table = duck._spelled_out()
    assert (table["ﬁ"], table["²"], table["Ｎ"], table["½"]) == ("fi", "2", "N", "1\u20442")
    # An accented letter is left to `strip_accents`, as is a plain one.
    assert not {"é", "É", "a", "œ"} & set(table)
    for block in duck._COMPATIBILITY_BLOCKS:
        for char in map(chr, block):
            assert fold(f"a{table.get(char, char)}b") == fold(f"a{char}b"), hex(ord(char))


def test_one_connection_reads_the_labels_of_the_process(labelled, monkeypatch):
    """Loading the scanner costs hundreds of milliseconds: once is enough."""
    monkeypatch.setattr(duck, "_private", None)
    assert _matched("Nantes") == NANTES
    first = duck._private
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("UPDATE listings SET city = 'Rezé 44400' WHERE id = '100'")
    assert _matched("Reze") == {"100"} and duck._private is first is not None


def test_the_towns_are_read_on_duckdbs_side_of_the_file(labelled):
    """The scanner reads them: never while `sqlite3` has listings.db open
    (dblock.py). A thread inside that side is refused rather than left to die."""
    with dblock.using(dblock.PYTHON), pytest.raises(RuntimeError, match="both SQLite libraries"):
        duck.town_labels()
    assert _matched("Nantes") == NANTES


def _aged(path, seconds: int = 60) -> None:
    """Last written `seconds` ago."""
    then = time.time_ns() - seconds * 10**9
    os.utime(path, ns=(then, then))


@pytest.fixture
def stamped(tmp_path, monkeypatch):
    """A cache file and its log as `stat` sees them: nothing opens them."""
    db, wal = tmp_path / "listings.db", tmp_path / "listings.db-wal"
    db.write_bytes(b"db")
    _aged(db)
    monkeypatch.setattr(duck, "LISTINGS_DB", db)
    return db, wal


def test_the_stamp_of_the_cache_changes_with_the_file_and_with_its_log(stamped):
    db, wal = stamped
    seen = [duck._listings_stamp()]

    def changed() -> bool:
        seen.append(duck._listings_stamp())
        return seen[-1][0] != seen[-2][0]

    assert not changed()
    # An empty log holds no write: every reader creates one and removes it.
    wal.touch()
    assert not changed()
    wal.write_bytes(b"frame")
    _aged(wal, 50)
    assert changed()
    # Written over in place, as a log restarted after a checkpoint is.
    _aged(wal, 40)
    assert changed()
    then = wal.stat().st_mtime_ns
    wal.write_bytes(b"frames!")
    os.utime(wal, ns=(then, then))
    assert changed()
    other = wal.with_name("other-wal")
    other.write_bytes(b"frames?")
    os.utime(other, ns=(then, then))
    other.replace(wal)
    assert changed()
    # The file is still watched once it has a log.
    _aged(db, 45)
    assert changed()
    wal.unlink()
    assert changed()
    # The file itself: its date, its size, then another file under its name.
    _aged(db, 30)
    assert changed()
    then = db.stat().st_mtime_ns
    db.write_bytes(b"longer")
    os.utime(db, ns=(then, then))
    assert changed()
    other = db.with_name("other.db")
    other.write_bytes(b"others")
    os.utime(other, ns=(then, then))
    other.replace(db)
    assert changed()
    db.unlink()
    assert duck._listings_stamp() is None


def test_the_cache_was_last_written_when_its_file_or_its_log_was(stamped):
    db, wal = stamped
    assert duck._listings_stamp()[1] == db.stat().st_mtime_ns
    wal.write_bytes(b"frame")
    _aged(wal, 10)
    assert duck._listings_stamp()[1] == wal.stat().st_mtime_ns
    _aged(wal, 90)
    assert duck._listings_stamp()[1] == db.stat().st_mtime_ns


def test_the_labels_are_read_again_only_once_the_file_may_have_changed(stamped, monkeypatch):
    db, _ = stamped
    reads: list[int] = []
    monkeypatch.setattr(duck, "_stored_labels", lambda: reads.append(1) or ["Nantes 44000"])
    written = db.stat().st_mtime_ns
    # Written too recently to tell a second write of the same tick: read each time.
    monkeypatch.setattr(duck.time, "time_ns", lambda: written + duck._SETTLED_NS - 1)
    for _ in range(3):
        assert set(duck.town_labels()) == {"Nantes 44000"}
    assert len(reads) == 3
    # Settled: read once more, then kept.
    monkeypatch.setattr(duck.time, "time_ns", lambda: written + duck._SETTLED_NS)
    for _ in range(3):
        assert set(duck.town_labels()) == {"Nantes 44000"}
    assert len(reads) == 4
    _aged(db, 30)
    monkeypatch.undo()
    monkeypatch.setattr(duck, "_stored_labels", lambda: reads.append(1) or [])
    monkeypatch.setattr(duck, "LISTINGS_DB", db)
    assert duck.town_labels() == {} and len(reads) == 5


def test_without_a_cache_file_no_label_is_known(tmp_path, monkeypatch):
    monkeypatch.setattr(duck, "LISTINGS_DB", tmp_path / "absent.db")
    assert duck.town_labels() == {}
    assert duck.town_match("Nantes") == ("FALSE", [])
    # Nor in a file the ads have not been written to yet.
    (tmp_path / "absent.db").touch()
    assert duck.town_labels() == {}


def test_the_labels_need_neither_the_dvf_file_nor_the_query_of_the_callers(labelled, monkeypatch):
    """`town_match` builds a fragment: whoever runs it may read another DVF file,
    none, or answer `query` in its place."""
    def refused(*args):
        raise AssertionError("the labels are the cache's alone")

    duck.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", "/nowhere/dvf.duckdb")
    monkeypatch.setattr(duck, "query", refused)
    monkeypatch.setattr(duck, "connect", refused)
    with sqlite3.connect(duck.LISTINGS_DB) as conn:
        conn.execute("UPDATE listings SET city = 'Rezé 44400' WHERE id = '100'")
    assert duck.town_match("Reze") == ("city IN (SELECT unnest(?))", [["Rezé 44400"]])
