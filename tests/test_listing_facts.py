"""`listing_facts`: the rents an ad writes, read with their passage — and the
check that keeps a lot said to come from the ad honest."""
from __future__ import annotations

import re

import pytest
from hypothesis import given, settings, strategies as st

from arpent import listing_facts as lf
from arpent.tools.cashflow import Lot

from .hypothesis_profiles import examples

MULHOUSE_TITLE = "Immeuble de rapport 3 appartements"
MULHOUSE = """Mulhouse – Immeuble de rapport de 3 appartements, vendu loué.
Au RDC : T2 de 45 m² loué 300 € HC.
Au 1er étage : T3 de 62 m² loué 410 € HC + 30 € de charges.
Au 2e étage : T3 de 65 m² libre, loyer estimé 625 € CC.
3 garages loués 50 € chacun.
Taxe foncière : 1 250 €. DPE : D.
Prix : 165 000 € FAI."""


def facts(desc, title=None, **kw):
    return lf.extract(title, desc, **kw)


def rents(f):
    return [(lot["kind"], lot["label"], lot["rent_monthly"], lot["charges_monthly"],
             lot["basis"]) for lot in f["lots"]]


def reasons(f):
    return [u["reason"] for u in f["unclear"]]


# ------------------------------------------------------------------ extract

def test_the_mulhouse_building_is_read_lot_by_lot():
    f = facts(MULHOUSE, MULHOUSE_TITLE)
    assert rents(f) == [
        ("logement", "T2 (RDC)", 300, None, "hc"),
        ("logement", "T3 (1er étage)", 410, 30, "hc"),
        ("garage", "garage 1/3", 50, None, None),
        ("garage", "garage 2/3", 50, None, None),
        ("garage", "garage 3/3", 50, None, None),
    ]
    assert all(lot["source"] == "annonce" for lot in f["lots"])
    assert f["lots"][0]["quote"] == "Au RDC : T2 de 45 m² loué 300 € HC."
    assert f["lots"][2]["quote"] == "3 garages loués 50 € chacun."
    assert f["units"] == {"value": 3, "quote": MULHOUSE_TITLE}
    assert f["property_tax_annual"] == {"amount": 1250, "quote": "Taxe foncière : 1 250 €."}
    assert f["rented"] == {"value": True,
                           "quote": "Immeuble de rapport de 3 appartements, vendu loué."}
    assert f["dpe"] == {"value": "D", "quote": "DPE : D.", "origin": "texte"}
    # The estimated rent of the vacant flat is not a rent in place: said, not taken.
    estimated, homes = f["unclear"]
    assert estimated == {"about": "T3 (2e étage)", "amount": 625, "reason": lf.POTENTIAL,
                         "quote": "Au 2e étage : T3 de 65 m² libre, loyer estimé 625 € CC."}
    assert homes["reason"].startswith("2 loyer(s) de logement lu(s) pour 3 logements")
    # Every quote is a passage of the ad, word for word.
    for lot in f["lots"]:
        assert lot["quote"] in MULHOUSE
    assert "Faits lus dans l'annonce" in f["summary"]


def test_a_list_under_a_header_with_cc_rents_and_their_charges():
    f = facts("Immeuble de rapport\nLoyers :\n- T2 : 300 € HC\n- T3 : 410 € HC\n"
              "- Studio : 390 euros cc dont 40 euros de charges\nTF : 1 250 €")
    assert rents(f) == [("logement", "T2", 300, None, "hc"), ("logement", "T3", 410, None, "hc"),
                        ("logement", "studio", 350, 40, "cc")]
    assert f["lots"][2]["amount"] == 390 and f["lots"][2]["quote"] == (
        "Studio : 390 euros cc dont 40 euros de charges")
    assert f["property_tax_annual"]["amount"] == 1250 and f["unclear"] == []


def test_an_annual_total_rent_is_a_total_not_a_lot():
    f = facts("Immeuble de 4 logements entièrement loué. Loyer annuel 16 020 € HC. "
              "Taxe foncière 2 100 €/an.")
    assert f["lots"] == []
    assert f["rent_total"] == {"monthly": 1335, "amount": 16020, "period": "an", "basis": "hc",
                               "quote": "Loyer annuel 16 020 € HC."}
    assert f["units"]["value"] == 4 and f["rented"]["value"] is True
    assert f["property_tax_annual"]["amount"] == 2100


def test_a_cc_rent_without_its_charges_has_no_rent_hors_charges():
    f = facts("Appartement T2 vendu loué 625 euros cc, locataire en place depuis 2019. "
              "DPE classe C.")
    assert rents(f) == [("logement", "T2", None, None, "cc")]
    assert f["lots"][0]["amount"] == 625
    assert reasons(f) == [lf.CC_UNKNOWN]
    assert f["dpe"]["value"] == "C"


def test_a_rent_neither_hc_nor_cc_is_flagged():
    f = facts("T3 loué 550 €/mois. Charges 600 €/an. 2e étage sans ascenseur.")
    assert rents(f) == [("logement", "T3", 550, None, None)]
    assert f["charges"] == {"amount": 600, "period": "an", "quote": "Charges 600 €/an."}
    assert reasons(f) == [lf.BASIS_UNKNOWN]


def test_garages_for_a_sum_are_read_as_the_total_and_flagged():
    f = facts("Maison avec 3 garages loués 150 €/mois. Revenus locatifs totaux : 1 200 €/mois.")
    assert rents(f) == [("garage", "3 garages", 150, None, None)]
    assert f["rent_total"]["monthly"] == 1200
    each, total = reasons(f)
    assert each.startswith("150 € pour les 3 ou chacun ?")
    assert total.startswith("la somme des loyers par lot (150 € par mois) ne fait pas le total")


def test_n_times_a_rent_is_one_lot_each():
    f = facts("Ensemble de 6 box loués 6 x 60 €. Charges de copropriété : 480 € par an.")
    assert [lot["label"] for lot in f["lots"]] == [f"box {n}/6" for n in range(1, 7)]
    assert {lot["rent_monthly"] for lot in f["lots"]} == {60}
    assert f["charges"]["amount"] == 480 and f["charges"]["period"] == "an"


def test_an_enumeration_gives_one_lot_per_rent_and_an_unpriced_garage():
    f = facts("Immeuble de 2 appartements loués 400 € HC et 450 € HC, 2 garages loués.")
    assert rents(f) == [("logement", "appartement", 400, None, "hc"),
                        ("logement", "appartement", 450, None, "hc")]
    assert f["unclear"] == [{"about": "2 garages", "reason": "dit loué, sans loyer chiffré "
                             "dans l'annonce", "quote": f["lots"][0]["quote"]}]


def test_rents_summed_in_the_ad_match_its_total():
    f = facts("Immeuble de 3 appartements. Loyers : 300 € + 410 € + 625 €. "
              "Total 1 335 € par mois.")
    assert [lot["rent_monthly"] for lot in f["lots"]] == [300, 410, 625]
    assert f["rent_total"]["monthly"] == 1335
    # One line, one doubt: said once for the three rents.
    assert reasons(f) == [lf.BASIS_UNKNOWN]


def test_a_commercial_lease_and_thousands_in_k():
    f = facts("Local commercial loué 850 € HT HC par mois, bail 3-6-9. Prix 120 000 €.")
    assert rents(f) == [("local", "local commercial", 850, None, "hc")]
    f = facts("Immeuble de rapport, rentabilité 9 %, revenus 18k€ par an. 5 appartements.")
    assert f["rent_total"]["monthly"] == 1500 and f["units"]["value"] == 5


def test_prices_fees_and_floors_are_not_rents():
    f = facts("Appartement 3 pièces au 2e étage, 65 m², prix 145 000 € FAI, honoraires "
              "5 000 € à la charge de l'acquéreur. Travaux 300 €.")
    assert f["lots"] == [] and f["rent_total"] is None and f["unclear"] == []
    assert f["summary"].startswith("Aucun loyer chiffré")


def test_free_ads_and_conflicting_counts():
    f = facts("Maison vendue libre de toute occupation. Prix 180 000 €.")
    assert f["rented"] == {"value": False, "quote": "Maison vendue libre de toute occupation."}
    f = facts("Immeuble de 3 appartements, dont 2 logements loués.")
    assert f["units"] is None
    assert reasons(f) == ["plusieurs nombres de logements : 2, 3"]


def test_the_dpe_of_the_attributes_comes_first():
    f = facts("DPE : E", attributes={"energy_rate": "c"})
    assert f["dpe"] == {"value": "C", "quote": "energy_rate : C", "origin": "attributs"}
    assert facts("Bel appartement", dpe="f")["dpe"] == {"value": "F", "quote": None,
                                                         "origin": "attributs"}
    assert facts("Bel appartement")["dpe"] is None


def test_taxes_and_charges_said_twice_or_by_the_month_are_flagged():
    f = facts("Taxe foncière : 900 €. Taxe foncière : 1 100 €.")
    assert f["property_tax_annual"]["amount"] == 900
    assert reasons(f) == ["deux montants de taxe foncière différents"]
    f = facts("Taxe foncière 80 € par mois.")
    assert f["property_tax_annual"] is None
    assert reasons(f) == ["taxe foncière donnée par mois : à confirmer"]
    f = facts("Charges : 40 €/mois.\nCharges de copropriété : 900 €/an.")
    assert f["charges"]["amount"] == 40
    assert reasons(f) == ["plusieurs montants de charges dans l'annonce"]


