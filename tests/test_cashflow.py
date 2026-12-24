"""rental_cashflow (tools/cashflow.py)."""
from __future__ import annotations

import re

import pytest
from hypothesis import given, settings, strategies as st

from arpent.tools import borrowing
from arpent.tools.cashflow import (
    BETTER_REGIME_EUR,
    DEFAULTS,
    MAX_LOTS,
    REGIMES,
    Lot,
    Rental,
    Tax,
    _first_year_interest,
    lots_from,
    rental_cashflow,
)
from tests.hypothesis_profiles import examples

# Every figure given, nothing left to a default: the sums can be done by hand.
BARE = {"co_ownership_annual": 0, "property_tax_annual": 600, "insurance_annual": 0,
            "management_pct": 0, "maintenance_pct": 0, "vacancy_months": 0, "unpaid_pct": 0}


# Said when the calculator does not know which state the rent is for.
UNKNOWN_STATE = ("Meublé ou non, l'état du logement n'est pas donné : les régimes de location nue "
                 "et LMNP sont comparés au même loyer, alors qu'un meublé se loue en général plus "
                 "cher.")


def run(price=100_000, rent=600, regime="micro_foncier", bracket=11, payment=400.0,
        down=None, terms=None, **home):
    return rental_cashflow(Rental(price, rent, **{**BARE, **home}), Tax(regime, bracket),
                           terms or borrowing.LoanTerms(rate_pct=3.5), down, payment)


def test_a_worked_example_can_be_checked_by_hand():
    out = run()
    a = out["annual"]
    assert a["rent"] == a["rent_collected"] == 7200
    assert a["owner_costs"] == 600 and a["loan_payments"] == 4800
    assert a["cashflow_before_tax"] == 1800
    # micro-foncier: 70 % of 7 200, taxed at 11 % + 17.2 %
    assert a["taxable_income"] == 5040
    assert a["income_tax"] == round(5040 * 0.282)
    assert a["cashflow_after_tax"] == round(1800 - 5040 * 0.282)
    m = out["monthly"]
    assert (m["rent"], m["rent_collected"], m["owner_costs"], m["loan_payment"]) == (
        600, 600, 50, 400)
    assert (m["cashflow_before_tax"], m["income_tax"], m["cashflow_after_tax"]) == (
        150, 118, 32)
    # Invested: price + 7.5 % notary fees.
    assert out["yields"] == {"gross_pct": 7.2, "net_pct": round(6600 / 1075, 2),
                             "net_after_tax_pct": round((6600 - 5040 * 0.282) / 1075, 2)}
    assert out["defaults_used"] == [] and out["tax_regime"] == "micro_foncier"
    assert out["summary"] == ("Cash-flow positif de 32 € par mois après impôt (+150 € avant "
                              "impôt), soit 379 € sur la première année.")
    assert out["warnings"] == [
        "Régime le plus favorable ici : meublé LMNP, régime réel (amortissement du bien), "
        "129 € par mois après impôt (97 € de plus) ; en meublé, le loyer et le mobilier ne "
        "sont pas ajustés."]
    assert "avis" in out["next"]


def test_vacancy_unpaid_and_owner_costs():
    out = run(vacancy_months=1, unpaid_pct=10, management_pct=8, maintenance_pct=5,
              insurance_annual=150, co_ownership_annual=300)
    collected = 600 * 11 * 0.9
    detail = out["annual"]["owner_costs_detail"]
    assert out["annual"]["rent_collected"] == round(collected)
    assert detail == {"property_tax": 600, "co_ownership": 300, "insurance": 150,
                      "management": round(collected * 0.08), "maintenance": 360}
    assert out["annual"]["owner_costs"] == round(1410 + collected * 0.08)


def test_missing_figures_take_stated_defaults_instead_of_refusing():
    out = rental_cashflow(Rental(180_000, 900), Tax(), borrowing.LoanTerms(), None, 1120)
    assert set(out["defaults_used"]) == {
        "vacancy_months", "unpaid_pct", "maintenance_pct", "management_pct",
        "insurance_annual", "co_ownership_annual", "property_tax_annual", "tax_regime",
        "tax_bracket_pct"}
    detail = out["annual"]["owner_costs_detail"]
    assert detail["property_tax"] == 900  # one month of rent
    assert detail["insurance"] == DEFAULTS["insurance_annual"]
    assert out["annual"]["rent_collected"] == round(900 * 11 * 0.97)
    assert out["tax_regime"] == "micro_foncier"
    text = " ".join(out["assumptions"])
    assert text.count("(hypothèse par défaut)") == 7
    assert "tranche 30 % (hypothèse par défaut)" in text
    assert "Taux indicatif" in text
    assert "Tranche d'imposition non donnée : 30 % retenue, à confirmer." in out["warnings"]
    assert out["summary"].startswith("Cash-flow négatif de ")
    assert "−" in out["summary"]


def test_given_figures_are_not_called_defaults():
    text = " ".join(run()["assumptions"])
    assert "hypothèse par défaut" not in text and "Taux indicatif" not in text
    assert "Mensualité donnée : 400 €" in text
    assert re.search(r"soit un prêt d'environ [\d\u202f]+ € à \d,\d\d % sur 25 ans", text)
    assert "location nue, micro-foncier (abattement 30 %), tranche 11 %" in text
    assert "prélèvements sociaux 17,2 %" in text


def test_a_given_payment_gives_back_its_loan():
    terms = borrowing.LoanTerms(rate_pct=3.5)
    per_euro = borrowing.annuity_factor(3.5, 300) + 0.003 / 12
    out = run(payment=1000, terms=terms)
    assert out["loan"] == {"amount": round(1000 / per_euro), "monthly_payment": 1000,
                           "rate_pct": 3.5, "years": 25, "source": "given"}


def test_without_a_payment_the_loan_is_the_one_the_price_asks_for():
    terms = borrowing.LoanTerms(rate_pct=3.5)
    out = run(payment=None, down=0, terms=terms)
    fin = borrowing.financing(100_000, 0, terms)
    assert out["loan"]["source"] == "computed"
    assert out["loan"]["amount"] == fin["loan_amount"]
    assert out["loan"]["monthly_payment"] == fin["monthly_payment"]
    assert "down_payment" not in out["defaults_used"]
    assumed = run(payment=None, terms=terms)
    assert "down_payment" in assumed["defaults_used"]
    assert assumed["loan"]["amount"] == borrowing.financing(100_000, 10_000, terms)["loan_amount"]
    assert any("apport de 10 % du prix (hypothèse par défaut)" in a
               for a in assumed["assumptions"])
    assert any("frais de notaire 7\u202f500 € financés." in a for a in out["assumptions"])


def test_cash_purchase_has_no_interest():
    out = run(payment=None, down=200_000, regime="reel")
    assert out["loan"]["amount"] == 0 and out["annual"]["interest_year1"] == 0
    assert out["annual"]["taxable_income"] == 7200 - 600


def test_first_year_interest_follows_the_schedule():
    loan, rate = 200_000, 3.6
    payment = loan * borrowing.annuity_factor(rate, 240)
    balance, paid = float(loan), 0.0
    for _ in range(12):
        paid += balance * 0.003
        balance -= payment - balance * 0.003
    assert _first_year_interest(loan, rate, 240) == pytest.approx(paid)
    # A loan shorter than a year: only its own instalments.
    short = loan * borrowing.annuity_factor(rate, 6)
    balance, paid = float(loan), 0.0
    for _ in range(6):
        paid += balance * 0.003
        balance -= short - balance * 0.003
    assert _first_year_interest(loan, rate, 6) == pytest.approx(paid)


