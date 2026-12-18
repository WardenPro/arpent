"""rental_cashflow (tools/cashflow.py)."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from arpent.tools import borrowing
from arpent.tools.cashflow import DEFAULTS, Rental, Tax, _first_year_interest, rental_cashflow
from tests.hypothesis_profiles import examples

# Every figure given, nothing left to a default: the sums can be done by hand.
BARE = {"co_ownership_annual": 0, "property_tax_annual": 600, "insurance_annual": 0,
            "management_pct": 0, "maintenance_pct": 0, "vacancy_months": 0, "unpaid_pct": 0}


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
    assert out["summary"] == ("Cash-flow positif de 32 € par mois après impôt (150 € avant "
                              "impôt), soit 379 € sur la première année.")
    assert out["warnings"] == []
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
    assert "location nue, micro-foncier (abattement 30 %), tranche 11 %" in text
    assert "prélèvements sociaux 17.2 %" in text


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
    assert out["annual"]["taxable_income"] == 0 and out["annual"]["income_tax"] == 0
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
