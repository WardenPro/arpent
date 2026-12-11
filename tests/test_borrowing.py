"""borrowing_capacity / rent_capacity (tools/borrowing.py)."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from arpent.tools.borrowing import (
    Borrower,
    LoanTerms,
    annuity_factor,
    borrowing_capacity,
    default_rate,
    rent_capacity,
)
from tests.hypothesis_profiles import examples


def test_a_worked_example_can_be_checked_by_hand():
    out = borrowing_capacity(Borrower(3000, down_payment=20_000),
                             LoanTerms(years=25, rate_pct=3.5, insurance_pct=0.3))
    assert out["monthly_payment"] == 1050  # 35 % of 3 000
    # 1 050 / (0.0050063 annuity 25 y @ 3.5 % + 0.00025 insurance) ≈ 199 760
    assert out["loan_amount"] == pytest.approx(199_760, abs=50)
    # (loan − 1 % guarantee + apport) / 1.075
    expected = (out["loan_amount"] * 0.99 + 20_000) / 1.075
    assert out["price_max"] == pytest.approx(expected, abs=150)
    assert out["price_max"] % 100 == 0
    assert out["monthly_credit"] + out["monthly_insurance"] == pytest.approx(1050, abs=1)


def test_gross_salary_is_converted_and_said_so():
    out = borrowing_capacity(Borrower(3800, income_basis="gross", status="non_cadre"),
                             LoanTerms())
    assert out["net_income_monthly"] == 2964
    assert "3 800 € brut converti en 2 964 € net" in out["assumptions"][0]
    assert any("Taux indicatif" in a for a in out["assumptions"])
    net = borrowing_capacity(Borrower(3800), LoanTerms())
    assert net["price_max"] > out["price_max"]


def test_new_build_costs_less_in_notary_fees():
    old = borrowing_capacity(Borrower(4000), LoanTerms(rate_pct=3))
    new = borrowing_capacity(Borrower(4000), LoanTerms(rate_pct=3, new_build=True))
    assert new["price_max"] > old["price_max"]
    assert "neuf" in new["assumptions"][3]


def test_warnings():
    out = borrowing_capacity(Borrower(2000, charges_monthly=900),
                             LoanTerms(years=27, debt_ratio=0.4))
    assert len(out["warnings"]) == 3
    broke = borrowing_capacity(Borrower(1000, charges_monthly=900), LoanTerms())
    assert broke["price_max"] == 0 and any("absorbent" in w for w in broke["warnings"])


def test_rental_income_counts_seventy_percent():
    base = borrowing_capacity(Borrower(3000), LoanTerms(rate_pct=3))
    rented = borrowing_capacity(Borrower(3000, rental_income_monthly=1000), LoanTerms(rate_pct=3))
    assert rented["retained_income_monthly"] == 3700
    assert rented["price_max"] > base["price_max"]


def test_rent_capacity():
    out = rent_capacity(Borrower(3800, income_basis="gross", status="cadre"))
    assert out["rent_max"] == 950  # 2 850 net / 3
    assert "950 €" in out["summary"]


@pytest.mark.parametrize("kwargs", [
    {"income_monthly": -1}, {"income_monthly": float("nan")},
    {"income_monthly": 1, "status": "ministre"}, {"income_monthly": 1, "income_basis": "brut"},
])
def test_bad_borrower(kwargs):
    with pytest.raises(ValueError):
        Borrower(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"years": 3}, {"years": 40}, {"rate_pct": 20}, {"insurance_pct": 3},
    {"debt_ratio": 0}, {"guarantee_pct": 9},
])
def test_bad_terms(kwargs):
    with pytest.raises(ValueError):
        LoanTerms(**kwargs)


def test_rates_table_and_override(monkeypatch):
    assert default_rate(20) == 3.3 and default_rate(22) == 3.45 and default_rate(30) == 3.45
    monkeypatch.setenv("ARPENT_RATES", "20:2.9, oops, 25:x")
    assert default_rate(20) == 2.9 and default_rate(25) == 3.45
    assert annuity_factor(0, 120) == pytest.approx(1 / 120)


money = st.floats(min_value=0, max_value=50_000, allow_nan=False)
rates = st.floats(min_value=0, max_value=10, allow_nan=False)


@given(money, money, rates, st.integers(5, 30))
@settings(max_examples=examples(200), deadline=None)
def test_never_negative_and_monotone_in_income(income, extra, rate, years):
    terms = LoanTerms(years=years, rate_pct=rate)
    low = borrowing_capacity(Borrower(income), terms)
    high = borrowing_capacity(Borrower(income + extra), terms)
    assert low["price_max"] >= 0 and low["loan_amount"] >= 0
    assert high["price_max"] >= low["price_max"]


@given(money, rates, rates)
@settings(max_examples=examples(200), deadline=None)
def test_a_higher_rate_never_buys_more(income, r1, r2):
    lo, hi = sorted((r1, r2))
    cheap = borrowing_capacity(Borrower(income), LoanTerms(rate_pct=lo))
    dear = borrowing_capacity(Borrower(income), LoanTerms(rate_pct=hi))
    assert dear["price_max"] <= cheap["price_max"]


@given(money, money)
@settings(max_examples=examples(100), deadline=None)
def test_down_payment_only_adds(income, apport):
    terms = LoanTerms(rate_pct=3)
    assert (borrowing_capacity(Borrower(income, down_payment=apport), terms)["price_max"]
            >= borrowing_capacity(Borrower(income), terms)["price_max"])


async def test_mcp_tools_wrap_the_calculation_and_refuse_bad_input():
    from arpent import server

    out = await server.borrowing_capacity(3800, income_basis="gross", rate_pct=3.4)
    assert out["price_max"] > 0 and out["rate_pct"] == 3.4
    assert (await server.borrowing_capacity(-5))["error"].startswith("invalid input")
    assert (await server.borrowing_capacity(3000, years=40))["error"].startswith("invalid input")
    assert (await server.rent_capacity(2400))["rent_max"] == 800
    assert "error" in await server.rent_capacity(2400, status="roi")


def test_the_budget_playbook_is_reachable():
    from arpent import playbook

    assert playbook.guide("quel budget pour emprunter ?")["intent"] == "budget"
    assert "borrowing_capacity" in playbook.guide("budget")["playbook"]


# --- Exact outputs. The property tests above check directions; these pin
# every figure and every sentence the person reads (mutation testing showed
# wording, keys and boundaries could change unnoticed).

def test_full_answer_gross_cadre_new_build_with_rent_and_charges():
    out = borrowing_capacity(
        Borrower(3800, income_basis="gross", status="cadre", rental_income_monthly=500,
                 charges_monthly=200, down_payment=30_000),
        LoanTerms(years=20, rate_pct=3.456, insurance_pct=0.25, new_build=True, guarantee_pct=0.8))
    # By hand: 3 800 × 75 % = 2 850 net, + 70 % of 500 = 3 200 retained;
    # 35 % of it minus 200 of charges = 920 a month.
    assert out == {
        "price_max": 178_000, "loan_amount": 153_709, "monthly_payment": 920,
        "monthly_credit": 888, "monthly_insurance": 32, "interest_total": 59_406,
        "notary_fees": 4451, "guarantee_fees": 1230, "down_payment": 30_000,
        "net_income_monthly": 2850, "retained_income_monthly": 3200,
        "rate_pct": 3.46, "years": 20,
        "assumptions": [
            "Revenu retenu : 3\u202f800 € brut converti en 2\u202f850 € net par mois (cadre : 75 % du brut), "
            "avant impôt sur le revenu.",
            "Endettement maximal 35 %, assurance comprise (règle HCSF).",
            "Prêt sur 20 ans à 3.46 %, assurance 0.25 % par an du capital emprunté.",
            "Frais de notaire 2.5 % (neuf) et garantie 0.8 % du prêt, inclus dans le budget.",
            "Loyers perçus comptés à 70 %.",
            "Crédits en cours déduits : 200 € par mois.",
        ],
        "warnings": [],
        "summary": "Budget d'achat maximal : 178\u202f000 € frais compris (prêt de 153\u202f709 € sur 20 ans, "
                   "mensualité 920 € assurance comprise).",
    }


def test_full_answer_with_the_defaults():
    out = borrowing_capacity(Borrower(2500), LoanTerms())
    assert out["assumptions"] == [
        "Revenu retenu : 2\u202f500 € net par mois, avant impôt sur le revenu.",
        "Endettement maximal 35 %, assurance comprise (règle HCSF).",
        "Prêt sur 25 ans à 3.45 %, assurance 0.30 % par an du capital emprunté.",
        "Frais de notaire 7.5 % (ancien) et garantie 1.0 % du prêt, inclus dans le budget.",
        "Taux indicatif : à remplacer par celui d'une banque ou d'un courtier.",
    ]
    assert out["warnings"] == [
        "L'apport ne couvre pas les frais (notaire et garantie) : beaucoup de banques l'exigent."]
    assert (out["price_max"], out["loan_amount"], out["notary_fees"], out["interest_total"]) == (
        154_000, 167_321, 11_557, 82_630)
    assert out["down_payment"] == 0 and out["years"] == 25


def test_every_warning_word_for_word():
    out = borrowing_capacity(Borrower(1000, charges_monthly=900), LoanTerms(years=27, debt_ratio=0.4))
    assert out["warnings"] == [
        "Au-delà de 25 ans, les banques ne prêtent qu'en neuf avec un différé (27 ans maximum) : "
        "durée hors norme HCSF.",
        "Taux d'endettement au-dessus de 35 % : dérogation bancaire nécessaire.",
        "Les charges actuelles absorbent toute la capacité d'endettement.",
    ]


def test_warnings_start_strictly_past_the_hcsf_limits():
    at_limits = borrowing_capacity(Borrower(3000, down_payment=100_000),
                                   LoanTerms(years=25, debt_ratio=0.35, rate_pct=3))
    assert at_limits["warnings"] == []


def test_the_fees_warning_counts_notary_and_guarantee_together():
    base = borrowing_capacity(Borrower(3000), LoanTerms(rate_pct=3))
    fees = base["notary_fees"] + base["guarantee_fees"]
    # An apport between the notary fees alone and both fees still warns.
    short = borrowing_capacity(Borrower(3000, down_payment=fees - base["guarantee_fees"] / 2),
                               LoanTerms(rate_pct=3))
    assert any("apport" in w for w in short["warnings"])
    enough = borrowing_capacity(Borrower(3000, down_payment=fees * 1.2), LoanTerms(rate_pct=3))
    assert not any("apport" in w for w in enough["warnings"])


def test_rent_capacity_full_answer():
    assert rent_capacity(Borrower(3000, charges_monthly=300)) == {
        "rent_max": 900,   # (3 000 − 300) / 3
        "net_income_monthly": 3000,
        "assumptions": [
            "Règle usuelle des bailleurs et des assurances loyers impayés : revenus nets d'au moins "
            "trois fois le loyer charges comprises.",
            "Revenu retenu : 3\u202f000 € net par mois, avant impôt sur le revenu.",
            "Avec un garant (ou la garantie Visale), un bailleur peut accepter davantage.",
        ],
        "summary": "Loyer maximal conseillé : 900 € par mois charges comprises.",
    }


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"income_monthly": -1}, "income_monthly doit être un montant positif"),
    ({"income_monthly": 1, "status": "ministre"}, "statut inconnu : ministre"),
    ({"income_monthly": 1, "income_basis": "brut"}, "income_basis : 'net' ou 'gross'"),
])
def test_borrower_refusals_say_why(kwargs, message):
    with pytest.raises(ValueError) as e:
        Borrower(**kwargs)
    assert str(e.value) == message


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"years": 31}, "durée entre 5 et 30 ans"),
    ({"rate_pct": 15.5}, "taux entre 0 et 15 %"),
    ({"insurance_pct": 2.5}, "assurance entre 0 et 2 % par an"),
    ({"debt_ratio": 0.55}, "taux d'endettement entre 0 et 50 %"),
    ({"guarantee_pct": 5.5}, "garantie entre 0 et 5 % du prêt"),
])
def test_terms_refusals_say_why_just_past_each_bound(kwargs, message):
    with pytest.raises(ValueError) as e:
        LoanTerms(**kwargs)
    assert str(e.value) == message


@pytest.mark.parametrize("kwargs", [
    {"years": 5}, {"years": 30}, {"rate_pct": 0}, {"rate_pct": 15}, {"insurance_pct": 0},
    {"insurance_pct": 2}, {"debt_ratio": 0.5}, {"guarantee_pct": 0}, {"guarantee_pct": 0.5},
    {"guarantee_pct": 5},
])
def test_terms_accept_their_bounds(kwargs):
    LoanTerms(**kwargs)


def test_a_typo_in_the_rates_skips_that_pair_only(monkeypatch):
    monkeypatch.setenv("ARPENT_RATES", "oops, 25:2.8")
    assert default_rate(25) == 2.8


def test_the_debt_ratio_is_shown_as_a_rounded_percentage():
    out = borrowing_capacity(Borrower(3000), LoanTerms(debt_ratio=0.333))
    assert any(a.startswith("Endettement maximal 33 %") for a in out["assumptions"])