def test_reel_deducts_costs_interest_and_loan_insurance():
    terms = borrowing.LoanTerms(rate_pct=3.5)
    out = run(regime="reel", payment=1000, terms=terms)
    loan = 1000 / (borrowing.annuity_factor(3.5, 300) + 0.003 / 12)
    interest = _first_year_interest(loan, 3.5, 300)
    assert out["annual"]["interest_year1"] == round(interest)
    deficit = 7200 - 600 - interest - loan * 0.003
    assert deficit < 0
    # The rent covers the interest: the whole loss comes from the 600 € of costs,
    # and comes off the other income — 11 % of it is income tax saved.
    assert -deficit < 600
    assert out["annual"]["taxable_income"] == 0
    assert out["annual"]["deficit"] == out["annual"]["deficit_on_income"] == round(-deficit)
    assert out["annual"]["income_tax"] == round(deficit * 0.11)
    assert any(w.startswith(f"Résultat fiscal négatif (−{-deficit:,.0f} €".replace(",", "\u202f"))
               for w in out["warnings"])


def test_reel_with_a_profit_is_taxed_on_it():
    out = run(regime="reel", payment=0)
    assert out["annual"]["taxable_income"] == 6600
    assert not any("négatif" in w for w in out["warnings"])


def test_lmnp_micro_takes_half():
    out = run(regime="lmnp_micro")
    assert out["annual"]["taxable_income"] == 3600
    assert any("micro-BIC" in a for a in out["assumptions"])


def test_lmnp_reel_depreciation_brings_the_result_to_zero_at_most():
    small = run(price=1_000_000, rent=600, regime="lmnp_reel", payment=0)
    assert small["annual"]["taxable_income"] == 0
    assert not any("négatif" in w for w in small["warnings"])
    assert any("réintégrés dans la plus-value" in w for w in small["warnings"])
    # 6 600 profit − (85 % × 60 000 / 30 + 7 000 / 7) = 6 600 − 2 700
    big = run(price=60_000, rent=600, regime="lmnp_reel", payment=0, furniture_cost=7000)
    assert big["annual"]["taxable_income"] == 3900
    assert big["yields"]["net_pct"] == round(6600 / (60_000 * 1.075 + 7000) * 100, 2)
    loss = run(regime="lmnp_reel", payment=0, property_tax_annual=9000)
    assert loss["annual"]["taxable_income"] == 0
    assert any("négatif (−1\u202f800 €)" in w for w in loss["warnings"])


@pytest.mark.parametrize("regime,rent,warned", [
    ("micro_foncier", 1250, False), ("micro_foncier", 1251, True),
    ("lmnp_micro", 6475, False), ("lmnp_micro", 6476, True), ("reel", 9000, False)])
def test_micro_ceilings(regime, rent, warned):
    out = run(regime=regime, rent=rent, payment=0)
    assert any("le régime micro n'est plus possible" in w for w in out["warnings"]) is warned
    # Never a headline on a regime the rents are not allowed: the réel, then.
    reel = {"micro_foncier": "reel", "lmnp_micro": "lmnp_reel"}.get(regime, regime)
    assert out["tax_regime"] == (reel if warned else regime)
    chosen, = (r for r in out["regimes"] if r["chosen"])
    assert chosen["available"] and chosen["regime"] == out["tax_regime"]
    assert chosen["cashflow_after_tax"] == out["monthly"]["cashflow_after_tax"]
    if warned:
        assert out["monthly"] == run(regime=reel, rent=rent, payment=0)["monthly"]
        ceiling = "15\u202f000 €" if regime == "micro_foncier" else "77\u202f700 €"
        assert (f"Loyers au-dessus de {ceiling} : le régime micro n'est plus possible, le calcul "
                "est fait au réel.") in out["warnings"]


def test_savings_effort_is_flagged():
    assert any("Effort d'épargne" in w for w in run(payment=600)["warnings"])
    assert not any("Effort d'épargne" in w for w in run(payment=550)["warnings"])


@pytest.mark.parametrize("kwargs", [
    {"price": 0}, {"price": float("nan")}, {"rent": -1},
    {"property_tax_annual": -1}, {"furniture_cost": float("inf")},
    {"unpaid_pct": 51}, {"maintenance_pct": -1}, {"vacancy_months": 13},
    {"vacancy_months": -0.5}])
def test_bad_rental_is_refused(kwargs):
    with pytest.raises(ValueError):
        run(**kwargs)


@pytest.mark.parametrize("kwargs", [{"regime": "sci"}, {"bracket": 20}])
def test_bad_tax_is_refused(kwargs):
    with pytest.raises(ValueError):
        run(**kwargs)
    with pytest.raises(ValueError):
        Tax(social_pct=31)


def test_edges_are_accepted():
    run(unpaid_pct=50, maintenance_pct=0, vacancy_months=12, furniture_cost=0)
    Tax(social_pct=0), Tax(social_pct=30), Tax(bracket_pct=0), Tax(bracket_pct=45)
    with pytest.raises(ValueError):
        run(payment=-1)
    with pytest.raises(ValueError):
        run(payment=float("nan"))
    assert run(payment=0)["loan"]["amount"] == 0


money = st.floats(min_value=50, max_value=5000)


@given(money, money)
@settings(max_examples=examples(100), deadline=None)
def test_a_higher_rent_never_lowers_the_cashflow(rent, more):
    low = run(rent=rent, regime="reel", bracket=30)["annual"]["cashflow_after_tax"]
    high = run(rent=rent + more, regime="reel", bracket=30)["annual"]["cashflow_after_tax"]
    assert high >= low - 1


async def test_mcp_tool_wraps_the_calculation_and_refuses_bad_input():
    from arpent import server

    out = await server.rental_cashflow(180_000, 900, monthly_payment=1120,
                                       tax_regime="lmnp_micro", tax_bracket_pct=11)
    assert out["tax_regime"] == "lmnp_micro" and out["loan"]["source"] == "given"
    computed = await server.rental_cashflow(180_000, 900, down_payment=20_000, rate_pct=3)
    assert computed["loan"]["rate_pct"] == 3 and computed["loan"]["source"] == "computed"
    for bad in ({"price": -5}, {"tax_regime": "sci"}, {"years": 40},
                {"down_payment": -1}):
        args = {"price": 180_000, "rent_monthly": 900, **bad}
        assert (await server.rental_cashflow(**args))["error"].startswith("invalid input")


def test_every_line_of_a_default_answer_is_worded():
    out = rental_cashflow(Rental(100_000, 600), Tax(), borrowing.LoanTerms(), None, None)
    loan = out["loan"]["amount"]
    assert out["assumptions"] == [
        "Vacance 1 mois par an et provision d'impayés 3 % des loyers (hypothèse par défaut).",
        "Taxe foncière 600 € par an (hypothèse par défaut).",
        "Charges de copropriété non récupérables 0 € par an (hypothèse par défaut).",
        "Assurance propriétaire non occupant 150 € par an (hypothèse par défaut).",
        "Entretien 5 % des loyers, gestion 0 % (hypothèse par défaut).",
        f"Prêt de {borrowing._eur(loan)} sur 25 ans à 3,45 %, frais de notaire 7\u202f500 € "
        "financés, apport de 10 % du prix (hypothèse par défaut).",
        "Taux indicatif : à remplacer par celui d'une banque ou d'un courtier.",
        "Fiscalité : location nue, micro-foncier (abattement 30 %) (hypothèse par défaut), "
        "tranche 30 % (hypothèse par défaut) + prélèvements sociaux 17,2 %.",
        "Première année de détention : les intérêts baissent ensuite, l'impôt au réel monte.",
    ]
    assert out["warnings"] == [
        "Effort d'épargne : le loyer ne couvre pas le crédit et les charges.",
        "Tranche d'imposition non donnée : 30 % retenue, à confirmer.",
        "Régime le plus favorable ici : meublé LMNP, régime réel (amortissement du bien), "
        "−74 € par mois après impôt (176 € de plus) ; en meublé, le loyer et le mobilier ne "
        "sont pas ajustés.",
    ]
    assert out["next"] == (
        "Ces chiffres sont un calcul, pas un avis : dis ce que tu en penses (le bien vaut-il "
        "le coup, quoi négocier, quel régime choisir) et quels chiffres réels changeraient le "
        "plus le résultat.")