def test_two_totals_that_disagree():
    f = facts("Revenus locatifs : 1 300 €/mois.\nLoyer annuel total : 18 000 €.")
    assert f["rent_total"]["monthly"] == 1300
    assert reasons(f) == ["deux totaux de loyers différents"]


def test_a_long_clause_is_quoted_around_its_amount():
    filler = "très bel immeuble ancien rénové avec goût " * 6
    text = f"Immeuble {filler}dont un T2 loué 480 € HC à un locataire sérieux {filler}"
    lot, = facts(text)["lots"]
    assert lot["rent_monthly"] == 480 and len(lot["quote"]) <= lf.QUOTE_CHARS
    assert "480 € HC" in lot["quote"] and lot["quote"] in text


def window(text, start, end):
    """What a long clause is quoted by: its whole words from 120 characters
    before the amount to 60 after it, without the punctuation at its ends."""
    words = [m for m in re.finditer(r"\S+", text) if m.start() >= start - 120
             and m.end() <= end + 60]
    return text[words[0].start():words[-1].end()].strip(" -•*·–—:,")


FILLER = "immeuble ancien rénové avec goût, proche des commerces et des écoles, "


@pytest.mark.parametrize("flat", ["T2", "beau T2", "grand T2", "petit T2", "superbe T2",
                                  "lumineux T2", "agréable T2", "magnifique T2", "T2 traversant",
                                  "joli T2 refait"])
@pytest.mark.parametrize("tenant", ["âgé", "fidèle", "sérieux", "solvable", "en place",
                                    "très sérieux", "fonctionnaire", "retraité"])
def test_a_long_clause_is_cut_between_words(flat, tenant):
    text = (f"Bel {FILLER * 2}dont un {flat} loué 480 € HC à un locataire {tenant} depuis "
            f"2015, {FILLER * 2}")
    lot, = facts(text)["lots"]
    at = text.index("480 €")
    assert lot["quote"] == window(text, at, at + len("480 €"))
    assert len(lot["quote"]) <= lf.QUOTE_CHARS


def test_a_long_clause_with_its_amount_last_is_quoted_to_its_end():
    text = f"Bel {FILLER * 3}dont un T2 loué 480 € HC"
    lot, = facts(text)["lots"]
    assert lot["quote"] == window(text, len(text) - 8, len(text) - 3)
    assert lot["quote"].endswith("dont un T2 loué 480 € HC")


def test_a_long_clause_without_a_space_is_cut_at_its_amount():
    text = "Réf:" + "A1B2" * 40 + ":480€HC:" + "C3D4" * 40
    assert facts(text)["lots"] == [read("logement", 480, "480€", basis="hc")]


@pytest.mark.parametrize("ending", ["", "etc."])
def test_a_long_clause_with_its_amount_first_is_quoted_from_its_start(ending):
    text = f"T2 loué 480 € HC à un locataire sérieux, {FILLER * 3}{ending}"
    lot, = facts(text)["lots"]
    assert lot["quote"] == window(text, 8, 13)
    assert lot["quote"].startswith("T2 loué 480 € HC à un")


@pytest.mark.parametrize("size", [190, lf.QUOTE_CHARS])
def test_a_clause_up_to_the_longest_quote_is_quoted_whole(size):
    """Even with its amount at its end, far from its start, and after another clause."""
    tail = " loué 480 € HC"
    clause = (FILLER * 3)[:size - len(tail)] + tail
    assert len(clause) == size
    lot, = facts("Immeuble de rapport.\n" + clause)["lots"]
    assert lot["quote"] == clause


# ------------------------------------------------------------------ extract, ad by ad

NOTHING = {"units": None, "lots": [], "rent_total": None, "charges": None,
           "property_tax_annual": None, "rented": None, "dpe": None, "shops": None,
           "works": [], "unclear": []}


def read(label, rent, quote, kind="logement", basis=None, charges=None, amount=None,
         period="mois"):
    """A lot as `extract` gives it."""
    return {"kind": kind, "label": label, "rent_monthly": rent, "charges_monthly": charges,
            "basis": basis, "amount": rent if amount is None else amount, "period": period,
            "source": "annonce", "quote": quote}


def doubt(about, quote, reason, amount=None):
    """An entry of `unclear`."""
    return {"about": about, "quote": quote, "reason": reason,
            **({} if amount is None else {"amount": amount})}


def total(monthly, quote, amount=None, period="mois", basis=None):
    return {"monthly": monthly, "amount": monthly if amount is None else amount,
            "period": period, "basis": basis, "quote": quote}


UNPRICED = "dit loué, sans loyer chiffré dans l'annonce"
TWO_TOTALS = "deux totaux de loyers différents"
APART = "Immeuble de 2 appartements loués 400 € HC et 450 € HC."
CHARGES_TWICE = "Charges : 40 € par mois pour le T2, 35 € pour le T3"
TAX_TWICE = "Taxe foncière : 900 € pour l'immeuble, 150 € pour les garages."
GARAGE_BETWEEN = "T2 loué 450 € HC, prix 95 000 €, garage 60 € HC"
ENUM_TOTAL = "2 appartements loués 400 € HC et 450 € HC, soit au total 850 €."
PLACES = "Trois places de parking louées 40 € chacune."
PLACES_EACH = "Places de parking louées 40 € l'unité."
CC_EQUAL = "Parking loué 30 € charges comprises dont 30 € de charges."
UNITS_TWICE = "Immeuble de 3 appartements, dont 2 logements loués."
SECOND = "Un T2 loué 450 € HC, le second loué 480 € HC."
MISSING = "Loyers : T2 450 € HC, T3 520 € HC. Total des loyers 1 200 € par mois."
TOTAL_DIFF = "Revenus locatifs : 1 333,50 €/mois, soit 16 020 € par an."
CONVERTED = "Loyers : 1 334 € par mois soit 16 020 € par an."
CONVERTED_BACK = "Loyer annuel 16 020 € HC, soit 1 335 € par mois."
LOT_CONVERTED = "T2 loué 5 400 € par an, soit 450 € par mois."
RENTED = "Immeuble entièrement loué."
OTHER_LOT = "T2 : 450 €, T3 5 400 € par an"
CONVERTED_THEN = "T2 loué 450 € HC par mois soit 5 400 € par an, T3 loué 520 € HC."

