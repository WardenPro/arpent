"""What does a rental bring in, after everything? — `rental_cashflow`.

« Fais tous les calculs avec les impôts, loyers impayés etc. : estime le
cash-flow » used to get a list of questions back: the agents may not do sums
of their own, and no tool did this one. This one does, from whatever the
person gave, and fills every gap with a stated default instead of refusing:
the answer is a number **and** the list of what was assumed, so the model can
say which figure to ask for next without holding the estimate back.

First year of ownership, French rules (2026 orders of magnitude):

- rent = the rent excluding charges: a rent given charges included (or a
  total adding « HC » and « CC » rents) has its recoverable charges taken
  out first (`rent_charges_monthly`), as they pay the tenants' own bills;
- rent collected = rent × (12 − vacant months) × (1 − unpaid provision);
- owner's costs: taxe foncière, non-recoverable co-ownership charges,
  landlord insurance (PNO), management fees, upkeep provision. A whole
  building (`units` ≥ 2) has no co-ownership: its owner insures and keeps up
  the whole of it, so the insurance and upkeep defaults are a building's;
- loan: the payment given, or the one `borrowing.financing` gives for the
  price — the same formula as the listing page and `borrowing_capacity`;
- tax: income tax at the marginal rate plus social levies on the taxable
  rental income of the chosen regime (micro-foncier 30 % allowance, réel
  with interest deducted, LMNP micro-BIC 50 %, LMNP réel with depreciation).
  A loss is taxed at zero; its carry-forward is mentioned, not computed.
  The four regimes are computed side by side (`regimes`), and a better one
  than the regime chosen is said.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Optional

from . import borrowing

Regime = Literal["micro_foncier", "reel", "lmnp_micro", "lmnp_reel"]

REGIMES: dict[str, str] = {
    "micro_foncier": "location nue, micro-foncier (abattement 30 %)",
    "reel": "location nue, régime réel (charges et intérêts déduits)",
    "lmnp_micro": "meublé LMNP, micro-BIC (abattement 50 %)",
    "lmnp_reel": "meublé LMNP, régime réel (amortissement du bien)",
}
# The card's words for a regime, side by side on one line.
SHORT = {"micro_foncier": "nu micro", "reel": "nu réel", "lmnp_micro": "LMNP micro",
         "lmnp_reel": "LMNP réel"}
ALLOWANCE = {"micro_foncier": 0.30, "lmnp_micro": 0.50}
MICRO_CEILING = {"micro_foncier": 15_000, "lmnp_micro": 77_700}
TAX_BRACKETS = (0, 11, 30, 41, 45)
SOCIAL_PCT = 17.2
# LMNP réel: the building (not the land, ~15 % of the price) over 30 years,
# the furniture over 7.
BUILDING_SHARE, BUILDING_YEARS, FURNITURE_YEARS = 0.85, 30, 7
# A better regime is pointed out from this monthly gain on: below, it is noise.
BETTER_REGIME_EUR = 10

DEFAULTS: dict[str, Any] = {
    "vacancy_months": 1.0,
    "unpaid_pct": 3.0,
    "property_tax_months": 1.0,  # taxe foncière ≈ one month of rent
    "insurance_annual": 150.0,
    "maintenance_pct": 5.0,
    "management_pct": 0.0,
    "co_ownership_annual": 0.0,
    # A whole building (several dwellings sold together, no co-ownership): the
    # owner insures the building, lot by lot, and pays roof, front and pipes
    # that a syndic would otherwise charge — a heavier upkeep provision.
    "building_insurance_per_unit": 200.0,
    "building_maintenance_pct": 8.0,
    "tax_regime": "micro_foncier",
    "tax_bracket_pct": 30,
}


@dataclass(frozen=True)
class Rental:
    price: float
    rent_monthly: float
    co_ownership_annual: Optional[float] = None
    property_tax_annual: Optional[float] = None
    insurance_annual: Optional[float] = None
    management_pct: Optional[float] = None
    maintenance_pct: Optional[float] = None
    vacancy_months: Optional[float] = None
    unpaid_pct: Optional[float] = None
    furniture_cost: float = 0.0
    rent_charges_monthly: Optional[float] = None
    units: Optional[float] = None  # a count of dwellings; JSON may send 3.0

    @property
    def dwellings(self) -> int:
        """How many dwellings are sold together: one when not said."""
        return int(self.units or 1)

    @property
    def building(self) -> bool:
        """Several dwellings sold together: an immeuble de rapport, not a flat."""
        return self.dwellings > 1

    @property
    def rent_hc(self) -> float:
        """The rent the calculation runs on: charges taken out."""
        return self.rent_monthly - (self.rent_charges_monthly or 0.0)

    def __post_init__(self) -> None:
        for name in ("price", "rent_monthly"):
            v = getattr(self, name)
            if not math.isfinite(v) or v <= 0:
                raise ValueError(f"{name} doit être un montant positif")
        for name in ("co_ownership_annual", "property_tax_annual", "insurance_annual",
                     "furniture_cost"):
            v = getattr(self, name)
            if v is not None and (not math.isfinite(v) or v < 0):
                raise ValueError(f"{name} doit être un montant positif ou nul")
        for name in ("management_pct", "maintenance_pct", "unpaid_pct"):
            v = getattr(self, name)
            if v is not None and not 0 <= v <= 50:
                raise ValueError(f"{name} entre 0 et 50 %")
        if self.vacancy_months is not None and not 0 <= self.vacancy_months <= 12:
            raise ValueError("vacancy_months entre 0 et 12")
        charges = self.rent_charges_monthly
        if charges is not None and (not math.isfinite(charges) or not 0 <= charges < self.rent_monthly):
            raise ValueError("rent_charges_monthly : les charges comprises dans le loyer, "
                             "entre 0 et le loyer")
        if self.units is not None and (self.units != int(self.units) or not 1 <= self.units <= 50):
            raise ValueError("units : nombre de logements, entier entre 1 et 50")


@dataclass(frozen=True)
class Tax:
    regime: Optional[str] = None
    bracket_pct: Optional[int] = None
    social_pct: float = SOCIAL_PCT

    def __post_init__(self) -> None:
        if self.regime is not None and self.regime not in REGIMES:
            raise ValueError(f"régime inconnu : {self.regime} ({', '.join(REGIMES)})")
        if self.bracket_pct is not None and self.bracket_pct not in TAX_BRACKETS:
            raise ValueError("tranche d'imposition : 0, 11, 30, 41 ou 45")
        if not 0 <= self.social_pct <= 30:
            raise ValueError("prélèvements sociaux entre 0 et 30 %")


def _pick(given: Any, name: str, used: list[str]) -> Any:
    """The figure given, or the default — and the default is remembered."""
    if given is not None:
        return given
    used.append(name)
    return DEFAULTS[name]


def _first_year_interest(loan: float, rate_pct: float, months: int) -> float:
    """Interest paid over the first twelve instalments of an amortising loan."""
    r = rate_pct / 100 / 12
    payment = loan * borrowing.annuity_factor(rate_pct, months)
    balance, interest = loan, 0.0
    for _ in range(min(12, months)):
        due = balance * r
        interest += due
        balance -= payment - due
    return interest


def rental_cashflow(home: Rental, tax: Tax, terms: borrowing.LoanTerms,
                    down_payment: Optional[float] = None,
                    monthly_payment: Optional[float] = None) -> dict[str, Any]:
    used: list[str] = []
    vacancy = _pick(home.vacancy_months, "vacancy_months", used)
    unpaid = _pick(home.unpaid_pct, "unpaid_pct", used)
    maintenance = _pick(home.maintenance_pct, "maintenance_pct", used)
    management = _pick(home.management_pct, "management_pct", used)
    insurance = _pick(home.insurance_annual, "insurance_annual", used)
    if home.building:
        if home.maintenance_pct is None:
            maintenance = DEFAULTS["building_maintenance_pct"]
        if home.insurance_annual is None:
            insurance = DEFAULTS["building_insurance_per_unit"] * home.dwellings
    co_ownership = _pick(home.co_ownership_annual, "co_ownership_annual", used)
    if home.property_tax_annual is None:
        used.append("property_tax_annual")
        # equivalent mutant: the default is one month, and × 1 and ÷ 1 are the same
        property_tax = home.rent_hc * DEFAULTS["property_tax_months"]
    else:
        property_tax = home.property_tax_annual
    regime = _pick(tax.regime, "tax_regime", used)
    bracket = _pick(tax.bracket_pct, "tax_bracket_pct", used)

    rent = home.rent_hc
    rent_year = rent * 12
    collected = rent * (12 - vacancy) * (1 - unpaid / 100)
    costs = {
        "property_tax": property_tax,
        "co_ownership": co_ownership,
        "insurance": insurance,
        "management": collected * management / 100,
        "maintenance": rent_year * maintenance / 100,
    }
    owner_costs = sum(costs.values())

    # The loan: the payment given (its capital is found back from it, for the
    # interest a réel regime deducts), or the one the price asks for.
    months = terms.years * 12
    notary = home.price * terms.notary_pct
    per_euro = borrowing.annuity_factor(terms.rate, months) + terms.insurance_pct / 100 / 12
    if monthly_payment is not None:
        if not math.isfinite(monthly_payment) or monthly_payment < 0:
            raise ValueError("monthly_payment doit être un montant positif ou nul")
        payment, loan, source = monthly_payment, monthly_payment / per_euro, "given"
    else:
        if down_payment is None:
            used.append("down_payment")
            down_payment = home.price * borrowing.DOWN_PAYMENT_SHARE
        fin = borrowing.financing(home.price, down_payment, terms)
        payment, loan, source = fin["monthly_payment"], fin["loan_amount"], "computed"
    interest = _first_year_interest(loan, terms.rate, months)
    loan_insurance = loan * terms.insurance_pct / 100

    def taxed(regime: str) -> tuple[float, float]:
        """The taxable income and the loss of one regime, first year."""
        if regime in ALLOWANCE:
            taxable = collected * (1 - ALLOWANCE[regime])
        else:
            taxable = collected - owner_costs - interest - loan_insurance
            if regime == "lmnp_reel":
                depreciation = (home.price * BUILDING_SHARE / BUILDING_YEARS
                                + home.furniture_cost / FURNITURE_YEARS)
                # Depreciation cannot create a loss: it only brings the result to zero.
                taxable -= min(max(0.0, taxable), depreciation)
        return max(0.0, taxable), max(0.0, -taxable)

    rate = (bracket + tax.social_pct) / 100
    taxable, deficit = taxed(regime)
    income_tax = taxable * rate

    before_tax = collected - owner_costs - payment * 12
    after_tax = before_tax - income_tax
    # Every regime on the same figures, so that the one chosen is not the only
    # one seen: the regime moves the result more than most of the defaults.
    regimes = []
    for name in REGIMES:
        other = taxed(name)[0] * rate
        regimes.append({
            "regime": name, "label": REGIMES[name], "short": SHORT[name],
            "chosen": name == regime,
            "available": collected <= MICRO_CEILING.get(name, math.inf),
            "income_tax": round(other / 12),
            "cashflow_after_tax": round((before_tax - other) / 12),
        })
    invested = home.price + notary + home.furniture_cost
    out: dict[str, Any] = {
        "monthly": {
            "rent": round(rent),
            "rent_charges": round(home.rent_charges_monthly or 0),
            "rent_collected": round(collected / 12),
            "owner_costs": round(owner_costs / 12),
            "loan_payment": round(payment),
            "cashflow_before_tax": round(before_tax / 12),
            "income_tax": round(income_tax / 12),
            "cashflow_after_tax": round(after_tax / 12),
        },
        "annual": {
            "rent": round(rent_year),
            "rent_collected": round(collected),
            "owner_costs": round(owner_costs),
            "owner_costs_detail": {k: round(v) for k, v in costs.items()},
            "loan_payments": round(payment * 12),
            "interest_year1": round(interest),
            "taxable_income": round(taxable),
            "income_tax": round(income_tax),
            "cashflow_before_tax": round(before_tax),
            "cashflow_after_tax": round(after_tax),
        },
        "loan": {"amount": round(loan), "monthly_payment": round(payment),
                 "rate_pct": round(terms.rate, 2), "years": terms.years, "source": source},
        "yields": {
            "gross_pct": round(rent_year / home.price * 100, 2),
            "net_pct": round((collected - owner_costs) / invested * 100, 2),
            "net_after_tax_pct": round((collected - owner_costs - income_tax)
                                       / invested * 100, 2),
        },
        "tax_regime": regime,
        "regimes": regimes,
        "defaults_used": used,
    }
    out["assumptions"] = _assumptions(home, terms, out, used, vacancy, unpaid, maintenance,
                                      management, regime, bracket, tax.social_pct, notary)
    out["warnings"] = _warnings(regime, collected, deficit, before_tax, used)
    best = max((r for r in regimes if r["available"]), key=lambda r: r["cashflow_after_tax"])
    gain = best["cashflow_after_tax"] - out["monthly"]["cashflow_after_tax"]
    if gain >= BETTER_REGIME_EUR:
        furnished = (" ; en meublé, le loyer et le mobilier ne sont pas ajustés"
                     if best["regime"].startswith("lmnp") else "")
        out["warnings"].append(
            f"Régime le plus favorable ici : {best['label']}, {_eur(best['cashflow_after_tax'])} "
            f"par mois après impôt ({_eur(gain)} de plus){furnished}.")
    sign = "positif" if after_tax >= 0 else "négatif"
    out["summary"] = (
        f"Cash-flow {sign} de {_eur(abs(after_tax) / 12)} par mois après impôt "
        f"({_eur(before_tax / 12)} avant impôt), soit {_eur(after_tax)} sur la première année."
    )
    out["next"] = ("Ces chiffres sont un calcul, pas un avis : dis ce que tu en penses "
                   "(le bien vaut-il le coup, quoi négocier, quel régime choisir) et quels "
                   "chiffres réels changeraient le plus le résultat.")
    return out


def _assumptions(home: Rental, terms: borrowing.LoanTerms, out: dict[str, Any],
                 used: list[str], vacancy: float, unpaid: float, maintenance: float,
                 management: float, regime: str, bracket: int, social: float,
                 notary: float) -> list[str]:
    def tag(*names: str) -> str:
        return " (hypothèse par défaut)" if any(n in used for n in names) else ""

    costs = out["annual"]["owner_costs_detail"]
    loan = out["loan"]
    lines = []
    if home.rent_charges_monthly:
        lines.append(f"Loyer {_eur(home.rent_monthly)} charges comprises, dont "
                     f"{_eur(home.rent_charges_monthly)} de charges récupérables retirées : "
                     f"{_eur(home.rent_hc)} hors charges retenus.")
    if home.building and "co_ownership_annual" in used:
        co_ownership = (f"Immeuble entier de {home.dwellings} logements : pas de copropriété, "
                        "le gros entretien des parties communes (toiture, façade, réseaux) "
                        "est compté dans l'entretien.")
    else:
        co_ownership = (f"Charges de copropriété non récupérables {_eur(costs['co_ownership'])} "
                        f"par an{tag('co_ownership_annual')}.")
    insured = "de l'immeuble" if home.building else "propriétaire non occupant"
    lines += [
        f"Vacance {_num(vacancy)} mois par an et provision d'impayés {_num(unpaid)} % des loyers"
        f"{tag('vacancy_months', 'unpaid_pct')}.",
        f"Taxe foncière {_eur(costs['property_tax'])} par an{tag('property_tax_annual')}.",
        co_ownership,
        f"Assurance {insured} {_eur(costs['insurance'])} par an{tag('insurance_annual')}.",
        f"Entretien {_num(maintenance)} % des loyers, gestion {_num(management)} %"
        f"{tag('maintenance_pct', 'management_pct')}.",
    ]
    if loan["source"] == "given":
        lines.append(f"Mensualité donnée : {_eur(loan['monthly_payment'])}, soit un prêt "
                     f"d'environ {_eur(loan['amount'])} à {_num(loan['rate_pct'], 2)} % sur "
                     f"{loan['years']} ans.")
    else:
        lines.append(f"Prêt de {_eur(loan['amount'])} sur {loan['years']} ans à "
                     f"{_num(loan['rate_pct'], 2)} %, frais de notaire {_eur(notary)} financés"
                     f"{', apport de 10 % du prix (hypothèse par défaut)' if 'down_payment' in used else ''}.")
    if terms.rate_pct is None:
        lines.append("Taux indicatif : à remplacer par celui d'une banque ou d'un courtier.")
    lines.append(f"Fiscalité : {REGIMES[regime]}{tag('tax_regime')}, tranche {bracket} %"
                 f"{tag('tax_bracket_pct')} + prélèvements sociaux {_num(social)} %.")
    lines.append("Première année de détention : les intérêts baissent ensuite, "
                 "l'impôt au réel monte.")
    return lines


def _warnings(regime: str, collected: float, deficit: float, before_tax: float,
              used: list[str]) -> list[str]:
    warn = []
    ceiling = MICRO_CEILING.get(regime)
    if ceiling and collected > ceiling:
        warn.append(f"Loyers au-dessus de {_eur(ceiling)} : le régime micro n'est plus "
                    "possible, le réel s'applique.")
    if deficit:
        warn.append(f"Résultat fiscal négatif ({_eur(-deficit)}) : impôt nul, et ce déficit "
                    "est reportable (en location nue, imputable sur le revenu global "
                    "jusqu'à 10 700 € par an hors intérêts) — gain non compté ici.")
    if regime == "lmnp_reel":
        warn.append("LMNP au réel : depuis 2025, les amortissements déduits sont "
                    "réintégrés dans la plus-value à la revente.")
    if before_tax < 0:
        warn.append("Effort d'épargne : le loyer ne couvre pas le crédit et les charges.")
    if "tax_bracket_pct" in used:
        warn.append("Tranche d'imposition non donnée : 30 % retenue, à confirmer.")
    return warn


def _num(v: float, decimals: Optional[int] = None) -> str:
    """« 17,2 », « 3,45 », « 1 » : a French decimal comma, never « 17.2 »."""
    text = f"{v:.{decimals}f}" if decimals is not None else f"{v:g}"
    return text.replace(".", ",")


def _eur(v: float) -> str:
    return borrowing._eur(v).replace("-", "−")