@pytest.mark.parametrize("left_out,line", [
    ("vacancy_months", 0), ("unpaid_pct", 0), ("maintenance_pct", 4), ("management_pct", 4)])
def test_one_default_is_enough_to_tag_its_line(left_out, line):
    out = run(**{left_out: None})
    assert out["defaults_used"] == [left_out]
    assert out["assumptions"][line].endswith(" (hypothèse par défaut).")


def test_warnings_are_worded():
    # No loan: the 1 800 € loss is all costs, imputed on the other income at 11 %.
    reel = run(regime="reel", payment=0, property_tax_annual=9000)
    assert reel["warnings"][0] == (
        "Résultat fiscal négatif (−1\u202f800 €) : déficit foncier, dont 1\u202f800 € imputés "
        "sur le revenu global, soit 198 € d'impôt sur le revenu en moins à la tranche 11 % "
        "(comptés ici, rendus à la déclaration de l'année suivante ; le bien doit rester "
        "loué jusqu'au 31 décembre de la 3e année après).")
    assert reel["annual"]["income_tax"] == -198
    lmnp = run(regime="lmnp_reel", payment=0)
    assert lmnp["warnings"] == ["LMNP au réel : depuis 2025, les amortissements déduits sont "
                                "réintégrés dans la plus-value à la revente.", UNKNOWN_STATE]
    loss = run(regime="lmnp_reel", payment=0, property_tax_annual=9000)
    assert loss["warnings"][0] == (
        "Résultat fiscal négatif (−1\u202f800 €) : impôt nul, et ce déficit est reportable sur "
        "les revenus de location meublée des 10 années suivantes — gain non compté ici.")
    assert loss["annual"]["income_tax"] == 0


def test_rounding_of_rate_and_yield():
    out = run(price=70_000, terms=borrowing.LoanTerms(rate_pct=3.456))
    assert out["loan"]["rate_pct"] == 3.46
    assert out["yields"]["gross_pct"] == 10.29


def test_a_break_even_is_not_called_negative():
    def after(payment):
        return rental_cashflow(Rental(100_000, 600, **BARE),
                               Tax("micro_foncier", 0, social_pct=0),
                               borrowing.LoanTerms(rate_pct=3.5), None, payment)
    assert after(550)["annual"]["cashflow_after_tax"] == 0
    assert after(550)["summary"].startswith("Cash-flow positif de 0 €")
    assert after(549.99)["summary"].startswith("Cash-flow positif de 0 €")
    assert after(550.01)["summary"].startswith("Cash-flow négatif de 0 €")


def test_a_price_under_one_euro_is_still_a_price():
    assert run(price=0.5, payment=0)["yields"]["gross_pct"] > 0


@pytest.mark.parametrize("kwargs,message", [
    ({"price": 0}, "price doit être un montant positif"),
    ({"property_tax_annual": -1}, "property_tax_annual doit être un montant positif ou nul"),
    ({"unpaid_pct": 51}, "unpaid_pct entre 0 et 50 %"),
    ({"vacancy_months": 13}, "vacancy_months entre 0 et 12"),
    ({"regime": "sci"},
     "régime inconnu : sci (micro_foncier, reel, lmnp_micro, lmnp_reel)"),
    ({"bracket": 20}, "tranche d'imposition : 0, 11, 30, 41 ou 45"),
    ({"payment": -1}, "monthly_payment doit être un montant positif ou nul"),
])
def test_refusals_say_why(kwargs, message):
    with pytest.raises(ValueError) as e:
        run(**kwargs)
    assert str(e.value) == message


def test_social_levies_refusal_says_why():
    with pytest.raises(ValueError) as e:
        Tax(social_pct=31)
    assert str(e.value) == "prélèvements sociaux entre 0 et 30 %"


def test_assumptions_write_french_decimals():
    home = Rental(150_000, 800, vacancy_months=1.5, unpaid_pct=2.5)
    text = " ".join(rental_cashflow(home, Tax(), borrowing.LoanTerms(rate_pct=3.2))["assumptions"])
    assert "Vacance 1,5 mois" in text and "impayés 2,5 %" in text
    assert "à 3,20 %" in text and "17,2 %" in text


# ------------------------------------------------- rent charges, whole building


def test_charges_inside_the_rent_are_taken_out_before_anything():
    """« 410 € HC + 625 € CC » summed to 1 035 €: the 55 € of charges pay the
    tenant's own bills, they are no income — nor a yield, nor a taxe foncière."""
    out = run(rent=1035, rent_charges_monthly=55, property_tax_annual=None)
    same = run(rent=980, property_tax_annual=None)
    for key in ("cashflow_before_tax", "cashflow_after_tax", "income_tax", "rent"):
        assert out["monthly"][key] == same["monthly"][key]
    assert out["yields"] == same["yields"]
    assert out["annual"]["owner_costs_detail"]["property_tax"] == 980
    assert (out["monthly"]["rent_charges"], same["monthly"]["rent_charges"]) == (55, 0)
    assert out["assumptions"][0] == ("Loyer 1\u202f035 € charges comprises, dont 55 € de "
                                     "charges récupérables retirées : 980 € hors charges retenus.")
    assert not same["assumptions"][0].startswith("Loyer")


@pytest.mark.parametrize("charges", [-1, 600, 601, float("nan"), float("inf")])
def test_charges_must_fit_inside_the_rent(charges):
    with pytest.raises(ValueError) as refused:
        Rental(100_000, 600, rent_charges_monthly=charges)
    assert str(refused.value) == ("rent_charges_monthly : les charges comprises dans le loyer, "
                                  "entre 0 et le loyer")


def test_zero_charges_change_nothing():
    assert run(rent_charges_monthly=0) == {**run(), "monthly": {**run()["monthly"]}}
    assert Rental(100_000, 600, rent_charges_monthly=599.99).rent_hc == pytest.approx(0.01)


def test_a_whole_building_has_a_building_insurance_and_upkeep():
    out = rental_cashflow(Rental(165_000, 1335, units=3), Tax("reel", 30),
                          borrowing.LoanTerms(), None, None)
    flat = rental_cashflow(Rental(165_000, 1335), Tax("reel", 30),
                           borrowing.LoanTerms(), None, None)
    detail = out["annual"]["owner_costs_detail"]
    assert detail["insurance"] == 3 * DEFAULTS["building_insurance_per_unit"] == 600
    assert detail["maintenance"] == round(1335 * 12 * 0.08)
    assert flat["annual"]["owner_costs_detail"]["insurance"] == 150
    assert out["monthly"]["cashflow_after_tax"] < flat["monthly"]["cashflow_after_tax"]
    assert out["defaults_used"] == flat["defaults_used"]
    assert out["assumptions"][1:5] == [
        "Taxe foncière 1\u202f335 € par an (hypothèse par défaut).",
        "Immeuble entier de 3 logements : pas de copropriété, le gros entretien des parties "
        "communes (toiture, façade, réseaux) est compté dans l'entretien.",
        "Assurance de l'immeuble 600 € par an (hypothèse par défaut).",
        "Entretien 8 % des loyers, gestion 0 % (hypothèse par défaut).",
    ]