# (title, description, what `extract` reads there beside NOTHING); `summary` aside.
ADS = {
    # A list under a header: the header says these are rents, through a
    # sentence that names nothing (« Bon état »), even with no HC or CC.
    "header-without-basis": (None, "Revenus locatifs : \n- T2 : 450 €\nBon état général.\n"
                             "- T3 : 520 €\nDPE : C", {
        "lots": [read("T2", 450, "T2 : 450 €"), read("T3", 520, "T3 : 520 €")],
        "dpe": {"value": "C", "quote": "DPE : C", "origin": "texte"},
        "unclear": [doubt("T2", "T2 : 450 €", lf.BASIS_UNKNOWN, 450),
                    doubt("T3", "T3 : 520 €", lf.BASIS_UNKNOWN, 520)]}),
    # A sentence of another role ends the list: what follows is read alone.
    "a-sentence-of-another-role-ends-the-list": (
        None, "Loyers :\n- T2 : 450 € HC\nBien en copropriété.\n- Studio 380 € HC", {
            "lots": [read("T2", 450, "T2 : 450 € HC", basis="hc"),
                     read("studio", 380, "Studio 380 € HC", basis="hc")]}),
    # « charges » in a sentence that does not end with « : » is no header.
    "no-header-without-a-colon": (None, "Charges de copropriété en sus.\nT2 : 450 € HC", {
        "lots": [read("T2", 450, "T2 : 450 € HC", basis="hc")]}),
    "garages-said-rented-in-their-own-sentence": (
        "Immeuble 2 appartements", f"{APART}\nDeux garages également loués.\nUne cave Louée.", {
            "units": {"value": 2, "quote": "Immeuble 2 appartements"},
            "lots": [read("appartement", 400, APART, basis="hc"),
                     read("appartement", 450, APART, basis="hc")],
            "unclear": [doubt("2 garages", "Deux garages également loués.", UNPRICED),
                        doubt("cave", "Une cave Louée.", UNPRICED)]}),
    "a-cave-rented-with-the-flat": (None, "Appartement t3 loué 650 € HC et une cave louée", {
        "lots": [read("T3", 650, "Appartement t3 loué 650 € HC et une cave louée", basis="hc")],
        "unclear": [doubt("cave", "Appartement t3 loué 650 € HC et une cave louée", UNPRICED)]}),
    "a-garage-rented-after-the-rent": (None, "T 2 loué 480 € HC avec garage, également Loué.", {
        "lots": [read("T2", 480, "T 2 loué 480 € HC avec garage, également Loué.", basis="hc")],
        "unclear": [doubt("garage", "T 2 loué 480 € HC avec garage, également Loué.",
                          UNPRICED)]}),
    "charges-inside-the-rent": (None, "Loyer T2 : 600 € (Dont 50 € de charges)", {
        "lots": [read("T2", 550, "Loyer T2 : 600 € (Dont 50 € de charges)", basis="cc",
                      charges=50, amount=600)]}),
    "charges-on-top-of-the-rent": (None, "T3 loué 410 € + 30 € de charges", {
        "lots": [read("T3", 410, "T3 loué 410 € + 30 € de charges", basis="hc", charges=30)]}),
    "charges-comprises-is-a-rent": (None, "T2 loué 625 € charges comprises.", {
        "lots": [read("T2", None, "T2 loué 625 € charges comprises.", basis="cc", amount=625)],
        "unclear": [doubt("T2", "T2 loué 625 € charges comprises.", lf.CC_UNKNOWN, 625)]}),
    "charges-incluses-and-their-amount": (
        None, "Studio loué 450 € charges incluses dont 40 € de charges.", {
            "lots": [read("studio", 410, "Studio loué 450 € charges incluses dont 40 € de "
                          "charges.", basis="cc", charges=40, amount=450)]}),
    "charges-as-large-as-the-rent-leave-none": (None, CC_EQUAL, {
        "lots": [read("parking", None, CC_EQUAL, kind="garage", basis="cc", charges=30,
                      amount=30)],
        "unclear": [doubt("parking", CC_EQUAL, lf.CC_UNKNOWN, 30)]}),
    "a-rent-with-cents": (None, "Studio loué 390,50 € CC dont 40 € de charges.", {
        "lots": [read("studio", 350.5, "Studio loué 390,50 € CC dont 40 € de charges.",
                      basis="cc", charges=40, amount=390.5)]}),
    "places-each": (None, PLACES, {
        "lots": [read(f"place de parking {n}/3", 40, PLACES, kind="garage")
                 for n in (1, 2, 3)]}),
    "places-each-without-their-number": (None, PLACES_EACH, {
        "lots": [read("place de parking", 40, PLACES_EACH, kind="garage")],
        "unclear": [doubt("places de parking", PLACES_EACH,
                          "40 € chacun sans leur nombre : un seul compté, à confirmer", 40)]}),
    "locaux-each": (None, "2 locaux commerciaux loués 800 € HC chacun.", {
        "shops": {"value": 2, "quote": "2 locaux commerciaux loués 800 € HC chacun."},
        "lots": [read(f"local {n}/2", 800, "2 locaux commerciaux loués 800 € HC chacun.",
                      kind="local", basis="hc") for n in (1, 2)]}),
    "n-times-a-rent": (None, "4 box loués 4 X 55 €.", {
        "lots": [read(f"box {n}/4", 55, "4 box loués 4 X 55 €.", kind="garage")
                 for n in (1, 2, 3, 4)]}),
    "two-garages-each": (None, "2 garages loués 50 € chacun.", {
        "lots": [read(f"garage {n}/2", 50, "2 garages loués 50 € chacun.", kind="garage")
                 for n in (1, 2)]}),
    "two-garages-for-one-sum": (None, "2 garages loués 100 €.", {
        "lots": [read("2 garages", 100, "2 garages loués 100 €.", kind="garage")],
        "unclear": [doubt("2 garages", "2 garages loués 100 €.",
                          "100 € pour les 2 ou chacun ? Lu comme le total, à confirmer",
                          100)]}),
    # Several caves for one rent: their total, not a rent each.
    "caves-for-one-rent": (None, "Caves louées 30 € par mois.", {
        "lots": [read("caves", 30, "Caves louées 30 € par mois.", kind="autre")]}),
    "a-local-without-hc-or-cc": (None, "Local commercial loué 850 € par mois.", {
        "lots": [read("local commercial", 850, "Local commercial loué 850 € par mois.",
                      kind="local")],
        "shops": {"value": 1, "quote": "Local commercial loué 850 € par mois."},
        "unclear": [doubt("local commercial", "Local commercial loué 850 € par mois.",
                          lf.BASIS_UNKNOWN, 850)]}),
    "a-garage-rented-by-the-year": (None, "Garage loué 610 € par an.", {
        "lots": [read("garage", 50.83, "Garage loué 610 € par an.", kind="garage",
                      amount=610, period="an")]}),
    "an-amount-starts-its-line": (None, "Loyer actuel :\n650 € HC", {
        "lots": [read("logement", 650, "650 € HC", basis="hc")]}),
    "a-price-between-two-rents": (None, GARAGE_BETWEEN, {
        "lots": [read("T2", 450, GARAGE_BETWEEN, basis="hc"),
                 read("garage", 60, GARAGE_BETWEEN, kind="garage", basis="hc")]}),
    "two-rents-after-a-plural": (None, "Loyers : 400 € et 450 €", {
        "lots": [read("logement", 400, "Loyers : 400 € et 450 €"),
                 read("logement", 450, "Loyers : 400 € et 450 €")],
        "unclear": [doubt("logement", "Loyers : 400 € et 450 €", lf.BASIS_UNKNOWN, 400)]}),
    "one-rent-after-a-plural-is-the-total": (None, "Loyers : 1 200 € par mois", {
        "rent_total": total(1200, "Loyers : 1 200 € par mois")}),
    "the-total-of-two-flats": (None, "Loyer total des 2 appartements : 900 € HC.", {
        "units": {"value": 2, "quote": "Loyer total des 2 appartements : 900 € HC."},
        "rent_total": total(900, "Loyer total des 2 appartements : 900 € HC.", basis="hc")}),
    "the-total-of-one-flat-is-its-rent": (None, "Loyer total du T2 : 450 € HC.", {
        "lots": [read("T2", 450, "Loyer total du T2 : 450 € HC.", basis="hc")]}),
    "an-enumeration-and-its-total": (None, ENUM_TOTAL, {
        "units": {"value": 2, "quote": ENUM_TOTAL},
        "lots": [read("appartement", 400, ENUM_TOTAL, basis="hc"),
                 read("appartement", 450, ENUM_TOTAL, basis="hc")],
        "rent_total": total(850, ENUM_TOTAL)}),
    # The second rent of « un T2 » is another lot, of a kind the ad does not say.
    "a-second-rent-after-one-lot": (None, SECOND, {
        "lots": [read("T2", 450, SECOND, basis="hc"), read("logement", 480, SECOND, basis="hc")]}),
    "lots-that-do-not-make-their-total": (None, MISSING, {
        "lots": [read("T2", 450, "Loyers : T2 450 € HC, T3 520 € HC.", basis="hc"),
                 read("T3", 520, "Loyers : T2 450 € HC, T3 520 € HC.", basis="hc")],
        "rent_total": total(1200, "Total des loyers 1 200 € par mois."),
        "unclear": [doubt("loyer total", "Total des loyers 1 200 € par mois.",
                          "la somme des loyers par lot (970 € par mois) ne fait pas le total "
                          "annoncé (1\u202f200 € par mois)")]}),
    "a-yearly-total-in-cents": (None, "Loyer annuel 16 025 € HC.", {
        "rent_total": total(1335.42, "Loyer annuel 16 025 € HC.", amount=16025, period="an",
                            basis="hc")}),
    "a-total-a-month-and-a-year": (None, "Revenus locatifs : 1 335 €/mois, soit 16 020 € par an.", {
        "rent_total": total(1335, "Revenus locatifs : 1 335 €/mois, soit 16 020 € par an.")}),
    "totals-one-euro-apart-agree": (
        None, "Revenus locatifs : 1 334 €/mois, soit 16 020 € par an.", {
            "rent_total": total(1334, "Revenus locatifs : 1 334 €/mois, soit 16 020 € par an.")}),
    # The yearly amount only converts the monthly one: one total, no lot.
    "a-yearly-amount-converts-the-monthly-one": (None, CONVERTED, {
        "rent_total": total(1334, CONVERTED)}),
    "a-monthly-amount-converts-the-yearly-one": (None, CONVERTED_BACK, {
        "rent_total": total(1335, CONVERTED_BACK, amount=16020, period="an", basis="hc")}),
    "a-lot-by-the-year-and-the-month": (None, LOT_CONVERTED, {
        "lots": [read("T2", 450, LOT_CONVERTED, amount=5400, period="an")],
        "unclear": [doubt("T2", LOT_CONVERTED, lf.BASIS_UNKNOWN, 5400)]}),
    # After a converted rent, the clause goes on.
    "a-converted-rent-then-another-lot": (None, CONVERTED_THEN, {
        "lots": [read("T2", 450, CONVERTED_THEN, basis="hc"),
                 read("T3", 520, CONVERTED_THEN, basis="hc")]}),
    # Another lot named between them: two rents, not one converted.
    "a-yearly-rent-of-another-lot": (None, f"{RENTED}\n{OTHER_LOT}", {
        "lots": [read("T2", 450, OTHER_LOT),
                 read("T3", 450, OTHER_LOT, amount=5400, period="an")],
        "rented": {"value": True, "quote": RENTED},
        "unclear": [doubt("T2", OTHER_LOT, lf.BASIS_UNKNOWN, 450)]}),
    # A rented ad: a lot named with an amount and nothing else is a rent.
    "lots-listed-in-a-rented-ad": (None, f"{RENTED}\nT2 : 450 €\nT3 : 520 €", {
        "lots": [read("T2", 450, "T2 : 450 €"), read("T3", 520, "T3 : 520 €")],
        "rented": {"value": True, "quote": RENTED},
        "unclear": [doubt("T2", "T2 : 450 €", lf.BASIS_UNKNOWN, 450),
                    doubt("T3", "T3 : 520 €", lf.BASIS_UNKNOWN, 520)]}),
    # … but a price or a tax stays what it is, rented or not.
    "a-price-and-a-tax-in-a-rented-ad": (
        None, f"{RENTED}\nT2 : 450 €\nPrix : 165 000 €\nTaxe foncière : 1 250 €", {
            "lots": [read("T2", 450, "T2 : 450 €")],
            "property_tax_annual": {"amount": 1250, "quote": "Taxe foncière : 1 250 €"},
            "rented": {"value": True, "quote": RENTED},
            "unclear": [doubt("T2", "T2 : 450 €", lf.BASIS_UNKNOWN, 450)]}),
    "a-lot-at-a-sale-price-in-a-rented-ad": (None, f"{RENTED}\nT3 : 165 000 €", {
        "rented": {"value": True, "quote": RENTED}}),
    # Not said rented, a lot and an amount may be a price: no rent read.
    "lots-listed-in-an-ad-not-said-rented": (None, "T2 : 450 €\nT3 : 520 €", {}),
    # Two totals in two sentences: within 1 € a month they agree.
    "totals-of-two-sentences-1-euro-apart-agree": (
        None, "Loyers : 1 334 € par mois. Revenus annuels : 16 020 €.", {
            "rent_total": total(1334, "Loyers : 1 334 € par mois.")}),
    "totals-of-two-sentences-1-euro-50-apart-disagree": (
        None, "Loyers : 1 333,50 € par mois. Revenus annuels : 16 020 €.", {
            "rent_total": total(1333.5, "Loyers : 1 333,50 € par mois."),
            "unclear": [doubt("loyer total", "Revenus annuels : 16 020 €.", TWO_TOTALS)]}),
    "totals-further-apart-disagree": (None, TOTAL_DIFF, {
        "rent_total": total(1333.5, TOTAL_DIFF),
        "unclear": [doubt("loyer total", TOTAL_DIFF, TWO_TOTALS)]}),
    "lots-2-percent-under-their-total": (
        None, "Loyers : T2 480 € HC, T3 500 € HC. Total des loyers 1 000 € par mois.", {
            "lots": [read("T2", 480, "Loyers : T2 480 € HC, T3 500 € HC.", basis="hc"),
                     read("T3", 500, "Loyers : T2 480 € HC, T3 500 € HC.", basis="hc")],
            "rent_total": total(1000, "Total des loyers 1 000 € par mois.")}),
    "lots-1-percent-under-their-total": (
        None, "Loyers : T2 490 € HC, T3 500 € HC. Total des loyers 1 000 € par mois.", {
            "lots": [read("T2", 490, "Loyers : T2 490 € HC, T3 500 € HC.", basis="hc"),
                     read("T3", 500, "Loyers : T2 490 € HC, T3 500 € HC.", basis="hc")],
            "rent_total": total(1000, "Total des loyers 1 000 € par mois.")}),
    "charges-said-twice-in-a-sentence": (None, CHARGES_TWICE, {
        "charges": {"amount": 40, "period": "mois", "quote": CHARGES_TWICE},
        "unclear": [doubt("charges", CHARGES_TWICE,
                          "plusieurs montants de charges dans l'annonce")]}),
    "two-taxes-in-a-sentence": (None, TAX_TWICE, {
        "property_tax_annual": {"amount": 900, "quote": TAX_TWICE},
        "unclear": [doubt("taxe foncière", TAX_TWICE,
                          "deux montants de taxe foncière différents")]}),
    "two-taxes-in-two-sentences": (None, "Taxe foncière : 900 €. Taxe foncière : 1 100 €.", {
        "property_tax_annual": {"amount": 900, "quote": "Taxe foncière : 900 €."},
        "unclear": [doubt("taxe foncière", "Taxe foncière : 1 100 €.",
                          "deux montants de taxe foncière différents")]}),
    "the-same-tax-twice": (None, "Taxe foncière : 900 €. TF : 900 €", {
        "property_tax_annual": {"amount": 900, "quote": "Taxe foncière : 900 €."}}),
    "a-tax-by-the-month": (None, "Taxe foncière 80 € par mois.", {
        "unclear": [doubt("taxe foncière", "Taxe foncière 80 € par mois.",
                          "taxe foncière donnée par mois : à confirmer")]}),
    "a-number-of-flats-in-words": (None, "Immeuble de trois appartements. T2 loué 400 € HC.", {
        "units": {"value": 3, "quote": "Immeuble de trois appartements."},
        "lots": [read("T2", 400, "T2 loué 400 € HC.", basis="hc")],
        "unclear": [doubt("nombre de logements", "Immeuble de trois appartements.",
                          "1 loyer(s) de logement lu(s) pour 3 logements annoncés : les autres "
                          "sont libres ou non chiffrés")]}),
    "two-numbers-of-flats-in-a-sentence": (None, UNITS_TWICE, {
        "unclear": [doubt("nombre de logements", UNITS_TWICE,
                          "plusieurs nombres de logements : 2, 3")]}),
    "two-numbers-of-flats-in-two-places": (
        "Immeuble 4 appartements", "Immeuble de 3 logements, un local commercial au RDC.", {
            "shops": {"value": 1, "quote": "Immeuble de 3 logements, un local commercial au RDC."},
            "unclear": [doubt("local commercial", "Immeuble de 3 logements, un local "
                              "commercial au RDC.", lf.SHOP),
                        doubt("nombre de logements", "Immeuble 4 appartements / Immeuble de 3 "
                              "logements, un local commercial au RDC.",
                              "plusieurs nombres de logements : 3, 4")]}),
    "fifty-flats": (None, "Résidence de 50 logements.", {
        "units": {"value": 50, "quote": "Résidence de 50 logements."}}),
    "fifty-one-flats-is-not-a-building-for-sale": (None, "Résidence de 51 logements.", {}),
    "a-quote-ends-with-its-street": (None, "T2 loué 450 € HC, rue Pie X", {
        "lots": [read("T2", 450, "T2 loué 450 € HC, rue Pie X", basis="hc")]}),
    "the-title-alone": ("Studio loué 380 € HC", None, {
        "lots": [read("studio", 380, "Studio loué 380 € HC", basis="hc")]}),
    "sold-free": (None, "Maison vendue libre de toute occupation. Prix 180 000 €.", {
        "rented": {"value": False, "quote": "Maison vendue libre de toute occupation."}}),
    "the-mulhouse-building": (MULHOUSE_TITLE, MULHOUSE, {
        "units": {"value": 3, "quote": MULHOUSE_TITLE},
        "lots": [read("T2 (RDC)", 300, "Au RDC : T2 de 45 m² loué 300 € HC.", basis="hc"),
                 read("T3 (1er étage)", 410, "Au 1er étage : T3 de 62 m² loué 410 € HC + 30 € "
                      "de charges.", basis="hc", charges=30),
                 *(read(f"garage {n}/3", 50, "3 garages loués 50 € chacun.", kind="garage")
                   for n in (1, 2, 3))],
        "property_tax_annual": {"amount": 1250, "quote": "Taxe foncière : 1 250 €."},
        "rented": {"value": True,
                   "quote": "Immeuble de rapport de 3 appartements, vendu loué."},
        "dpe": {"value": "D", "quote": "DPE : D.", "origin": "texte"},
        "unclear": [doubt("T3 (2e étage)", "Au 2e étage : T3 de 65 m² libre, loyer estimé "
                          "625 € CC.", lf.POTENTIAL, 625),
                    doubt("nombre de logements", MULHOUSE_TITLE,
                          "2 loyer(s) de logement lu(s) pour 3 logements annoncés : les autres "
                          "sont libres ou non chiffrés")]}),
}


