"""How much can I buy / rent? — `borrowing_capacity` and `rent_capacity`.

The reference capture answers « 22 ans, 3 800 brut, je travaille à Boulogne »
with « Votre budget ressort à 234 700 € ». That number has to come from a
calculation the user can check, not from the model's arithmetic, so the tool
returns the figure **and** every assumption behind it, in plain French.

Rules used (French market, as banks apply them):

- Debt ratio: at most 35 % of income, insurance included (HCSF rule since
  2022), over at most 25 years (27 for a new build with a deferred start).
- Income: banks reason on **net before income tax**. A gross salary is
  converted with the usual employee-contribution rates — and the tool says
  so, because « 3K8 brut » and « 3 800 € net » are 20 % apart.
- Rental income counts for 70 % (vacancy and charges haircut).
- Purchase costs come out of the budget: notary fees (≈ 7.5 % in the old,
  ≈ 2.5 % in the new) and the loan guarantee (≈ 1 % of the loan).

The same rules run the other way for the page of one ad: `purchase_budget`
gives the monthly payment for a price, `rent_budget` the income a rent asks
for. One formula each way, so the assistant and the page cannot disagree.

Rates move every month, so the defaults are indicative and every one of them
is a parameter; the server-wide defaults can be overridden with `ARPENT_RATES`
(« 15:3.1,20:3.25,25:3.4 », years:annual %).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Literal, Optional

Status = Literal["non_cadre", "cadre", "fonction_publique", "independant"]
Basis = Literal["net", "gross"]

# Share of gross salary left after employee contributions (2026 orders of
# magnitude). Independent workers declare a net figure: no conversion.
NET_SHARE: dict[str, float] = {
    "non_cadre": 0.78, "cadre": 0.75, "fonction_publique": 0.85, "independant": 1.0,
}
STATUS_LABELS = {"non_cadre": "salarié non-cadre", "cadre": "cadre",
                 "fonction_publique": "fonction publique", "independant": "indépendant"}
DEFAULT_RATES = {10: 3.0, 15: 3.15, 20: 3.3, 25: 3.45}
HCSF_DEBT_RATIO = 0.35
HCSF_MAX_YEARS = 25
RENTAL_HAIRCUT = 0.70
NOTARY_OLD, NOTARY_NEW = 0.075, 0.025
# Landlords and rent-guarantee insurers: income of at least three times the rent.
RENT_INCOME_MULTIPLE = 3
# The down payment assumed for an ad when the reader gave none: a tenth of the
# price, about what the purchase costs come to in the old.
DOWN_PAYMENT_SHARE = 0.10
W_LONG = ("Au-delà de 25 ans, les banques ne prêtent qu'en neuf avec un différé "
          "(27 ans maximum) : durée hors norme HCSF.")
W_FEES = ("L'apport ne couvre pas les frais (notaire et garantie) : beaucoup de "
          "banques l'exigent.")


def default_rate(years: int) -> float:
    """Annual rate (%) for a duration: the nearest bracket at or above it."""
    table = dict(DEFAULT_RATES)
    raw = os.environ.get("ARPENT_RATES", "")
    for pair in filter(None, (p.strip() for p in raw.split(","))):
        y, _, r = pair.partition(":")
        try:
            table[int(y)] = float(r)
        except ValueError:
            continue  # a typo in the env must not take the tool down
    brackets = sorted(table)
    return table[next((b for b in brackets if b >= years), brackets[-1])]


def net_income(amount: float, basis: Basis, status: Status) -> float:
    return amount if basis == "net" else amount * NET_SHARE[status]


def annuity_factor(annual_rate_pct: float, months: int) -> float:
    """Monthly payment per euro borrowed (capital + interest)."""
    r = annual_rate_pct / 100 / 12
    # expm1/log1p keep precision for near-zero rates, where (1 + r) ** -n
    # rounds to exactly 1 and the textbook formula divides by zero.
    paid_down = -math.expm1(-months * math.log1p(r))
    return r / paid_down if paid_down > 0 and r > 0 else 1 / months


@dataclass(frozen=True)
class Borrower:
    income_monthly: float
    income_basis: Basis = "net"
    status: Status = "non_cadre"
    other_income_monthly: float = 0.0
    rental_income_monthly: float = 0.0
    charges_monthly: float = 0.0
    down_payment: float = 0.0

    def __post_init__(self) -> None:
        for name in ("income_monthly", "other_income_monthly", "rental_income_monthly",
                     "charges_monthly", "down_payment"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} doit être un montant positif")
        if self.status not in NET_SHARE:
            raise ValueError(f"statut inconnu : {self.status}")
        if self.income_basis not in ("net", "gross"):
            raise ValueError("income_basis : 'net' ou 'gross'")

    @property
    def salary_net(self) -> float:
        return net_income(self.income_monthly, self.income_basis, self.status)

    @property
    def retained_income(self) -> float:
        return (self.salary_net + self.other_income_monthly
                + RENTAL_HAIRCUT * self.rental_income_monthly)


@dataclass(frozen=True)
class LoanTerms:
    years: int = 25
    rate_pct: Optional[float] = None
    insurance_pct: float = 0.30
    debt_ratio: float = HCSF_DEBT_RATIO
    new_build: bool = False
    guarantee_pct: float = 1.0

    def __post_init__(self) -> None:
        if not 5 <= self.years <= 30:
            raise ValueError("durée entre 5 et 30 ans")
        if self.rate_pct is not None and not 0 <= self.rate_pct <= 15:
            raise ValueError("taux entre 0 et 15 %")
        if not 0 <= self.insurance_pct <= 2:
            raise ValueError("assurance entre 0 et 2 % par an")
        if not 0 < self.debt_ratio <= 0.5:
            raise ValueError("taux d'endettement entre 0 et 50 %")
        if not 0 <= self.guarantee_pct <= 5:
            raise ValueError("garantie entre 0 et 5 % du prêt")

    @property
    def rate(self) -> float:
        return self.rate_pct if self.rate_pct is not None else default_rate(self.years)

    @property
    def notary_pct(self) -> float:
        return NOTARY_NEW if self.new_build else NOTARY_OLD


def capacity(who: Borrower, terms: LoanTerms) -> dict[str, Any]:
    """The numbers: loan, payment, maximal purchase price fees included."""
    months = terms.years * 12
    payment = max(0.0, terms.debt_ratio * who.retained_income - who.charges_monthly)
    per_euro = annuity_factor(terms.rate, months) + terms.insurance_pct / 100 / 12
    loan = payment / per_euro
    guarantee = loan * terms.guarantee_pct / 100
    # Everything the buyer pays out (price + notary + guarantee) is funded by
    # the loan and the down payment: price·(1 + notary) + guarantee = loan + apport.
    price = (loan - guarantee + who.down_payment) / (1 + terms.notary_pct)
    price = max(0.0, price)
    credit_part = loan * annuity_factor(terms.rate, months)
    return {
        "price_max": math.floor(price / 100) * 100,
        "loan_amount": round(loan),
        "monthly_payment": round(payment),
        "monthly_credit": round(credit_part),
        "monthly_insurance": round(payment - credit_part),
        "interest_total": round(credit_part * months - loan),
        "notary_fees": round(price * terms.notary_pct),
        "guarantee_fees": round(guarantee),
        "down_payment": round(who.down_payment),
        "net_income_monthly": round(who.salary_net),
        "retained_income_monthly": round(who.retained_income),
    }


def _assumptions(who: Borrower, terms: LoanTerms) -> list[str]:
    salary = f"{_eur(who.salary_net)} net par mois"
    if who.income_basis == "gross":
        share = round(NET_SHARE[who.status] * 100)
        salary = (f"{_eur(who.income_monthly)} brut converti en {salary} "
                  f"({STATUS_LABELS[who.status]} : {share} % du brut)")
    lines = [
        f"Revenu retenu : {salary}, avant impôt sur le revenu.",
        f"Endettement maximal {_num(terms.debt_ratio * 100, 0)} %, assurance comprise "
        "(règle HCSF).",
        f"Prêt sur {terms.years} ans à {_num(terms.rate, 2)} %, assurance "
        f"{_num(terms.insurance_pct, 2)} % par an du capital emprunté.",
        f"Frais de notaire {_num(terms.notary_pct * 100, 1)} % "
        f"({'neuf' if terms.new_build else 'ancien'}) et garantie "
        f"{_num(terms.guarantee_pct, 1)} % du prêt, inclus dans le budget.",
    ]
    if who.rental_income_monthly:
        lines.append(f"Loyers perçus comptés à {_num(RENTAL_HAIRCUT * 100, 0)} %.")
    if who.charges_monthly:
        lines.append(f"Crédits en cours déduits : {_eur(who.charges_monthly)} par mois.")
    if terms.rate_pct is None:
        lines.append("Taux indicatif : à remplacer par celui d'une banque ou d'un courtier.")
    return lines


def _warnings(who: Borrower, terms: LoanTerms, out: dict[str, Any]) -> list[str]:
    warn = []
    if terms.years > HCSF_MAX_YEARS:
        warn.append(W_LONG)
    if terms.debt_ratio > HCSF_DEBT_RATIO:
        warn.append("Taux d'endettement au-dessus de 35 % : dérogation bancaire nécessaire.")
    if who.down_payment < out["notary_fees"] + out["guarantee_fees"]:
        warn.append(W_FEES)
    if out["monthly_payment"] == 0:
        warn.append("Les charges actuelles absorbent toute la capacité d'endettement.")
    return warn


def borrowing_capacity(who: Borrower, terms: LoanTerms) -> dict[str, Any]:
    out = capacity(who, terms)
    out["rate_pct"] = round(terms.rate, 2)
    out["years"] = terms.years
    out["assumptions"] = _assumptions(who, terms)
    out["warnings"] = _warnings(who, terms, out)
    out["summary"] = (
        f"Budget d'achat maximal : {_eur(out['price_max'])} frais compris "
        f"(prêt de {_eur(out['loan_amount'])} sur {terms.years} ans, "
        f"mensualité {_eur(out['monthly_payment'])} assurance comprise)."
    )
    return out


def rent_capacity(who: Borrower) -> dict[str, Any]:
    """Maximal rent, charges included, under the usual « revenus ≥ 3 × loyer »
    rule landlords and rent-guarantee insurers apply."""
    income = who.retained_income - who.charges_monthly
    # equivalent mutant: the rent is rounded down to 10 €, so a floor of 0 or of 1 € both give 0
    rent = math.floor(max(0.0, income / RENT_INCOME_MULTIPLE) / 10) * 10
    return {
        "rent_max": rent,
        "net_income_monthly": round(who.salary_net),
        "assumptions": [
            "Règle usuelle des bailleurs et des assurances loyers impayés : revenus nets "
            "d'au moins trois fois le loyer charges comprises.",
            *_assumptions(who, LoanTerms())[:1],
            "Avec un garant (ou la garantie Visale), un bailleur peut accepter davantage.",
        ],
        "summary": f"Loyer maximal conseillé : {_eur(rent)} par mois charges comprises.",
    }


def _amount(name: str, value: float) -> None:
    """Zero or more: a down payment."""
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} doit être un montant positif")


def _price(name: str, value: float) -> None:
    """More than zero: a price or a rent, where nothing is not an amount."""
    _amount(name, value)
    if value == 0:
        raise ValueError(f"{name} doit être un montant positif")


def financing(price: float, down_payment: float, terms: LoanTerms,
              works: float = 0.0) -> dict[str, Any]:
    """`capacity` the other way round: the loan and the monthly payment a
    price asks for, with the same fees, insurance and debt ratio. `works`
    done at purchase are paid out too, by the loan or the down payment; they
    bear no notary fees."""
    _price("price", price)
    _amount("down_payment", down_payment)
    _amount("works", works)
    months = terms.years * 12
    notary = price * terms.notary_pct
    # Same balance as `capacity`: price + notary + works + guarantee = loan +
    # apport, and the guarantee is a share of the loan it secures.
    loan = max(0.0, price + notary + works - down_payment) / (1 - terms.guarantee_pct / 100)
    guarantee = loan * terms.guarantee_pct / 100
    credit_part = loan * annuity_factor(terms.rate, months)
    insurance = loan * terms.insurance_pct / 100 / 12
    payment = credit_part + insurance
    return {
        "price": round(price),
        "down_payment": round(down_payment),
        "loan_amount": round(loan),
        "monthly_payment": round(payment),
        "monthly_credit": round(credit_part),
        "monthly_insurance": round(payment) - round(credit_part),
        "interest_total": round(credit_part * months - loan),
        "insurance_total": round(insurance * months),
        # What the loan costs over the price of the home: interest and insurance.
        "credit_cost": round(credit_part * months - loan + insurance * months),
        "notary_fees": round(notary),
        "guarantee_fees": round(guarantee),
        # The income under which a bank refuses: payment ≤ debt ratio × income.
        "income_required": math.ceil(payment / terms.debt_ratio),
    }


def purchase_budget(price: float, down_payment: Optional[float],
                    terms: LoanTerms) -> dict[str, Any]:
    """What an ad on sale costs to finance, and every assumption as a figure
    the page words itself. No down payment given: a tenth of the price."""
    apport = price * DOWN_PAYMENT_SHARE if down_payment is None else down_payment
    out = financing(price, apport, terms)
    out.update(
        years=terms.years,
        rate_pct=round(terms.rate, 2),
        rate_indicative=terms.rate_pct is None,
        insurance_pct=terms.insurance_pct,
        # equivalent mutant: the notary share is 7.5 % or 2.5 %, the same at two or three decimals
        notary_pct=round(terms.notary_pct * 100, 2),
        guarantee_pct=terms.guarantee_pct,
        debt_ratio_pct=round(terms.debt_ratio * 100, 2),
        new_build=terms.new_build,
        down_payment_assumed=down_payment is None,
    )
    warn = []
    if terms.years > HCSF_MAX_YEARS:
        warn.append(W_LONG)
    if out["loan_amount"] == 0:
        warn.append("L'apport couvre le prix et les frais : aucun prêt n'est nécessaire.")
    elif apport < out["notary_fees"] + out["guarantee_fees"]:
        warn.append(W_FEES)
    out["warnings"] = warn
    return out


def rent_budget(rent: float) -> dict[str, Any]:
    """`rent_capacity` the other way round: the income a rent asks for."""
    _price("rent", rent)
    return {
        "rent": round(rent),
        "income_multiple": RENT_INCOME_MULTIPLE,
        "income_required": math.ceil(rent * RENT_INCOME_MULTIPLE),
    }


def _eur(v: float) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def _num(v: float, decimals: int) -> str:
    """« 3,45 », « 7,5 », « 35 » : a French decimal comma, never « 3.45 »."""
    return f"{v:.{decimals}f}".replace(".", ",")