def test_a_building_keeps_the_figures_the_person_gave():
    out = run(units=2, co_ownership_annual=400, insurance_annual=900, maintenance_pct=6)
    detail = out["annual"]["owner_costs_detail"]
    assert (detail["co_ownership"], detail["insurance"], detail["maintenance"]) == (400, 900, 432)
    assert out["defaults_used"] == []
    assert out["assumptions"][2:5] == [
        "Charges de copropriété non récupérables 400 € par an.",
        "Assurance de l'immeuble 900 € par an.",
        "Entretien 6 % des loyers, gestion 0 %.",
    ]


def test_one_dwelling_is_not_a_building():
    assert run(units=1) == run()
    assert not Rental(1, 1, units=1).building and Rental(1, 1, units=2).building


@pytest.mark.parametrize("units", [0, 51, 2.5, -3])
def test_units_are_a_count_of_dwellings(units):
    with pytest.raises(ValueError) as refused:
        Rental(100_000, 600, units=units)
    assert str(refused.value) == "units : nombre de logements, entier entre 1 et 50"


def test_fifty_dwellings_are_still_a_building():
    assert Rental(100_000, 600, units=50).dwellings == 50
    assert Rental(100_000, 600, units=3.0).dwellings == 3 and Rental(1, 1).dwellings == 1


async def test_mcp_tool_takes_the_charges_and_the_building():
    from arpent import server
    out = await server.rental_cashflow(price=165_000, rent_monthly=1335,
                                       rent_charges_monthly=55, units=3)
    assert out["monthly"]["rent"] == 1280
    assert out["annual"]["owner_costs_detail"]["insurance"] == 600


# ------------------------------------------------------------ regimes compared


def test_every_regime_is_computed_on_the_same_figures():
    out = run(regime="reel", bracket=30, payment=400.0, property_tax_annual=600)
    by = {r["regime"]: r for r in out["regimes"]}
    assert list(by) == ["micro_foncier", "reel", "lmnp_micro", "lmnp_reel"]
    assert [r["chosen"] for r in out["regimes"]] == [False, True, False, False]
    assert all(r["label"] == REGIMES[n] and r["available"] for n, r in by.items())
    assert [r["short"] for r in out["regimes"]] == ["nu micro", "nu réel", "LMNP micro",
                                                     "LMNP réel"]
    m = out["monthly"]
    assert (by["reel"]["income_tax"], by["reel"]["cashflow_after_tax"]) == (
        m["income_tax"], m["cashflow_after_tax"])
    for name, r in by.items():
        alone = run(regime=name, bracket=30, payment=400.0, property_tax_annual=600)["monthly"]
        assert (r["income_tax"], r["cashflow_after_tax"]) == (
            alone["income_tax"], alone["cashflow_after_tax"])
        assert r["cashflow_after_tax"] == m["cashflow_before_tax"] - r["income_tax"] or abs(
            r["cashflow_after_tax"] - (m["cashflow_before_tax"] - r["income_tax"])) <= 1


def test_a_micro_regime_at_its_ceiling_is_still_available():
    # 1 250 € × 12, nothing vacant nor unpaid: exactly the 15 000 € of micro-foncier.
    at = {r["regime"]: r["available"] for r in run(rent=1250)["regimes"]}
    over = {r["regime"]: r["available"] for r in run(rent=1250.01)["regimes"]}
    assert at["micro_foncier"] and not over["micro_foncier"]


def test_a_micro_regime_over_its_ceiling_is_not_available_nor_advised():
    out = run(rent=1400, regime="reel", bracket=45, payment=0.0, property_tax_annual=0)
    by = {r["regime"]: r for r in out["regimes"]}
    assert not by["micro_foncier"]["available"] and by["lmnp_micro"]["available"]
    assert not any("micro-foncier" in w for w in out["warnings"])


def test_a_better_regime_is_said_only_from_ten_euros_a_month():
    # Micro-foncier on 7 200 € at 0 %: 5 040 × 17,2 % = 72 €/month; réel with every
    # cost given is lower, LMNP réel zero: the gain is the whole tax.
    out = run(regime="lmnp_reel", payment=0.0)
    assert not any(w.startswith("Régime le plus favorable") for w in out["warnings"])
    near = run(regime="reel", bracket=0, payment=0.0, property_tax_annual=6900)
    by = {r["regime"]: r["cashflow_after_tax"] for r in near["regimes"]}
    gain = max(by.values()) - by["reel"]
    assert gain < BETTER_REGIME_EUR
    assert not any(w.startswith("Régime le plus favorable") for w in near["warnings"])


@pytest.mark.parametrize("monthly_tax,said", [(10, True), (9, False)])
def test_a_better_regime_is_said_from_exactly_ten_euros(monthly_tax, said):
    # Costs eat the rent: réel pays nothing; micro-foncier pays 70 % × 7 200 € at
    # the levies chosen so that its tax is `monthly_tax` € a month.
    social = monthly_tax * 12 / 5040 * 100
    out = rental_cashflow(Rental(100_000, 600, **{**BARE, "property_tax_annual": 7200}),
                          Tax("micro_foncier", 0, social_pct=social),
                          borrowing.LoanTerms(rate_pct=3.5), None, 0.0)
    assert out["monthly"]["income_tax"] == monthly_tax
    best = [w for w in out["warnings"] if w.startswith("Régime le plus favorable")]
    assert bool(best) is said


def test_a_better_unfurnished_regime_has_no_furniture_note():
    # Costs eat the whole rent: réel and LMNP réel both pay nothing, and the
    # unfurnished let, listed first, is the one advised.
    out = run(regime="micro_foncier", bracket=30, payment=0.0, property_tax_annual=7200)
    best = [w for w in out["warnings"] if w.startswith("Régime le plus favorable")]
    assert best == ["Régime le plus favorable ici : location nue, régime réel (charges et "
                    "intérêts déduits), 0 € par mois après impôt (198 € de plus)."]


# ------------------------------------------------------------- houses, works


def test_a_house_has_no_co_ownership_but_its_own_insurance_and_upkeep():
    out = rental_cashflow(Rental(150_000, 900, property_type="house"), Tax("reel", 30),
                          borrowing.LoanTerms(), None, None)
    flat = rental_cashflow(Rental(150_000, 900), Tax("reel", 30),
                           borrowing.LoanTerms(), None, None)
    detail = out["annual"]["owner_costs_detail"]
    assert detail["insurance"] == DEFAULTS["house_insurance_annual"] == 250
    assert detail["maintenance"] == round(900 * 12 * 0.10) == 1080
    assert detail["co_ownership"] == 0
    assert out["property_type"] == "house" and flat["property_type"] == "apartment"
    assert out["defaults_used"] == flat["defaults_used"]
    assert out["monthly"]["cashflow_after_tax"] < flat["monthly"]["cashflow_after_tax"]
    assert out["assumptions"][1:5] == [
        "Taxe foncière 900 € par an (hypothèse par défaut).",
        "Maison : pas de copropriété, mais le propriétaire porte toiture, façade et "
        "extérieurs : assurance propriétaire non occupant d'une maison et entretien plus "
        "élevés qu'en appartement.",
        "Assurance propriétaire non occupant (maison) 250 € par an (hypothèse par défaut).",
        "Entretien 10 % des loyers, gestion 0 % (hypothèse par défaut).",
    ]


def test_a_house_keeps_the_figures_the_person_gave():
    out = run(property_type="house", co_ownership_annual=120, insurance_annual=400,
              maintenance_pct=6)
    detail = out["annual"]["owner_costs_detail"]
    assert (detail["co_ownership"], detail["insurance"], detail["maintenance"]) == (120, 400, 432)
    assert out["assumptions"][2:5] == [
        "Charges de copropriété non récupérables 120 € par an.",
        "Assurance propriétaire non occupant (maison) 400 € par an.",
        "Entretien 6 % des loyers, gestion 0 %.",
    ]