@pytest.mark.parametrize("title,description,expected", ADS.values(), ids=ADS.keys())
def test_an_ad_reads_as(title, description, expected):
    f = lf.extract(title, description)
    f.pop("summary")
    assert f == {**NOTHING, **expected}


# The bounds of a rent: a lot from 10 € to 10 000 € a month, a total from
# 10 € a month to 500 000 € a year; out of them, no rent is read.
@pytest.mark.parametrize("text,key,value", [
    ("Cave louée 10 €.", "lots", [read("cave", 10, "Cave louée 10 €.", kind="autre")]),
    ("Cave louée 9 €.", "lots", []),
    ("Local commercial loué 10 000 € HC.", "lots",
     [read("local commercial", 10_000, "Local commercial loué 10 000 € HC.", kind="local",
           basis="hc")]),
    ("Local commercial loué 10 001 € HC.", "lots", []),
    ("Revenus locatifs : 120 € par an.", "rent_total",
     total(10, "Revenus locatifs : 120 € par an.", amount=120, period="an")),
    ("Revenus locatifs : 119 € par an.", "rent_total", None),
    ("Revenus locatifs : 500 000 € par an.", "rent_total",
     total(41_666.67, "Revenus locatifs : 500 000 € par an.", amount=500_000, period="an")),
    ("Revenus locatifs : 500 001 € par an.", "rent_total", None),
])
def test_the_bounds_of_a_rent(text, key, value):
    assert facts(text)[key] == value


