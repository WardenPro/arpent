"""`listing_facts`: the rents an ad writes, read with their passage — and the
check that keeps a lot said to come from the ad honest."""
from __future__ import annotations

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
])
def test_amounts_and_what_follows_them(text, value, basis, period):
    a, = lf.amounts(text)
    assert (a.value, a.basis, a.period) == (value, basis, period)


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