def test_the_property_type_agrees_with_the_units():
    assert run(property_type="apartment") == {**run(), "property_type": "apartment"}
    assert run(property_type="building", units=3) == run(units=3)
    assert Rental(1, 1, units=3).kind == "building" and Rental(1, 1).kind == "apartment"
    assert Rental(1, 1, property_type="house").kind == "house"
    assert not Rental(1, 1, property_type="house").building


@pytest.mark.parametrize("kwargs,message", [
    ({"property_type": "parking"},
     "property_type inconnu : parking (apartment, house, building)"),
    ({"property_type": "house", "units": 2},
     "units 2 avec property_type house : plusieurs logements vendus ensemble, "
     "c'est property_type building"),
    ({"property_type": "apartment", "units": 4},
     "units 4 avec property_type apartment : plusieurs logements vendus ensemble, "
     "c'est property_type building"),
    ({"works_cost": -1}, "works_cost doit être un montant positif ou nul"),
    ({"works_cost": float("nan")}, "works_cost doit être un montant positif ou nul"),
])
def test_bad_property_type_or_works_say_why(kwargs, message):
    with pytest.raises(ValueError) as e:
        Rental(100_000, 600, **kwargs)
    assert str(e.value) == message


def test_works_go_into_the_loan_or_the_down_payment():
    terms = borrowing.LoanTerms(rate_pct=3.5)
    financed = run(payment=None, down=0, terms=terms, works_cost=20_000)
    assert financed["loan"]["amount"] == borrowing.financing(
        100_000, 0, terms, works=20_000)["loan_amount"]
    cash = rental_cashflow(Rental(100_000, 600, **BARE, works_cost=20_000), Tax("reel", 11),
                           terms, 0, None, works_financed=False)
    assert cash["loan"]["amount"] == borrowing.financing(100_000, 0, terms)["loan_amount"]
    assert cash["works"] == {"cost": 20_000, "financed": False, "tax": "deducted"}
    # Either way, the investment is price + 7.5 % notary + works.
    for out in (financed, cash):
        assert out["yields"]["net_pct"] == round(6600 / 127_500 * 100, 2)
    assert financed["yields"]["gross_pct"] == 7.2  # the rent over the price alone
    assert "works" not in run()


def test_works_are_deducted_the_first_year_in_reel():
    """No loan: 7 200 € of rent − 600 € of taxe foncière − 10 000 € of works is a
    3 400 € loss, all of it costs, so all of it off the other income: 30 % saved."""
    out = run(regime="reel", bracket=30, payment=0, works_cost=10_000)
    a = out["annual"]
    assert (a["taxable_income"], a["deficit"], a["deficit_on_income"]) == (0, 3400, 3400)
    assert a["income_tax"] == -1020
    assert a["cashflow_before_tax"] == 6600 and a["cashflow_after_tax"] == 7620
    assert out["monthly"]["income_tax"] == -85
    assert out["works"]["tax"] == "deducted"
    by = {r["regime"]: r for r in out["regimes"]}
    assert by["reel"]["income_tax"] == -85 and by["reel"]["cashflow_after_tax"] == 635


def test_the_loss_off_the_other_income_stops_at_10_700_euros():
    """30 000 € of works: a 23 400 € loss, 10 700 € off the other income, the rest
    carried forward; the doubled ceiling of energy works is said, not counted."""
    out = run(regime="reel", bracket=30, payment=0, works_cost=30_000)
    a = out["annual"]
    assert (a["deficit"], a["deficit_on_income"], a["income_tax"]) == (23_400, 10_700, -3210)
    assert out["warnings"][:2] == [
        "Résultat fiscal négatif (−23\u202f400 €) : déficit foncier, dont 10\u202f700 € imputés "
        "sur le revenu global, soit 3\u202f210 € d'impôt sur le revenu en moins à la tranche "
        "30 % (comptés ici, rendus à la déclaration de l'année suivante ; le bien doit rester "
        "loué jusqu'au 31 décembre de la 3e année après) ; le reste (12\u202f700 €) se reporte "
        "sur les revenus fonciers des 10 années suivantes, gain non compté ici.",
        "Plafond de 10\u202f700 € retenu : il passe à 21\u202f400 € si les travaux font passer "
        "le DPE de E, F ou G à A, B, C ou D (dépenses payées en 2026 ou 2027, loi de finances "
        "pour 2026) — à vérifier avec l'audit énergétique.",
    ]
    # The same loss without works: the ceiling, but no word of energy works.
    taxed = run(regime="reel", bracket=30, payment=0, property_tax_annual=30_600)
    assert taxed["annual"]["deficit_on_income"] == 10_700
    assert not any("DPE" in w for w in taxed["warnings"])


def test_the_interest_part_of_the_loss_stays_on_the_rents():
    """Interest above the rent: only the other costs (600 € + 5 000 € of works)
    come off the other income, whatever the size of the loss."""
    out = run(regime="reel", bracket=30, payment=3000, works_cost=5000)
    a = out["annual"]
    assert a["interest_year1"] > 7200
    assert a["deficit"] > 5600 and a["deficit_on_income"] == 5600
    assert a["income_tax"] == -1680


def test_works_are_depreciated_in_lmnp_reel():
    # 6 600 profit − (85 % × 60 000 / 30 + 7 000 / 7 + 15 000 / 15) = 6 600 − 3 700
    out = run(price=60_000, rent=600, regime="lmnp_reel", payment=0, furniture_cost=7000,
              works_cost=15_000)
    assert out["annual"]["taxable_income"] == 2900
    assert out["works"]["tax"] == "depreciated"
    assert out["annual"]["deficit_on_income"] == 0
    # Never a loss from depreciation, works included.
    big = run(regime="lmnp_reel", payment=0, works_cost=500_000)
    assert big["annual"]["taxable_income"] == 0 and big["annual"]["deficit"] == 0


@pytest.mark.parametrize("regime", ["micro_foncier", "lmnp_micro"])
def test_works_change_no_tax_in_a_micro_regime(regime):
    out, plain = run(regime=regime, works_cost=20_000), run(regime=regime)
    assert out["annual"]["income_tax"] == plain["annual"]["income_tax"]
    assert out["works"]["tax"] == "none"
    # A micro regime has no loss, so nothing comes off the other income.
    assert out["annual"]["deficit"] == out["annual"]["deficit_on_income"] == 0


@pytest.mark.parametrize("regime,financed,payment,first,after", [
    ("reel", True, None,
     "Travaux à l'achat 20\u202f000 €, financés par le prêt, comptés dans l'investissement ; "
     "supposés d'entretien, de réparation ou d'amélioration (rénovation énergétique "
     "comprise), donc déduits en entier des loyers de la première année ; un agrandissement "
     "ou une reconstruction ne se déduirait pas.",
     "Les années suivantes, plus de travaux à déduire : l'impôt remonte, et le déficit non "
     "imputé sur le revenu global s'impute sur les loyers des 10 années suivantes."),
    ("lmnp_reel", False, None,
     "Travaux à l'achat 20\u202f000 €, payés comptant, en plus de l'apport, comptés dans "
     "l'investissement ; amortis sur 15 ans en LMNP au réel (1\u202f333 € par an), sans créer "
     "de déficit.",
     "Les années suivantes, l'amortissement des travaux continue 15 ans ; la part non déduite "
     "faute de bénéfice se reporte sans limite de durée."),
    ("micro_foncier", True, 400.0,
     "Travaux à l'achat 20\u202f000 €, financés par le prêt (supposés compris dans la "
     "mensualité donnée), comptés dans l'investissement ; sans effet sur l'impôt en régime "
     "micro : l'abattement forfaitaire couvre tout.",
     "Au réel, ces travaux seraient déduits (location nue) ou amortis (LMNP) : voir la "
     "comparaison des régimes."),
])
def test_the_works_are_worded(regime, financed, payment, first, after):
    out = rental_cashflow(Rental(100_000, 600, **BARE, works_cost=20_000), Tax(regime, 11),
                          borrowing.LoanTerms(rate_pct=3.5), 0, payment,
                          works_financed=financed)
    lines = out["assumptions"]
    at = lines.index(first)
    assert lines[at + 1] == after
    assert lines[at + 2].startswith("Première année de détention")
    assert lines[at - 1].startswith("Fiscalité :")