def test_what_the_model_is_told_to_do_with_the_facts():
    assert facts("T2 loué 450 € HC")["summary"] == (
        "Faits lus dans l'annonce, chacun avec son passage (`quote`). Passe `lots` tels quels "
        "au cash-flow (avec listing_id), complète les lots qui manquent avec source « estime » "
        "ou « utilisateur », et dis chaque point de `unclear` au lieu de le trancher.")
    # A total alone is a fact too.
    assert facts("Loyer annuel 16 020 € HC.")["summary"] == facts("T2 loué 450 € HC")["summary"]
    assert facts("Bel appartement lumineux.")["summary"] == (
        "Aucun loyer chiffré dans l'annonce : estime-le (rent_estimate) avec source « estime », "
        "et dis-le.")


@pytest.mark.parametrize("key", ["energy_rate", "dpe", "DPE", "classe_energie"])
def test_the_dpe_of_each_attribute_the_sites_use(key):
    assert facts("DPE : E", attributes={key: " b "})["dpe"] == {
        "value": "B", "quote": f"{key} : B", "origin": "attributs"}


@pytest.mark.parametrize("attributes,dpe,expected", [
    ({"energy_rate": "N"}, None, {"value": "E", "quote": "DPE : E", "origin": "texte"}),
    ({"energy_rate": None}, None, {"value": "E", "quote": "DPE : E", "origin": "texte"}),
    ({"energy_rate": "AB"}, "c", {"value": "E", "quote": "DPE : E", "origin": "texte"}),
])
def test_an_attribute_that_is_no_class_leaves_the_text(attributes, dpe, expected):
    assert facts("DPE : E", attributes=attributes, dpe=dpe)["dpe"] == expected


@pytest.mark.parametrize("dpe,expected", [("g", "G"), ("N", None), ("AB", None), ("", None)])
def test_the_dpe_the_cache_holds_comes_last(dpe, expected):
    assert facts("Bel appartement", dpe=dpe)["dpe"] == (
        expected and {"value": expected, "quote": None, "origin": "attributs"})


PIECES = ["Immeuble de 3 appartements", "vendu loué", "T2 loué 300 € HC", "T3 : 410 € CC",
          "dont 30 € de charges", "+ 25 € de charges", "studio libre, loyer estimé 400 €",
          "2 garages loués 45 € chacun", "Taxe foncière 900 €", "prix 150 000 €", "Loyers :",
          "loyer annuel 9 600 €", "cave louée 20 €", "4 x 55 €", "\n", ". ", ", ", " et "]


@given(st.one_of(st.text(max_size=300),
                 st.lists(st.sampled_from(PIECES), max_size=12).map(" ".join)))
@settings(max_examples=examples(300), deadline=None)
def test_any_text_reads_and_each_lot_passes_its_own_check(text):
    """Property: whatever the ad says, the extraction ends, and each lot it
    gives with a rent hors charges is backed by its own quote — the lots of
    `listing_facts` go to the cash-flow as they are."""
    f = facts(text)
    for lot in f["lots"]:
        assert lf._norm(lot["quote"]) in lf._norm(text)
        if lot["rent_monthly"] is not None:
            assert lf.check_quote(text, lot["quote"], lot["rent_monthly"],
                                  lot["charges_monthly"]) is None, lot


# ------------------------------------------------------------------ amounts

@pytest.mark.parametrize("text,value,basis,period", [
    ("410€ HC", 410, "hc", None),
    ("625 euros cc", 625, "cc", None),
    ("1 250,50 € / an", 1250.5, None, "an"),
    ("1.250 € par mois", 1250, None, "mois"),
    ("16\u202f020 € hors charges", 16020, "hc", None),
    ("loyer CC : 500 €", 500, "cc", None),
    ("410e h.c.", 410, "hc", None),
    ("18 k€ annuels", 18000, None, "an"),
    ("Loyer HC : 450 €", 450, "hc", None),
    ("Hors charges : 450 € par mois", 450, "hc", "mois"),
])
def test_amounts_and_what_follows_them(text, value, basis, period):
    a, = lf.amounts(text)
    assert (a.value, a.basis, a.period) == (value, basis, period)


@pytest.mark.parametrize("text,read", [
    # What follows the next amount is its own, what precedes the one before too.
    ("Loyers 300 € et 400 € HC", [(300, None, None), (400, "hc", None)]),
    ("Loyers HC : 300€, 400€", [(300, "hc", None), (400, None, None)]),
    # « 35 € » goes with the month written right before it, not with the year
    # of the amount before.
    ("Charges : 480 €/an, 40 €/mois, 35 €", [(480, None, "an"), (40, None, "mois"),
                                             (35, None, "mois")]),
])
def test_what_is_written_around_one_amount_is_not_another_ones(text, read):
    assert [(a.value, a.basis, a.period) for a in lf.amounts(text)] == read


@pytest.mark.parametrize("text", ["2e étage", "T3 de 65 m²", "F2", "classe énergie D",
                                  "au 3e et dernier étage"])
def test_what_is_not_money(text):
    assert lf.amounts(text) == []


# ------------------------------------------------------------------ check

AD = MULHOUSE_TITLE + "\n" + MULHOUSE


@pytest.mark.parametrize("quote,rent,charges", [
    ("Au RDC : T2 de 45 m² loué 300 € HC.", 300, 0),
    ("loué 300 € HC", 300, None),
    ("  au rdc : t2 de 45 m²   loué 300 € hc ", 300, 0),       # case and spaces
    ("Au RDC … loué 300 € HC", 300, 0),                         # an ellipsis skips
    ("Au 1er étage : T3 de 62 m² loué 410 € HC + 30 € de charges", 410, 30),
    ("3 garages loués 50 € chacun", 50, 0),
])
def test_a_quote_of_the_ad_with_the_lots_amount_passes(quote, rent, charges):
    assert lf.check_quote(AD, quote, rent, charges) is None


def test_a_yearly_amount_backs_its_monthly_rent():
    text = "Studio loué 5 400 € HC par an."
    assert lf.check_quote(text, "Studio loué 5 400 € HC par an", 450) is None
    assert lf.check_quote("Studio loué 5 400 € CC par an.", "Studio loué 5 400 € CC par an",
                          420, 30) is None


@pytest.mark.parametrize("quote,rent,charges,why", [
    (None, 300, 0, "quote manquante"),
    ("   ", 300, 0, "quote manquante"),
    ("T2 loué 1 335 € HC", 1335, 0, "ne figure pas dans l'annonce"),
    ("Au RDC … loué 999 € HC", 300, 0, "ne figure pas dans l'annonce"),
    ("loué 300 € HC … Au RDC", 300, 0, "ne figure pas dans l'annonce"),  # order kept
    ("loué 300 € HC", 1335, 0, "ne fait 1\u202f335 € par mois ni le même chiffre par an"),
    ("loué 300 € HC", 1335, 40, "ni 1\u202f375 € charges comprises"),
    ("Au RDC : T2 de 45 m²", 300, 0, "ne contient aucun montant"),
    ("loyer estimé 625 € CC", 585, 40, "loyer estimé ou espéré"),
    ("loué 410 € HC", 380, 30, "rent_monthly = 410 €"),
])
def test_a_quote_that_does_not_back_the_lot_says_why(quote, rent, charges, why):
    assert why in lf.check_quote(AD, quote, rent, charges)


def test_a_cc_amount_needs_its_charges_out():
    text = "Appartement loué 625 € CC."
    why = lf.check_quote(text, "loué 625 € CC", 625)
    assert "charges comprises : passe le loyer hors charges" in why
    assert lf.check_quote(text, "loué 625 € CC", 585, 40) is None


def lot(rent, source="annonce", quote=None, charges=0.0, kind="logement", label=None):
    return Lot(kind, rent, source, charges, label, quote)


def test_verify_lots_checks_only_the_lots_read_in_the_ad():
    asked = []

    def texts(ids):
        asked.append(ids)
        return {"m1": AD}

    assert lf.verify_lots([lot(585, "estime"), lot(50, "utilisateur")], None, texts) is None
    assert asked == []  # nothing to check, the cache is not read
    good = [lot(300, quote="loué 300 € HC"), lot(585, "estime")]
    assert lf.verify_lots(good, "m1", texts) is None and asked == [["m1"]]
    bad = [*good, lot(150, quote="3 garages loués 50 € chacun", kind="garage",
                      label="3 garages")]
    assert lf.verify_lots(bad, "m1", texts).startswith("lot 3 (3 garages) : aucun montant")
    assert lf.verify_lots(good, None, texts).startswith(
        "lot 1 : source « annonce » sans listing_id")
    assert "introuvable dans le cache" in lf.verify_lots(good, "zz", texts)


LONG = ("Au RDC : T2 de 45 m² loué 300 € HC, refait à neuf en 2021, cuisine équipée, double "
        "vitrage, chauffage individuel au gaz, cave et grenier")