def test_the_worked_house_example():
    """150 000 € house let 900 € HC, 20 000 € of works in the loan, location nue
    au réel at 30 %: the works make a loss, 10 700 € of it off the other income."""
    out = rental_cashflow(Rental(150_000, 900, property_type="house", works_cost=20_000),
                          Tax("reel", 30), borrowing.LoanTerms(), None, None)
    terms = borrowing.LoanTerms()
    assert out["loan"]["amount"] == borrowing.financing(
        150_000, 15_000, terms, works=20_000)["loan_amount"]
    a = out["annual"]
    assert a["deficit_on_income"] == 10_700 and a["income_tax"] == -3210
    assert a["cashflow_after_tax"] == a["cashflow_before_tax"] + 3210
    assert out["yields"]["net_pct"] == round(
        (a["rent_collected"] - a["owner_costs"]) / (150_000 * 1.075 + 20_000) * 100, 2)


async def test_mcp_tool_takes_a_house_and_its_works():
    from arpent import server
    out = await server.rental_cashflow(price=150_000, rent_monthly=900, property_type="house",
                                       works_cost=20_000, works_financed=False,
                                       tax_regime="reel", tax_bracket_pct=30)
    assert out["works"] == {"cost": 20_000, "financed": False, "tax": "deducted"}
    assert out["annual"]["owner_costs_detail"]["insurance"] == 250
    bad = await server.rental_cashflow(price=150_000, rent_monthly=900, property_type="villa")
    assert bad["error"].startswith("invalid input: property_type inconnu")


def test_the_location_playbook_says_when_to_pass_a_house_and_works():
    from arpent import playbook
    sheet = playbook.PLAYBOOKS["location"]
    assert 'property_type="house"' in sheet and "works_cost" in sheet
    assert "DPE G" in sheet and "2028" in sheet


def test_the_summary_signs_the_cashflow_before_tax():
    """Négatif after tax, positive before: « (241 € avant impôt) » read as a loss."""
    def summary(payment):
        return run(regime="micro_foncier", bracket=45, payment=payment)["summary"]
    assert "(+80 € avant impôt)" in summary(470.0) and summary(470.0).startswith(
        "Cash-flow négatif")
    assert "(−100 € avant impôt)" in summary(650.0)
    assert "(0 € avant impôt)" in summary(550.0) and "(0 € avant impôt)" in summary(550.4)
    assert "(+1 € avant impôt)" in summary(549.4)


# --------------------------------------------------------------- lots

MULHOUSE_LOTS = [
    {"kind": "logement", "label": "T2 (RDC)", "rent_monthly": 300, "source": "annonce",
     "quote": "loué 300 € HC"},
    {"kind": "logement", "label": "T3 (1er étage)", "rent_monthly": 410, "charges_monthly": 30,
     "source": "annonce", "quote": "loué 410 € HC + 30 € de charges", "basis": "hc"},
    {"kind": "logement", "label": "T3 (2e étage)", "rent_monthly": 585, "charges_monthly": 40,
     "source": "estime"},
    *({"kind": "garage", "label": f"garage {n}/3", "rent_monthly": 50, "source": "annonce",
       "quote": "3 garages loués 50 € chacun"} for n in (1, 2, 3)),
]


def test_lots_make_the_rent_hors_charges_and_the_charges():
    lots = lots_from(MULHOUSE_LOTS)
    home = Rental.from_lots(165_000, lots)
    assert home.rent_hc == 1445 and home.rent_charges_monthly == 70 and home.units == 3
    out = rental_cashflow(home, Tax("reel", 30), borrowing.LoanTerms())
    same = rental_cashflow(Rental(165_000, 1515, rent_charges_monthly=70, units=3),
                           Tax("reel", 30), borrowing.LoanTerms())
    assert out["monthly"] == same["monthly"] and out["regimes"] == same["regimes"]
    assert out["monthly"]["rent"] == 1445 and out["monthly"]["rent_charges"] == 70
    assert out["lots"][1] == {"kind": "logement", "label": "T3 (1er étage)", "rent_monthly": 410,
                              "charges_monthly": 30, "source": "annonce",
                              "quote": "loué 410 € HC + 30 € de charges"}
    assert out["lots"][2]["quote"] is None and "lots" not in same
    assert out["assumptions"][0] == (
        "Loyers par lot : T2 (RDC) 300 € (annonce), T3 (1er étage) 410 € (annonce), "
        "T3 (2e étage) 585 € (estimé), garage 1/3 50 € (annonce), garage 2/3 50 € (annonce), "
        "garage 3/3 50 € (annonce) — 1\u202f445 € hors charges par mois, plus 70 € de charges "
        "récupérables payées par les locataires, qui ne sont pas un revenu.")
    assert not any(a.startswith("Loyer 1") for a in out["assumptions"])
    assert "Loyers estimés, pas lus dans l'annonce : T3 (2e étage) 585 € — à confirmer par un " \
        "bail ou une agence." in out["warnings"]


def test_lots_without_charges_and_the_units_given():
    home = Rental.from_lots(90_000, (Lot("logement", 500, "utilisateur"),
                                     Lot("garage", 60, "annonce", label=None)))
    assert home.rent_charges_monthly is None and home.units is None and not home.building
    out = rental_cashflow(home, Tax(), borrowing.LoanTerms())
    assert out["assumptions"][0] == ("Loyers par lot : logement 500 € (donné), garage 60 € "
                                     "(annonce) — 560 € hors charges par mois.")
    assert not any(w.startswith("Loyers estimés") for w in out["warnings"])
    guessed = Rental.from_lots(90_000, (Lot("logement", 500, "estime", label="T2"),
                                        Lot("garage", 60, "annonce"),
                                        Lot("garage", 55, "estime")))
    warnings = rental_cashflow(guessed, Tax(), borrowing.LoanTerms())["warnings"]
    assert ("Loyers estimés, pas lus dans l'annonce : T2 500 €, garage 55 € — à confirmer par "
            "un bail ou une agence.") in warnings
    two = (Lot("logement", 400, "utilisateur"), Lot("logement", 400, "utilisateur"))
    assert Rental.from_lots(90_000, two).units == 2
    assert Rental.from_lots(90_000, two, units=4).units == 4


ESTIMATED = {"kind": "logement", "rent_monthly": 400, "source": "estime"}
NO_RENT = ("lot 1 : rent_monthly (hors charges) est obligatoire — un loyer CC : passe son hors "
           "charges et ses charges en charges_monthly")