@pytest.mark.parametrize("text,quote,rent,charges,why", [
    (AD, None, 300, 0, "quote manquante : cite le passage de l'annonce qui donne ce loyer"),
    (AD, "loué 999 € HC", 999, 0,
     "« loué 999 € HC » ne figure pas dans l'annonce : cite son passage exact"),
    # A long quote is said by its first 120 characters.
    (AD, LONG, 300, 0, f"« {LONG[:120]} » ne figure pas dans l'annonce : cite son passage exact"),
    (AD, "Au RDC : T2 de 45 m²", 300, 0,
     "« Au RDC : T2 de 45 m² » ne contient aucun montant : cite le passage du loyer"),
    (AD, "loyer estimé 625 € CC", 585, 40, "« loyer estimé 625 € CC » donne un loyer estimé ou "
     "espéré, pas un loyer en place : source « estime »"),
    ("Appartement loué 625 € CC.", "loué 625 € CC", 625, 0, "« loué 625 € CC » donne un loyer "
     "charges comprises : passe le loyer hors charges en rent_monthly et les charges en "
     "charges_monthly (estimées si l'annonce ne les donne pas, et dis-le)"),
    (AD, "loué 410 € HC", 380, 30, "« loué 410 € HC » donne déjà un loyer hors charges : "
     "rent_monthly = 410 €, sans en retirer de charges"),
    # The same, a year: the rent of a month is said.
    ("Studio loué 4 920 € HC par an.", "Studio loué 4 920 € HC par an", 380, 30,
     "« Studio loué 4 920 € HC par an » donne déjà un loyer hors charges : rent_monthly = "
     "410 €, sans en retirer de charges"),
    (AD, "loué 300 € HC", 1335, 40, "aucun montant de « loué 300 € HC » ne fait 1\u202f335 € "
     "par mois ni 1\u202f375 € charges comprises, ni le même chiffre par an : un loyer de "
     "l'annonce se recopie lot par lot, jamais additionné"),
    (AD, "loué 300 € HC", 1335, 0, "aucun montant de « loué 300 € HC » ne fait 1\u202f335 € "
     "par mois ni le même chiffre par an : un loyer de l'annonce se recopie lot par lot, "
     "jamais additionné"),
])
def test_what_a_refused_quote_is_told(text, quote, rent, charges, why):
    assert lf.check_quote(text, quote, rent, charges) == why


@pytest.mark.parametrize("text,quote,rent,backed", [
    # Within 50 cents a month, or 6 € a year.
    ("Studio loué 410,50 € HC.", "Studio loué 410,50 € HC", 410, True),
    ("Studio loué 410,50 € HC.", "Studio loué 410,50 € HC", 409.5, False),
    ("Studio loué 5 406 € HC par an.", "Studio loué 5 406 € HC par an", 450, True),
    ("Studio loué 5 407 € HC par an.", "Studio loué 5 407 € HC par an", 450, False),
    # The parts of a quote are found in their order, each after the one before.
    (AD, "loué … 300 € HC", 300, True),
    ("T2 loué 300 € HC.", "300 € HC … loué", 300, False),
    # The punctuation around an ellipsis is not the ad's.
    (AD, "T2 de 45 m², … 300 € HC", 300, True),
    # A potential rent before another amount does not make that one potential.
    ("T3 : loyer potentiel 700 euros, actuellement loué 620 euros HC.",
     "loyer potentiel 700 euros, actuellement loué 620 euros HC", 620, True),
])
def test_how_close_and_in_what_order_a_quote_must_be(text, quote, rent, backed):
    assert (lf.check_quote(text, quote, rent) is None) is backed


@pytest.mark.parametrize("text,quote", [
    ("Studio d'angle loué 380 € HC.", "Studio d’angle loué 380 € HC"),
    ("Studio d'angle loué 380 € HC.", "Studio d‘angle loué 380 € HC"),
    ("Studio d'angle loué 380 € HC.", "Studio d`angle loué 380 € HC"),
    ("Résidence “Les Tilleuls” : studio loué 380 € HC.",
     "Résidence «Les Tilleuls» : studio loué 380 € HC"),
])
def test_a_quote_may_write_its_quotes_and_apostrophes_its_own_way(text, quote):
    assert lf.check_quote(text, quote, 380) is None


def test_what_verify_lots_says():
    def texts(ids):
        return {"m1": AD + "\nStudio : 390 euros cc dont 40 euros de charges."}

    good = [lot(300, quote="loué 300 € HC"),
            lot(350, quote="Studio : 390 euros cc dont 40 euros de charges", charges=40)]
    assert lf.verify_lots(good, "m1", texts) is None
    assert lf.verify_lots([lot(585, "estime"), *good], None, texts) == (
        "lot 2 : source « annonce » sans listing_id — passe l'id de l'annonce, dont le texte "
        "vérifie le loyer, ou source « utilisateur » / « estime »")
    assert lf.verify_lots(good, "zz", texts) == (
        "annonce zz introuvable dans le cache : les lots source « annonce » ne peuvent pas être "
        "vérifiés (reprends l'id de search_cache)")
    assert lf.verify_lots([lot(410, quote="loué 410 € HC", label="T3")], "m1", texts) is None
    assert lf.verify_lots([lot(380, quote="loué 410 € HC", charges=30, label="T3")], "m1",
                          texts) == ("lot 1 (T3) : « loué 410 € HC » donne déjà un loyer hors "
                                     "charges : rent_monthly = 410 €, sans en retirer de charges")


# ------------------------------------------------------------------ what a building holds

# A building of Frévent (62), one flat over a shop, was computed as four flats
# at the commune's average taxe foncière, its roof unmentioned. The passages
# below are written after what its ad says, not copied from it.
FREVENT = ("Immeuble 220 m²\nImmeuble comprenant 1 local commercial de 138 m² (bail jusqu'en "
           "09/2027) et 1 appartement de 135 m². Taxe foncière : 2 200 €. Toiture à prévoir.")
FREVENT_SOLD = ("Immeuble comprenant 1 local commercial de 138 m² (bail jusqu'en 09/2027) et 1 "
                "appartement de 135 m².")


def test_a_flat_over_a_shop_is_one_dwelling_a_shop_a_tax_and_a_roof():
    f = facts(FREVENT)
    assert f["units"] == {"value": 1, "quote": FREVENT_SOLD}
    assert f["shops"] == {"value": 1, "quote": FREVENT_SOLD}
    assert f["property_tax_annual"] == {"amount": 2200, "quote": "Taxe foncière : 2 200 €."}
    assert f["works"] == [{"what": "toiture", "amount": None, "quote": "Toiture à prévoir."}]
    assert f["unclear"] == [
        doubt("local commercial", FREVENT_SOLD, lf.SHOP),
        doubt("travaux", "Toiture à prévoir.",
              "toiture : annoncé sans montant, devis à demander")]
    assert lf.for_card(FREVENT) == {
        k: f[k] for k in ("property_tax_annual", "units", "shops", "works")}


@pytest.mark.parametrize("text", [
    "Immeuble avec possibilité de créer 4 appartements.", "Peut être divisé en 4 logements",
    "Immeuble de rapport, 4 logements possibles.", "Permis accordé pour 4 logements",
    "Plateau transformable en 4 studios", "Jusqu'à 4 logements", "4 appartements à créer"])
def test_the_dwellings_a_building_could_hold_are_not_those_it_has(text):
    f = facts(text)
    assert f["units"] is None and f["unclear"] == [doubt("nombre de logements", text, lf.COULD_BE)]


@pytest.mark.parametrize("text,units", [
    ("Immeuble divisé en 4 appartements", 4), ("Ancienne ferme aménagée en 4 logements", 4),
    ("Immeuble de 3 appartements. Possibilité d'en créer un autre.", 3),
    ("Un T2 au 1er, un T3 au 2e, un commerce en RDC", None),  # two named: no count of one
    ("Un appartement de 60 m²", None),  # a flat's own ad
    ("Local commercial et possibilité de créer un logement", None),
    ("Immeuble de 3 logements.\nPossible extension", 3),  # the next sentence's possibility
    ("Résidence de 60 logements.\nImmeuble de 4 logements", 4)])  # 60: not one building's
def test_the_dwellings_a_building_has(text, units):
    assert (facts(text)["units"] or {"value": None})["value"] == units


@pytest.mark.parametrize("text,shops", [
    ("Local commercial au RDC", 1), ("Deux locaux commerciaux et un appartement", 2),
    ("Un appartement et une boutique", 1), ("Commerce au rez-de-chaussée, logement au 1er", 1),
    ("Murs commerciaux. 3 locaux commerciaux loués.", 3), ("Bail commercial en cours", 1),
    ("Proche commerces et écoles", None), ("À deux pas d'un commerce", None),
    ("Local à vélos, un bureau", None), ("Possibilité de créer un local commercial", None),
    ("Proche d'une boutique.\nDeux commerces au rdc", 2)])
def test_the_shops_sold_with_it(text, shops):
    assert (facts(text)["shops"] or {"value": None})["value"] == shops


@pytest.mark.parametrize("text,tax", [
    ("Taxes foncières : 2 200 €", 2200), ("taxe fonciére 2200 €", 2200),
    ("2 200 € de taxe foncière", 2200), ("2 200 € par an de taxe foncière", 2200),
    ("Taxe foncière : 2200", 2200), ("Taxe foncière 2200. Belle vue.", 2200),
    ("Taxe foncière 1 250,50", 1250.5), ("Taxe foncière 2025 : 2 200 €", 2200),
    ("Taxe foncière 2025", None), ("Taxe foncière 12 %", None), ("Taxe foncière 90", None),
    ("Loyer 650 € HC taxe foncière 900 €", 900),
    ("Loyer 890 €.\nDe taxe foncière, rien à dire", None),
    # The bounds: from 100 to 50 000 €, and never a year from 1990 to 2040.
    ("Taxe foncière : 100", 100), ("Taxe foncière : 50000", 50000),
    ("Taxe foncière : 1989", 1989), ("Taxe foncière : 1990", None),
    ("Taxe foncière : 2040", None), ("Taxe foncière : 2041", 2041),
    ("TF 2200", 2200), ("T.F. : 2 200", 2200), ("TF 2200 €", 2200), ("Diffusé sur tf 1200", None)])
def test_the_ways_an_ad_writes_its_tax(text, tax):
    assert (facts(text)["property_tax_annual"] or {"amount": None})["amount"] == tax


@pytest.mark.parametrize("text,works", [
    ("Toiture à prévoir", [("toiture", None)]), ("Refaire la toiture", [("toiture", None)]),
    ("La toiture est en mauvais état", [("toiture", None)]),
    ("Travaux de toiture nécessaires", [("toiture", None)]),
    ("Toiture, façade et électricité à refaire",
     [("toiture", None), ("façade", None), ("électricité", None)]),
    ("Travaux à prévoir :\n- toiture\n- façade\nChauffage gaz.",
     [("toiture", None), ("façade", None)]),
    ("À prévoir : toiture, menuiseries", [("toiture", None), ("menuiseries", None)]),
    ("Toiture refaite en 2015 et façade à refaire", [("façade", None)]),
    ("Appartement à rénover, chauffage gaz", [("travaux", None)]),
    ("Gros travaux à prévoir. Toiture à refaire.", [("toiture", None)]),
    ("Toiture à refaire (devis 15 000 €), prix 130 000 €", [("toiture", 15000)]),
    ("Prix 130 000 €, toiture à refaire", [("toiture", None)]),
    ("Toiture et façade à refaire : 20 000 €", [("toiture", 20000), ("façade", None)]),
    ("Travaux de toiture réalisés en 2020", []), ("Toiture neuve. Rien à prévoir.", []),
    ("Aucuns travaux à prévoir", []), ("Ne nécessite aucuns travaux", []),
    ("Belle toiture en ardoise", []), ("Visite à prévoir", []),
    ("Visite à prévoir.\nToiture à refaire", [("toiture", None)]),
    # A list stops at its sentence…
    ("À prévoir toiture.\nFaçade", [("toiture", None)]),
    ("Toiture, façade à refaire.\nCave saine", [("toiture", None), ("façade", None)]),
    # … unless a colon opens it, to the ad's last line.
    ("Travaux à prévoir : \nToiture, façade", [("toiture", None), ("façade", None)]),
    # Its own amount: not the rent before it, nor a deposit under 300 €.
    ("Loyer 500 €.\nToiture à refaire, 9 000 €", [("toiture", 9000)]),
    ("Loyer 500 €.\nToiture à refaire, acompte 100 €, devis 9 000 €", [("toiture", 9000)]),
    ("9 000 € de toiture à refaire", [("toiture", 9000)]),
    ("Toiture à refaire, 300 €", [("toiture", 300)]), ("Toiture à refaire, 299 €", [("toiture", None)])])
def test_the_works_an_ad_announces(text, works):
    assert [(w["what"], w["amount"]) for w in facts(text)["works"]] == works


def test_the_facts_quote_the_ad_and_say_what_to_ask():
    ad = lf.extract(None, "Taxe foncière : 2200.\nUn commerce au rdc.\nUne boutique à l'étage.\n"
                          "Travaux à prévoir")
    assert ad["property_tax_annual"] == {"amount": 2200, "quote": "Taxe foncière : 2200."}
    assert ad["shops"] == {"value": 1, "quote": "Un commerce au rdc."}  # the first of the two
    assert ad["unclear"][-1] == {"about": "travaux", "quote": "Travaux à prévoir", "reason": (
        "travaux annoncés sans montant, devis à demander")}


def test_a_count_the_ad_contradicts_is_refused():
    ad = lf.for_card(FREVENT)
    assert lf.contradiction(ad, 4, by_lots=False) == (
        f"units 4 : l'annonce vend 1 logement et 1 local commercial (« {FREVENT_SOLD} »). Passe un "
        "lot par loyer (lots), kind local pour un local commercial, source « estime » quand "
        "l'annonce ne donne pas le loyer ; si la personne a donné un autre nombre, un lot par "
        "logement, source « utilisateur »")
    assert lf.contradiction(ad, 4, by_lots=True) is None  # each lot has its source
    assert lf.contradiction(ad, 1, by_lots=False) is lf.contradiction(ad, None, False) is None
    assert lf.contradiction(None, 4, False) is None
    three = lf.for_card("Immeuble de 3 appartements et 2 locaux commerciaux")
    assert "3 logements et 2 locaux commerciaux" in (lf.contradiction(three, 4, False) or "")
    assert lf.contradiction(three, 3, False) is None
    alone = lf.for_card("Immeuble de 3 appartements")
    assert "vend 3 logements (« " in (lf.contradiction(alone, 2, False) or "")
    silent = lf.for_card("Bel immeuble")
    assert lf.contradiction(silent, 4, False) == (
        "units 4 : rien ne le prouve dans l'annonce. Relis-la : si un passage compte les "
        "logements, cite-le dans reading.units ; sinon retire units et passe property_type "
        "building, le nombre est à demander. Si la personne a donné ce nombre : un lot par "
        "logement (lots), source « utilisateur »")
    two = lf.for_card("Immeuble de 2 appartements")
    assert "vend 2 logements (« " in (lf.contradiction(two, 3, False) or "")
    assert lf.contradiction(silent, 4, True) is lf.contradiction(silent, None, False) is None
    assert lf.contradiction(silent, 1, False) is None


def test_what_the_ad_gives_a_building_and_not_a_flat():
    ad = lf.for_card(FREVENT)
    assert lf.from_ad(ad, {"property_type": "building"}) == {"units": 1, "shops": 1}
    for units in (4, 2):
        assert lf.from_ad(ad, {"units": units}) == {"shops": 1, "property_type": "building"}
    assert lf.from_ad(ad, {"units": 1}) == lf.from_ad(ad, {"property_type": "house"}) == {}
    assert lf.from_ad(None, {"property_type": "building"}) == {}
    residence = lf.for_card("T2 dans une résidence de 50 logements")
    assert lf.from_ad(residence, {"property_type": "apartment"}) == {}
    assert lf.from_ad(lf.for_card("Bel immeuble"), {"property_type": "building"}) == {}


def checks(*args, **kwargs):
    """`lf.checks`, its non-breaking spaces read as spaces."""
    return [line.replace("\u00a0", " ") for line in lf.checks(*args, **kwargs)]


def points(*args, **kwargs):
    """`lf.open_points`, the non-breaking spaces of its lines read as spaces."""
    return [(short, line.replace("\u00a0", " "))
            for short, line in lf.open_points(*args, **kwargs)]


@pytest.mark.parametrize("ad, figures, words", [
    ("Toiture à refaire", {}, ["devis de toiture"]),
    ("Électricité à refaire", {}, ["devis d'électricité"]),
    ("Isolation à prévoir", {}, ["devis d'isolation"]),
    ("Travaux à prévoir", {}, ["devis des travaux"]),
    ("Toiture à refaire, électricité à refaire", {}, ["devis des travaux"]),
    ("Toiture à refaire, devis 15 000 €", {}, ["travaux à ajouter"]),
    ("Toiture à refaire", {"works_cost": 9000}, []),
    ("Bel immeuble", {"units": 4, "property_type": "building"}, ["nombre de logements"]),
    ("Bel immeuble", {"property_type": "building"}, ["nombre de logements"]),
    ("Immeuble de 3 appartements", {"units": 4, "property_type": "building"},
     ["nombre de logements"]),
    ("Maison. Taxe foncière : 1 200 €", {"property_tax_annual": 900}, ["taxe foncière"]),
    ("Une cellule commerciale louée 550 €", {}, ["loyer du local"]),
])
def test_what_to_check_is_said_in_a_few_words(ad, figures, words):
    found = lf.open_points(lf.for_card(ad), figures)
    assert [short for short, _ in found] == words
    assert [line for _, line in found] == lf.checks(lf.for_card(ad), figures)


def test_a_check_never_breaks_inside_its_marks():
    line, = lf.checks(lf.for_card("Toiture à refaire, devis 15 000 €"), {})
    assert line.startswith("Travaux annoncés, pas comptés ici\u00a0: toiture 15\u202f000\u00a0€ («\u00a0")
    assert line.endswith("\u00a0»).")