@pytest.mark.parametrize("raw,why", [
    (None, "lots : une liste d'au moins un lot"),
    ([], "lots : une liste d'au moins un lot"),
    ([ESTIMATED] * (MAX_LOTS + 1), f"lots : {MAX_LOTS} au plus"),
    (["T2"], "lot 1 : un objet {kind, rent_monthly, source, …}"),
    ([{"kind": "logement", "source": "estime"}], NO_RENT),
    ([{**ESTIMATED, "rent_monthly": True}], NO_RENT),
    ([{**ESTIMATED, "rent_monthly": "400"}], NO_RENT),
    ([ESTIMATED, {**ESTIMATED, "charges_monthly": "30"}],
     "lot 2 : charges_monthly doit être un montant"),
    ([{**ESTIMATED, "charges_monthly": False}], "lot 1 : charges_monthly doit être un montant"),
    ([{**ESTIMATED, "kind": "cellier"}], "lot 1 : kind : logement | garage | local | autre"),
    ([{"rent_monthly": 400, "source": "estime"}],
     "lot 1 : kind : logement | garage | local | autre"),
    ([{**ESTIMATED, "source": "agence"}], "lot 1 : source : annonce | estime | utilisateur"),
    ([{"kind": "logement", "rent_monthly": 400}],
     "lot 1 : source : annonce | estime | utilisateur"),
    ([{**ESTIMATED, "rent_monthly": 0}],
     "lot 1 : rent_monthly : le loyer hors charges du lot, un montant positif"),
    ([{**ESTIMATED, "rent_monthly": float("nan")}],
     "lot 1 : rent_monthly : le loyer hors charges du lot, un montant positif"),
    ([{**ESTIMATED, "charges_monthly": -1}], "lot 1 : charges_monthly : un montant positif ou nul"),
    ([{**ESTIMATED, "charges_monthly": float("inf")}],
     "lot 1 : charges_monthly : un montant positif ou nul"),
])
def test_bad_lots_say_which_and_why(raw, why):
    with pytest.raises(ValueError) as e:
        lots_from(raw)
    assert str(e.value) == why


def test_as_many_lots_as_allowed_and_a_symbolic_rent():
    """30 lots pass, and a rent of 1 € (« loyer symbolique ») is a rent; the
    charges may be omitted, or written as an integer."""
    lots = lots_from([{**ESTIMATED, "rent_monthly": 1}] * MAX_LOTS)
    assert len(lots) == MAX_LOTS and lots[0].rent_monthly == 1
    lot, = lots_from([{**ESTIMATED, "charges_monthly": 30}])
    assert lot == Lot("logement", 400.0, "estime", 30.0)


def test_a_lot_as_the_cashflow_shows_it():
    lot = Lot("garage", 610 / 12, "annonce", 25 / 3, "garage", "Garage loué 610 € par an")
    assert lot.as_dict() == {"kind": "garage", "label": "garage", "rent_monthly": 50.83,
                             "charges_monthly": 8.33, "source": "annonce",
                             "quote": "Garage loué 610 € par an"}


def test_lot_texts_are_cut_and_blanks_dropped():
    lot, = lots_from([{"kind": "autre", "rent_monthly": 20, "source": "annonce",
                       "label": "L" * 80, "quote": "  Q" * 300}])
    assert lot.label == "L" * 60 and len(lot.quote) == 400 and lot.charges_monthly == 0
    lot, = lots_from([{"kind": "autre", "rent_monthly": 20, "source": "annonce",
                       "label": "   ", "quote": " "}])
    assert lot.label is None and lot.quote is None and lot.name == "autre"


def test_from_lots_refuses_charges_twice_and_no_lot():
    with pytest.raises(ValueError, match="avec lots, les charges vont dans chaque lot"):
        Rental.from_lots(90_000, lots_from(MULHOUSE_LOTS), rent_charges_monthly=55)
    with pytest.raises(ValueError) as e:
        Rental.from_lots(90_000, ())
    assert str(e.value) == "lots : au moins un lot"
    home = Rental.from_lots(90_000, lots_from(MULHOUSE_LOTS), rent_charges_monthly=None)
    assert home.rent_charges_monthly == 70


AD = "Immeuble de rapport\nT2 loué 300 € HC.\n3 garages loués 50 € chacun."


async def test_the_mcp_tool_takes_lots_checked_against_the_ad(monkeypatch):
    from arpent import server
    from arpent.tools import cache_search

    asked = []

    def texts(ids):
        asked.append(ids)
        return {"m1": AD} if ids == ["m1"] else {}

    monkeypatch.setattr(cache_search, "texts", texts)
    lots = [{"kind": "logement", "label": "T2", "rent_monthly": 300, "source": "annonce",
             "quote": "T2 loué 300 € HC"},
            {"kind": "garage", "rent_monthly": 50, "source": "annonce",
             "quote": "3 garages loués 50 € chacun"},
            {"kind": "logement", "label": "T3", "rent_monthly": 500, "source": "estime"}]
    out = await server.rental_cashflow(120_000, lots=lots, listing_id="m1")
    assert out["monthly"]["rent"] == 850 and len(out["lots"]) == 3
    assert out["listing_id"] == "m1" and asked == [["m1"]]
    assert "units" not in out and "Immeuble entier de 2 logements" in " ".join(out["assumptions"])

    bad = [{**lots[0], "rent_monthly": 850}]
    refused = await server.rental_cashflow(120_000, lots=bad, listing_id="m1")
    assert refused["error"].startswith("invalid lots: lot 1 (T2) : aucun montant")
    gone = await server.rental_cashflow(120_000, lots=lots, listing_id="zz")
    assert "annonce zz introuvable dans le cache" in gone["error"]
    for args in ({"rent_monthly": 850, "lots": lots}, {}):
        error = (await server.rental_cashflow(120_000, **args))["error"]
        assert error.startswith("invalid input: rent_monthly ou lots")
    assert (await server.rental_cashflow(120_000, lots=[{"kind": "x"}]))["error"].startswith(
        "invalid input: lot 1 : rent_monthly")
    twice = await server.rental_cashflow(120_000, lots=lots[2:], rent_charges_monthly=40)
    assert "avec lots, les charges vont dans chaque lot" in twice["error"]
    plain = await server.rental_cashflow(120_000, 850)
    assert "lots" not in plain and "listing_id" not in plain

    def broken(ids):
        raise RuntimeError("no listings.db")

    monkeypatch.setattr(cache_search, "texts", broken)
    lost = await server.rental_cashflow(120_000, lots=lots, listing_id="m1")
    assert "introuvable dans le cache" in lost["error"]


async def test_the_mcp_tool_says_that_an_ad_was_read_in_part(monkeypatch):
    from arpent import server
    from arpent.tools import cache_search

    monkeypatch.setattr(cache_search, "texts", lambda ids: {"f": "Bel immeuble"})
    monkeypatch.setattr(cache_search, "cut_short", lambda ids: set(ids))
    for reading in (None, {}):
        out = await server.rental_cashflow(130_000, 1000, listing_id="f", reading=reading)
        assert out["warnings"][0].startswith("Texte de l'annonce peut-être coupé")
    alone = await server.rental_cashflow(130_000, 1000)
    assert not any("peut-être coupé" in w for w in alone["warnings"])

    def broken(ids):
        raise RuntimeError("no listings.db")

    monkeypatch.setattr(cache_search, "cut_short", broken)
    out = await server.rental_cashflow(130_000, 1000, listing_id="f")
    assert out["monthly"] and not any("peut-être coupé" in w for w in out["warnings"])


async def test_the_listing_facts_tool(monkeypatch):
    from arpent import server
    from arpent.tools import cache_search

    found = {"listing": {"id": "m1"}, "description": AD, "facts": {"lots": []}}
    monkeypatch.setattr(cache_search, "facts", lambda i, part: found if (i, part) == ("m1", 1) else None)
    assert await server.listing_facts("m1") == found
    assert (await server.listing_facts("zz")) == {
        "error": "annonce inconnue : zz — reprends un id de search_cache"}