def test_the_checks_the_card_shows():
    ad = lf.for_card(FREVENT)
    roof = ("Travaux annoncés, pas comptés ici : toiture (« Toiture à prévoir. »). Aucun montant "
            "donné : devis à demander.")
    local = {"kind": "local"}
    full = {"lots": [local], "property_tax_annual": 2200}
    assert checks(ad, full) == [roof]
    assert checks(ad, {**full, "works_cost": 15000}) == []
    assert checks(ad, {"units": 4, "property_tax_annual": 876, "works_cost": 1}) == [
        f"4 logements comptés, l'annonce en vend 1 (« {FREVENT_SOLD} »).",
        f"Local commercial compté comme un logement (« {FREVENT_SOLD} ») : son loyer dépend de "
        "son bail, à demander.",
        "Taxe foncière 876 € retenue, l'annonce donne 2\u202f200 € (« Taxe foncière : 2 200 €. »)."]
    # Within a euro, the ad's own tax; two euros apart, another one.
    assert checks(ad, {**full, "property_tax_annual": 2201}) == [roof]
    assert len(checks(ad, {**full, "property_tax_annual": 2202})) == 2
    several = lf.for_card("Toiture à refaire, façade à ravaler.\nChauffage à changer")
    assert checks(several, {}) == [
        "Travaux annoncés, pas comptés ici : toiture, façade, chauffage (« Toiture à refaire, "
        "façade à ravaler. » ; « Chauffage à changer »). Aucun montant donné : devis à demander."]
    three, two = (lf.for_card(f"Immeuble de {n} appartements") for n in (3, 2))
    assert checks(three, {"units": 2}) == [
        "2 logements comptés, l'annonce en vend 3 (« Immeuble de 3 appartements »)."]
    assert checks(two, {"units": 1}) == [
        "1 seul logement compté, l'annonce parle de 2 (« Immeuble de 2 appartements ») : vendus "
        "ensemble, c'est un immeuble."]
    silent = lf.for_card("Bel immeuble")
    assert len(checks(silent, {"units": 2})) == 1
    unsaid = ("4 logements comptés : l'annonce ne donne pas clairement leur nombre, à confirmer.")
    assert checks(silent, {"units": 4}) == [unsaid]
    assert checks(silent, {"units": 1}) == checks(silent, {"units": None}) == []
    assert checks(silent, {"units": 2, "lots": [{"kind": "logement"}]}) == []
    assert checks(None, {"units": 4}) == []  # no ad to compare with
    priced = lf.for_card("Toiture à refaire, devis 15 000 €")
    assert checks(priced, {})[0].startswith(
        "Travaux annoncés, pas comptés ici : toiture 15\u202f000 € (« ")
    assert "devis à demander" not in checks(priced, {})[0]


def test_a_rent_said_charges_included_is_not_all_income():
    said = ("Loyer charges comprises, montant des charges inconnu : compté en entier, le "
            "cash-flow est surestimé d'autant.")
    note = "Estimation Carte des loyers 2025, CC, non meublé"
    assert points(None, {}, rent_note=note) == [("charges du loyer", said)]
    assert points(None, {"rent_charges_monthly": 90}, rent_note=note) == []
    assert points(None, {"lots": [{"kind": "logement"}]}, rent_note=note) == []
    assert points(None, {}, rent_note="annonce : 460 € HC") == []


# --------------------------------------------- phrasings other ads use

@pytest.mark.parametrize("text, what", [
    ("Maison, couverture en fin de vie", ["toiture"]),
    ("Gros travaux toiture", ["toiture"]), ("Travaux (façade)", ["façade"]),
    ("Travaux isolation", ["isolation"]), ("Travaux toiture faits", []),
    ("Travaux toiture effectués en 2020", []), ("Sans travaux, toiture saine", []),
    ("Immeuble de quatre logements, façade à ravaler", ["façade"]),
])
def test_works_said_in_other_words(text, what):
    assert [w["what"] for w in lf.for_card(text)["works"]] == what


@pytest.mark.parametrize("text, shops", [
    ("Une cellule commerciale louée 550 €", 1),
    ("Deux cellules commerciales louées", 2),
    ("Deux surfaces commerciales au rdc", 2),
])
def test_a_shop_said_in_other_words(text, shops):
    assert lf.for_card(text)["shops"]["value"] == shops


def test_what_stands_today_after_a_possibility_is_counted():
    ad = lf.for_card("Immeuble avec potentiel de 5 lots, actuellement un appartement et une boutique.")
    assert (ad["units"]["value"], ad["shops"]["value"]) == (1, 1)
    # A possibility said after « actuellement » is still one.
    assert lf.for_card("Actuellement vide, possibilité de créer 4 logements")["units"] is None


def test_a_building_counted_as_one_home_is_refused():
    ad = lf.for_card("Immeuble composé de 3 appartements loués.")
    assert "units 1 : l'annonce vend 3 logements" in (lf.contradiction(ad, 1, False, "building") or "")
    assert lf.contradiction(ad, 1, False, "apartment") is None
    assert lf.contradiction(ad, 3, False, "building") is None
    assert lf.contradiction(ad, None, False, "building") is None  # the ad's count is used
    assert lf.contradiction(ad, 1, True, "building") is None


def test_a_home_whose_ad_sells_several_is_flagged_not_its_neighbours():
    ad = lf.for_card("Maison divisée en 3 appartements loués.")
    said = ["1 seul logement compté, l'annonce parle de 3 (« Maison divisée en 3 appartements "
            "loués. ») : vendus ensemble, c'est un immeuble."]
    assert checks(ad, {"units": 1, "property_type": "house"}) == said
    assert checks(ad, {"units": None, "property_type": "apartment"}) == said
    assert checks(ad, {"units": 1, "lots": [{"kind": "logement"}]}) == []
    for around in ("Bel appartement dans une résidence de 24 logements",
                   "Appartement au 2e étage d'un immeuble de 8 logements",
                   "Copropriété de 12 logements"):
        assert lf.for_card(around)["units"], around
        assert checks(lf.for_card(around), {"units": 1, "property_type": "apartment"}) == []


def test_a_building_nobody_counted_is_flagged():
    unknown = ["Nombre de logements inconnu : l'assurance et les loyers en dépendent, à demander."]
    silent = lf.for_card("Bel immeuble")
    assert checks(silent, {"units": None, "property_type": "building"}) == unknown
    assert checks(None, {"units": None, "property_type": "building"}) == unknown
    assert checks(silent, {"units": 3, "property_type": "building"}) != unknown
    assert checks(silent, {"units": None, "property_type": "building",
                           "lots": [{"kind": "logement"}]}) == []
    assert checks(silent, {"units": None, "property_type": "house"}) == []


@pytest.mark.parametrize("text, tax, charges", [
    ("Charges 90 €/mois, taxe foncière 890 €", 890, 90),
    ("Taxe foncière 890 €, charges 90 €/mois", 890, 90),
    ("Taxe foncière 75 € par mois", None, None),  # still its own month
])
def test_the_tax_beside_the_charges(text, tax, charges):
    facts = lf.extract(None, text)
    assert [f and f["amount"] for f in (facts["property_tax_annual"], facts["charges"])] == [
        tax, charges]


@pytest.mark.parametrize("text", ["T2 loué 500 €, charges 50 €", "T2 loué 500 € (charges 50 €)",
                                  "T2 loué 500 € + 50 € de charges"])
def test_a_rent_followed_by_its_charges_is_the_rent(text):
    lot, = lf.extract(None, text)["lots"]
    assert (lot["rent_monthly"], lot["charges_monthly"]) == (500, 50)


@pytest.mark.parametrize("text, what", [
    ("Maison 5 pièces, électricité à mettre aux normes", ["électricité"]),
    ("Corps de ferme à réhabiliter", ["travaux"]),
    ("Deux plateaux à aménager", ["travaux"]),
    ("Maison avec tuiles à changer", ["toiture"]),
])
def test_more_works_said_in_other_words(text, what):
    assert [w["what"] for w in lf.for_card(text)["works"]] == what


# --------------------------------------------- an ad stored in part

@pytest.mark.parametrize("text, full, cut", [
    (None, None, True), ("", 0, True), ("Immeuble de rapport", None, True),
    ("Immeuble de rapport", 0, True), ("Immeuble de rapport", 1, False), (None, 1, False),
    ("x" * 300, 0, True), ("x" * 301, 0, False), ("  " + "x" * 300 + "  ", None, True),
    ("x" * 400 + "…", 0, True), ("x" * 400 + "... ", None, True), ("x" * 400 + "…", 1, False),
])
def test_an_ad_whose_own_page_was_never_read_may_say_more(text, full, cut):
    assert lf.cut_short(text, full) is cut


def test_an_ad_read_in_part_is_the_first_thing_to_check():
    ad = {**lf.for_card("Immeuble de rapport"), "partial": True}
    assert lf.open_points(ad, {"property_type": "building"})[0][0] == "texte complet de l'annonce"
    line, homes = checks(ad, {"property_type": "building"})
    assert line.startswith("Texte de l'annonce peut-être coupé dans notre base : des travaux")
    assert homes.startswith("Nombre de logements inconnu")