def test_the_figures_the_sums_ran_on_are_given_back():
    """What the card's « Modifier » form starts from: each figure, given or default."""
    given = run(co_ownership_annual=300.4, insurance_annual=149.6, management_pct=7,
                maintenance_pct=2, vacancy_months=0.5, unpaid_pct=1, property_tax_annual=700.4)
    assert given["figures"] == {
        "vacancy_months": 0.5, "unpaid_pct": 1, "maintenance_pct": 2, "management_pct": 7,
        "insurance_annual": 150, "co_ownership_annual": 300, "property_tax_annual": 700,
        "down_payment": None, "tax_bracket_pct": 11, "furnished": None,
        "furnished_premium_pct": None}  # a payment given: no apport
    defaults = rental_cashflow(Rental(100_000, 600), Tax(), borrowing.LoanTerms(), 10_000.4)
    assert defaults["figures"] == {
        "vacancy_months": DEFAULTS["vacancy_months"], "unpaid_pct": DEFAULTS["unpaid_pct"],
        "maintenance_pct": DEFAULTS["maintenance_pct"],
        "management_pct": DEFAULTS["management_pct"],
        "insurance_annual": DEFAULTS["insurance_annual"],
        "co_ownership_annual": DEFAULTS["co_ownership_annual"], "property_tax_annual": 600,
        "down_payment": 10_000, "tax_bracket_pct": DEFAULTS["tax_bracket_pct"],
        "furnished": None, "furnished_premium_pct": None}


# ------------------------------------------------------------------ a shop, an uncounted building

def terms():
    return borrowing.LoanTerms(rate_pct=3.45)


def test_a_building_whose_dwellings_nobody_counted():
    """Asked for « 2 ou plus », the model made a number up: none is asked for."""
    home = Rental(130_000, 1000, property_type="building")
    assert home.building and home.premises == 2 and home.units is None
    out = rental_cashflow(home, Tax(), terms())
    assert out["annual"]["owner_costs_detail"]["insurance"] == 400
    assert any(a.startswith("Immeuble entier (nombre de logements non donné) : pas de copropriété")
               for a in out["assumptions"])
    one = rental_cashflow(Rental(130_000, 1000, property_type="building", units=1), Tax(), terms())
    assert any(a.startswith("Immeuble entier de 1 logement : ") for a in one["assumptions"])


@pytest.mark.parametrize("kinds,units,premises,said", [
    (("logement", "local"), 1, 2, "(1 logement et 1 local commercial)"),
    (("logement", "logement", "local", "local"), 2, 4, "(2 logements et 2 locaux commerciaux)"),
    (("local", "local"), None, 2, "(logements non comptés et 2 locaux commerciaux)")])
def test_shops_make_a_building_but_no_dwelling(kinds, units, premises, said):
    home = Rental.from_lots(130_000, tuple(Lot(k, 500, "estime") for k in kinds))
    assert (home.kind, home.units, home.premises) == ("building", units, premises)
    out = rental_cashflow(home, Tax(), terms())
    assert out["annual"]["owner_costs_detail"]["insurance"] == 200 * premises
    assert any(a.startswith(f"Immeuble entier {said} : ") for a in out["assumptions"])


def test_a_shop_alone_or_a_type_given_make_no_building():
    shop = (Lot("local", 500, "estime"),)
    assert Rental.from_lots(90_000, shop).kind == "apartment"
    flat = Rental.from_lots(90_000, (*shop, Lot("logement", 400, "estime")),
                            property_type="house")
    assert flat.kind == "house" and flat.shops == 1


SHOP_NO_LMNP = ("Local commercial : il ne se loue pas en LMNP, les régimes du meublé sont écartés "
                "pour l'ensemble ; un logement meublé à côté en relèverait seul, calcul à part.")


@pytest.mark.parametrize("asked,furnished,used", [
    (None, False, "micro_foncier"), (None, True, "micro_foncier"), ("reel", False, "reel"),
    ("lmnp_micro", None, "micro_foncier"), ("lmnp_reel", None, "reel")])
def test_a_shop_is_never_let_as_lmnp(asked, furnished, used):
    home = Rental.from_lots(130_000, (Lot("logement", 600, "estime"), Lot("local", 400, "estime")),
                            furnished=furnished)
    out = rental_cashflow(home, Tax(asked), terms())
    assert out["tax_regime"] == used and SHOP_NO_LMNP in out["warnings"]
    assert {r["regime"]: r["available"] for r in out["regimes"]} == {
        "micro_foncier": True, "reel": True, "lmnp_micro": False, "lmnp_reel": False}
    assert not any(r["rent_adjusted"] for r in out["regimes"])
    assert not any("meublé LMNP" in w for w in out["warnings"])
    assert not any("régime micro n'est plus possible" in w for w in out["warnings"])


def test_a_shop_above_the_micro_ceiling_runs_on_the_reel():
    home = Rental.from_lots(130_000, (Lot("logement", 900, "estime"), Lot("local", 900, "estime")))
    out = rental_cashflow(home, Tax("lmnp_micro"), terms())
    assert out["tax_regime"] == "reel" and SHOP_NO_LMNP in out["warnings"]
    assert ("Loyers au-dessus de 15\u202f000 € : le régime micro n'est plus possible, le calcul est "
            "fait au réel.") in out["warnings"]
    assert SHOP_NO_LMNP not in run()["warnings"]


def test_the_tax_of_the_ad_beats_the_estimate_not_the_one_given():
    said = {"amount": 2200.4, "quote": "Taxe foncière : 2 200 €."}
    out = rental_cashflow(Rental(130_000, 1000), Tax(), terms(), property_tax_ad=said,
                          property_tax_estimate={"error": "never read"})
    assert out["annual"]["owner_costs_detail"]["property_tax"] == 2200
    assert out["property_tax_ad"] == {"amount": 2200, "quote": "Taxe foncière : 2 200 €."}
    assert "property_tax_annual" not in out["defaults_used"]
    assert ("Taxe foncière 2\u202f200 € par an, lue dans l'annonce ("
            "«\u00a0Taxe foncière : 2 200 €.\u00a0»)."
            ) in out["assumptions"]
    assert not any("non estimée" in w for w in out["warnings"])
    given = rental_cashflow(Rental(130_000, 1000, property_tax_annual=900), Tax(), terms(),
                            property_tax_ad=said)
    assert given["annual"]["owner_costs_detail"]["property_tax"] == 900
    assert "property_tax_ad" not in given


async def test_the_mcp_tool_holds_the_figures_to_the_ad(monkeypatch):
    from arpent import server
    from arpent.tools import cache_search
    from tests.test_listing_facts import FREVENT

    monkeypatch.setattr(cache_search, "texts", lambda ids: {"f": FREVENT})
    invented = await server.rental_cashflow(130_000, 1806, units=4, listing_id="f")
    assert invented["error"].startswith("invalid input: units 4 : l'annonce vend 1 logement et 1 "
                                        "local commercial")
    out = await server.rental_cashflow(130_000, 1000, property_type="building", listing_id="f",
                                       insee="62361")
    assert out["figures"]["property_tax_annual"] == 2200 and "property_tax_estimate" not in out
    assert any("(1 logement et 1 local commercial)" in a for a in out["assumptions"])
    assert out["warnings"][0].startswith("Travaux annoncés, pas comptés ici\u00a0: toiture")
    assert out["warnings"][1].startswith("Local commercial compté comme un logement")
    with_works = await server.rental_cashflow(130_000, 1000, property_type="building",
                                              listing_id="f", works_cost=15_000)
    assert not any(w.startswith("Travaux annoncés") for w in with_works["warnings"])
    # Without its ad in the cache, the sums still run.
    monkeypatch.setattr(cache_search, "texts", lambda ids: {})
    assert (await server.rental_cashflow(130_000, 1806, units=4, listing_id="f"))["monthly"]
