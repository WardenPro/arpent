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
- owner's costs: taxe foncière (the one given; else the one the ad says; else
  the commune's estimate from `arpent.property_tax`, when the caller passes
  them; else one month of rent), non-recoverable co-ownership charges,
  landlord insurance (PNO), management fees, upkeep provision. A whole
  building (`units` ≥ 2) has no co-ownership: its owner insures and keeps up
  the whole of it, so the insurance and upkeep defaults are a building's —
  also for one flat over a shop (`lots`), or when nobody said how many
  dwellings it has (`property_type="building"` alone): a count is never asked
  for at the price of inventing one; a
  house (`property_type="house"`) has none either, and its own defaults;
- works at purchase (`works_cost`): paid by the loan (`works_financed`) or the
  down payment, counted in the investment; deducted the first year in réel,
  depreciated in LMNP réel, nothing in a micro regime;
- loan: the payment given, or the one `borrowing.financing` gives for the
  price and the works — the same formula as the listing page and
  `borrowing_capacity`;
- tax: income tax at the marginal rate plus social levies on the taxable
  rental income of the chosen regime (micro-foncier 30 % allowance, réel
  with interest deducted, LMNP micro-BIC 50 %, LMNP réel with depreciation).
  A loss is taxed at zero. In réel, the part of it that is not interest
  comes off the household's other income, up to 10 700 € (CGI art. 156,
  I-3°): an income-tax saving at the marginal rate, counted; the rest of the
  loss, carried forward, is mentioned, not computed.
  The four regimes are computed side by side (`regimes`), and a better one
  than the regime chosen is said. A regime the rents are not allowed is never
  the headline: above the ceiling of a micro regime the sums run on its réel,
  and a shop is never let as LMNP;
- furnished or not (`furnished`): the state the rent given stands for. A
  furnished home rents for more, so when it is known the regimes of the other
  state are compared on that rent moved by the premium, and say so
  (`rent_adjusted`). The rent given is never changed: the headline runs on it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Optional

from .. import rents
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
# What the law puts in the place of a regime not allowed: the réel above a micro
# ceiling, the location nue for a shop.
REEL_OF = {"micro_foncier": "reel", "lmnp_micro": "lmnp_reel"}
BARE_OF = {"lmnp_micro": "micro_foncier", "lmnp_reel": "reel"}
TAX_BRACKETS = (0, 11, 30, 41, 45)
SOCIAL_PCT = 17.2
# LMNP réel: the building (not the land, ~15 % of the price) over 30 years,
# the furniture over 7.
BUILDING_SHARE, BUILDING_YEARS, FURNITURE_YEARS = 0.85, 30, 7
# LMNP réel: renovation works (insulation, heating, windows) are a component of
# the building with a shorter life than its walls; 15 years is the usual middle
# of the 10–20 years accountants give them.
WORKS_YEARS = 15
# Location nue au réel: the loss from costs other than loan interest comes off
# the household's other income up to this much a year (CGI art. 156, I-3°).
# It is 21 400 € for energy works that take a let home from E, F or G up to
# A–D, paid in 2026 or 2027 (loi n° 2026-103 du 19 février 2026, loi de
# finances pour 2026, which extended the 2023–2025 measure): the tool cannot
# know the DPE after the works, so it keeps 10 700 € and says so.
GLOBAL_DEFICIT_CEILING = 10_700
ENERGY_DEFICIT_CEILING = 21_400
# A better regime is pointed out from this monthly gain on: below, it is noise.
BETTER_REGIME_EUR = 10

# What works at purchase do to the tax of each regime, the first year.
WORKS_TAX = {"micro_foncier": "none", "reel": "deducted", "lmnp_micro": "none",
             "lmnp_reel": "depreciated"}

# What the property is: it decides the co-ownership, insurance and upkeep defaults.
PROPERTY_TYPES = {"apartment": "appartement", "house": "maison", "building": "immeuble"}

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
    # A house: no co-ownership, the owner insures the whole house, not a lot
    # whose walls the syndic's policy covers — PNO quotes for a house average
    # 240 € (Meilleurtaux, simulations May–Oct. 2025) to 300 € a year
    # (Magnolia, 2026), against 120–150 € for a flat. And the owner keeps up
    # roof, front, outside joinery and grounds that charges pay in a flat
    # (the tenant does the small upkeep, décret 87-712): 10 % of the rents,
    # 0.5–1 % of the value a year at the usual 5–8 % gross yields — the low end
    # of the « 1 % de la valeur par an » rule for a house one lives in.
    "house_insurance_annual": 250.0,
    "house_maintenance_pct": 10.0,
    "tax_regime": "micro_foncier",
    "tax_bracket_pct": 30,
}


# A lot of a property let piece by piece (`lots`): what it is, and where its
# rent comes from — read in the ad, estimated, or given by the person.
LOT_KINDS = ("logement", "garage", "local", "autre")
LOT_SOURCES = {"annonce": "annonce", "estime": "estimé", "utilisateur": "donné"}
MAX_LOTS = 30


@dataclass(frozen=True)
class Lot:
    """One rented unit: its rent hors charges, and the recoverable charges the
    tenant pays on top (never an income). A rent written « CC » is passed as
    its rent hors charges plus its charges."""
    kind: str
    rent_monthly: float
    source: str
    charges_monthly: float = 0.0
    label: Optional[str] = None
    quote: Optional[str] = None

    def __post_init__(self) -> None:
        if self.kind not in LOT_KINDS:
            raise ValueError(f"kind : {' | '.join(LOT_KINDS)}")
        if self.source not in LOT_SOURCES:
            raise ValueError(f"source : {' | '.join(LOT_SOURCES)}")
        if not math.isfinite(self.rent_monthly) or self.rent_monthly <= 0:
            raise ValueError("rent_monthly : le loyer hors charges du lot, un montant positif")
        if not math.isfinite(self.charges_monthly) or self.charges_monthly < 0:
            raise ValueError("charges_monthly : un montant positif ou nul")

    @property
    def name(self) -> str:
        return self.label or self.kind

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.name, "rent_monthly": round(self.rent_monthly, 2),
                "charges_monthly": round(self.charges_monthly, 2), "source": self.source,
                "quote": self.quote}


def lots_from(raw: Any) -> tuple[Lot, ...]:
    """The `lots` a caller sent (JSON objects), checked one by one; the
    extractor's own keys (`basis`, `amount`, `period`) are allowed and unused."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("lots : une liste d'au moins un lot")
    if len(raw) > MAX_LOTS:
        raise ValueError(f"lots : {MAX_LOTS} au plus")
    out = []
    for n, r in enumerate(raw, 1):
        if not isinstance(r, dict):
            raise ValueError(f"lot {n} : un objet {{kind, rent_monthly, source, …}}")
        rent, charges = r.get("rent_monthly"), r.get("charges_monthly")
        if isinstance(rent, bool) or not isinstance(rent, (int, float)):
            raise ValueError(f"lot {n} : rent_monthly (hors charges) est obligatoire — un loyer "
                             "CC : passe son hors charges et ses charges en charges_monthly")
        if charges is not None and (isinstance(charges, bool)
                                    or not isinstance(charges, (int, float))):
            raise ValueError(f"lot {n} : charges_monthly doit être un montant")
        label, quote = r.get("label"), r.get("quote")
        try:
            # A kind or a source missing reads "None": refused as any unknown one.
            out.append(Lot(str(r.get("kind")), float(rent), str(r.get("source")),
                           float(charges or 0.0),
                           str(label).strip()[:60] or None if label else None,
                           str(quote).strip()[:400] or None if quote else None))
        except ValueError as e:
            raise ValueError(f"lot {n} : {e}") from None
    return tuple(out)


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
    property_type: Optional[str] = None  # apartment | house | building
    works_cost: float = 0.0  # works at purchase (renovation, DPE)
    lots: tuple[Lot, ...] = ()
    furnished: Optional[bool] = None  # the state the rent stands for; None, not said
    furnished_premium_pct: Optional[float] = None  # rent_estimate's; None, the national one
    shops: int = 0  # « local commercial », beside the dwellings: the lots', or the ad's

    @property
    def kind(self) -> str:
        """apartment, house or building: the type given, else a building from
        two dwellings on, else a flat."""
        return self.property_type or ("building" if self.dwellings > 1 else "apartment")

    @property
    def dwellings(self) -> int:
        """How many dwellings are sold together: one when not said."""
        return int(self.units or 1)

    @property
    def premises(self) -> int:
        """Dwellings and shops of a building, each insured: at least the two it
        takes to make one, when their number is not known."""
        return max(2, int(self.units or 0) + self.shops)

    @property
    def described(self) -> str:
        """« Immeuble entier de 4 logements », « … (1 logement et 1 local commercial) »."""
        homes = int(self.units or 0)
        if not self.shops:
            return f"de {homes} logement{'s' if homes > 1 else ''}" if homes else (
                "(nombre de logements non donné)")
        shops = f"{self.shops} {'locaux commerciaux' if self.shops > 1 else 'local commercial'}"
        said = f"{homes} logement{'s' if homes > 1 else ''}" if homes else "logements non comptés"
        return f"({said} et {shops})"

    @classmethod
    def from_lots(cls, price: float, lots: tuple[Lot, ...], **given: Any) -> Rental:
        """The property let lot by lot: its rent is the lots' rents hors charges,
        its charges theirs; several dwellings, or one and a shop, make a building
        unless `units` or `property_type` says."""
        if not lots:
            raise ValueError("lots : au moins un lot")
        if given.get("rent_charges_monthly") is not None:
            raise ValueError("rent_charges_monthly : avec lots, les charges vont dans chaque "
                             "lot (charges_monthly)")
        given.pop("rent_charges_monthly", None)
        rent = sum(lot.rent_monthly for lot in lots)
        charges = sum(lot.charges_monthly for lot in lots)
        homes = sum(1 for lot in lots if lot.kind == "logement")
        shops = sum(1 for lot in lots if lot.kind == "local")
        if given.get("units") is None and homes and homes + shops > 1:
            given["units"] = homes
        if given.get("property_type") is None and homes + shops > 1:
            given["property_type"] = "building"
        given["shops"] = shops
        return cls(price, rent + charges, rent_charges_monthly=charges or None, lots=lots,
                   **given)

    @property
    def building(self) -> bool:
        """Several dwellings sold together: an immeuble de rapport, not a flat."""
        return self.kind == "building"

    @property
    def rent_hc(self) -> float:
        """The rent the calculation runs on: charges taken out."""
        return self.rent_monthly - (self.rent_charges_monthly or 0.0)

    def rent_as(self, furnished: bool, premium_pct: float) -> float:
        """The rent hors charges were the homes let in the other state: a
        garage or a shop beside them asks the same."""
        if self.furnished is None or furnished == self.furnished:
            return self.rent_hc
        factor = 1 + premium_pct / 100
        homes = (sum(lot.rent_monthly for lot in self.lots if lot.kind == "logement")
                 if self.lots else self.rent_hc)
        return self.rent_hc + homes * ((factor if furnished else 1 / factor) - 1)

    def __post_init__(self) -> None:
        premium = self.furnished_premium_pct
        if premium is not None and not 0 <= premium <= 100:
            raise ValueError("furnished_premium_pct entre 0 et 100 %")
        for name in ("price", "rent_monthly"):
            v = getattr(self, name)
            if not math.isfinite(v) or v <= 0:
                raise ValueError(f"{name} doit être un montant positif")
        for name in ("co_ownership_annual", "property_tax_annual", "insurance_annual",
                     "furniture_cost", "works_cost"):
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
        if self.property_type is not None and self.property_type not in PROPERTY_TYPES:
            raise ValueError(f"property_type inconnu : {self.property_type} "
                             f"({', '.join(PROPERTY_TYPES)})")
        several = (self.units or 1) > 1
        if self.property_type in ("apartment", "house") and several:
            raise ValueError(f"units {self.dwellings} avec property_type {self.property_type} : "
                             "plusieurs logements vendus ensemble, c'est property_type building")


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
                    monthly_payment: Optional[float] = None,
                    works_financed: bool = True,
                    property_tax_estimate: Optional[dict[str, Any]] = None,
                    furnished_premium: Optional[dict[str, Any]] = None,
                    property_tax_ad: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`property_tax_ad`: the taxe foncière the ad says, {amount, quote}
    (`listing_facts`), used when none was given: it is this property's, where
    the estimate is the commune's. `property_tax_estimate`: what `property_tax.for_cashflow` answered for
    the commune, used when neither gave one. Its TEOM is left out:
    the tenant pays it back with the charges. An answer with an `error` keeps
    the month of rent, and says why. `furnished_premium`: `rents.premium` for
    the commune, when the caller knows it; else the national one."""
    used: list[str] = []
    vacancy = _pick(home.vacancy_months, "vacancy_months", used)
    unpaid = _pick(home.unpaid_pct, "unpaid_pct", used)
    maintenance = _pick(home.maintenance_pct, "maintenance_pct", used)
    management = _pick(home.management_pct, "management_pct", used)
    insurance = _pick(home.insurance_annual, "insurance_annual", used)
    if home.kind != "apartment":
        if home.maintenance_pct is None:
            maintenance = DEFAULTS[f"{home.kind}_maintenance_pct"]
        if home.insurance_annual is None:
            insurance = (DEFAULTS["building_insurance_per_unit"] * home.premises
                         if home.building else DEFAULTS["house_insurance_annual"])
    co_ownership = _pick(home.co_ownership_annual, "co_ownership_annual", used)
    estimated, missed = None, None
    ad_tax = property_tax_ad if home.property_tax_annual is None else None
    if ad_tax is not None:
        property_tax = float(ad_tax["amount"])
    elif home.property_tax_annual is None:
        used.append("property_tax_annual")
        if property_tax_estimate is not None and "error" in property_tax_estimate:
            missed = property_tax_estimate["error"]
        if property_tax_estimate is not None and missed is None:
            estimated = property_tax_estimate
            property_tax = float(estimated["estimate"]["property_tax"])
        else:
            # equivalent mutant: the default is one month, and × 1 and ÷ 1 are the same
            property_tax = home.rent_hc * DEFAULTS["property_tax_months"]
    else:
        property_tax = home.property_tax_annual
    regime = _pick(tax.regime, "tax_regime", used)
    if tax.regime is None and home.furnished:
        regime = "lmnp_micro"  # a furnished rent is not taxed as a location nue
    bracket = _pick(tax.bracket_pct, "tax_bracket_pct", used)

    rent = home.rent_hc
    rent_year = rent * 12

    def costs_of(rent: float) -> tuple[float, dict[str, float]]:
        """The rent collected over the year, and what the owner pays on it."""
        collected = rent * (12 - vacancy) * (1 - unpaid / 100)
        return collected, {
            "property_tax": property_tax,
            "co_ownership": co_ownership,
            "insurance": insurance,
            "management": collected * management / 100,
            "maintenance": rent * 12 * maintenance / 100,
        }

    collected, costs = costs_of(rent)
    owner_costs = sum(costs.values())
    asked = regime
    if home.shops:
        regime = BARE_OF.get(regime, regime)
    if collected > MICRO_CEILING.get(regime, math.inf):
        regime = REEL_OF[regime]

    # The loan: the payment given (its capital is found back from it, for the
    # interest a réel regime deducts), or the one the price and the works ask
    # for. Works not financed are paid on top of the down payment.
    works = home.works_cost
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
        cash_works = 0.0 if works_financed else works
        fin = borrowing.financing(home.price, down_payment + cash_works, terms, works=works)
        payment, loan, source = fin["monthly_payment"], fin["loan_amount"], "computed"
    interest = _first_year_interest(loan, terms.rate, months)
    loan_insurance = loan * terms.insurance_pct / 100

    def taxed(regime: str, collected: float, owner_costs: float) -> tuple[float, float, float]:
        """The taxable income, the loss, and the part of the loss set off
        against the household's other income, of one regime, first year."""
        if regime in ALLOWANCE:
            return collected * (1 - ALLOWANCE[regime]), 0.0, 0.0
        # Réel: the works are a cost of the year they are paid (upkeep,
        # repairs, improvement); LMNP réel depreciates them instead.
        costs = owner_costs + (works if regime == "reel" else 0.0)
        taxable = collected - costs - interest - loan_insurance
        if regime == "lmnp_reel":
            depreciation = (home.price * BUILDING_SHARE / BUILDING_YEARS
                            + home.furniture_cost / FURNITURE_YEARS + works / WORKS_YEARS)
            # Depreciation cannot create a loss: it only brings the result to zero.
            taxable -= min(max(0.0, taxable), depreciation)
        loss = max(0.0, -taxable)
        # Location nue: the loss is the interest's first (carried forward on
        # rents only), the rest comes off the other income, up to the ceiling.
        imputed = min(loss, costs, GLOBAL_DEFICIT_CEILING) if regime == "reel" else 0.0
        return max(0.0, taxable), loss, imputed

    rate = (bracket + tax.social_pct) / 100

    def tax_of(regime: str, collected: float, owner_costs: float) -> float:
        """Tax on the rents, less the income tax the imputed loss saves (no
        social levies on the other income)."""
        taxable, _, imputed = taxed(regime, collected, owner_costs)
        return float(taxable * rate - imputed * bracket / 100)

    taxable, deficit, imputed = taxed(regime, collected, owner_costs)
    income_tax = tax_of(regime, collected, owner_costs)

    before_tax = collected - owner_costs - payment * 12
    after_tax = before_tax - income_tax
    # Every regime on the same figures, so that the one chosen is not the only
    # one seen: the regime moves the result more than most of the defaults.
    premium = _premium(home, furnished_premium)
    # The regime chosen contradicts the state said: nothing tells which of the
    # two is meant, so no rent is moved and a warning asks.
    clash = home.furnished is not None and home.furnished != _is_furnished(regime)
    regimes = []
    for name in REGIMES:
        allowed = not (home.shops and _is_furnished(name))
        its_rent = rent if clash or premium is None or not allowed else home.rent_as(
            _is_furnished(name), premium["pct"])
        its_collected, its_costs = costs_of(its_rent)
        its_owner_costs = sum(its_costs.values())
        other = tax_of(name, its_collected, its_owner_costs)
        regimes.append({
            "regime": name, "label": REGIMES[name], "short": SHORT[name],
            "chosen": name == regime,
            "available": allowed and its_collected <= MICRO_CEILING.get(name, math.inf),
            "income_tax": round(other / 12),
            "cashflow_after_tax": round(
                (its_collected - its_owner_costs - payment * 12 - other) / 12),
            "rent_monthly": round(its_rent),
            "rent_adjusted": its_rent != rent,
        })
    invested = home.price + notary + home.furniture_cost + works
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
            "deficit": round(deficit),
            "deficit_on_income": round(imputed),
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
        "property_type": home.kind,
        "regimes": regimes,
        "furnished": home.furnished,
        "furnished_premium": premium,
        "defaults_used": used,
        # The figure each cost and term was computed with, given or default:
        # what the card's « Modifier » form starts from.
        "figures": {
            "vacancy_months": vacancy, "unpaid_pct": unpaid, "maintenance_pct": maintenance,
            "management_pct": management, "insurance_annual": round(insurance),
            "co_ownership_annual": round(co_ownership), "property_tax_annual": round(property_tax),
            "down_payment": None if down_payment is None else round(down_payment),
            "tax_bracket_pct": bracket, "furnished": home.furnished,
            "furnished_premium_pct": premium and premium["pct"],
        },
    }
    if works:
        out["works"] = {"cost": round(works), "financed": works_financed,
                        "tax": WORKS_TAX[regime]}
    if ad_tax is not None:
        out["property_tax_ad"] = {"amount": round(property_tax), "quote": ad_tax["quote"]}
    if estimated is not None:
        est = estimated["estimate"]
        out["property_tax_estimate"] = {
            "commune": estimated["commune"], "insee": estimated["insee"],
            "year": estimated["year"], "low": est["property_tax_low"],
            "high": est["property_tax_high"], "teom": est["teom"],
            "source": estimated["source"],
        }
    if home.lots:
        out["lots"] = [lot.as_dict() for lot in home.lots]
    out["assumptions"] = _assumptions(home, terms, out, used, vacancy, unpaid, maintenance,
                                      management, regime, bracket, tax.social_pct, notary)
    out["warnings"] = _warnings(home, asked, regime, collected, deficit, imputed, bracket,
                                before_tax, used)
    if missed:
        out["warnings"].append(f"Taxe foncière non estimée ({missed}) : un mois de loyer "
                               "retenu.")
    guessed = [lot for lot in home.lots if lot.source == "estime"]
    if guessed:
        out["warnings"].append(
            "Loyers estimés, pas lus dans l'annonce : "
            f"{', '.join(f'{lot.name} {_eur(lot.rent_monthly)}' for lot in guessed)} "
            "— à confirmer par un bail ou une agence.")
    best = max((r for r in regimes if r["available"]), key=lambda r: r["cashflow_after_tax"])
    gain = best["cashflow_after_tax"] - out["monthly"]["cashflow_after_tax"]
    # equivalent mutant: None is as falsy as False
    said = False
    if gain >= BETTER_REGIME_EUR:
        # Unknown state, LMNP better: this line already says the rent is not adjusted.
        said = home.furnished is None and _is_furnished(best["regime"])
        furnished = _best_note(home, best)
        out["warnings"].append(
            f"Régime le plus favorable ici : {best['label']}, {_eur(best['cashflow_after_tax'])} "
            f"par mois après impôt ({_eur(gain)} de plus){furnished}.")
    if not said and (line := _furnished_warning(home, regimes, premium, clash)):
        out["warnings"].append(line)
    sign = "positif" if after_tax >= 0 else "négatif"
    out["summary"] = (
        f"Cash-flow {sign} de {_eur(abs(after_tax) / 12)} par mois après impôt "
        f"({_signed(before_tax / 12)} avant impôt), soit {_eur(after_tax)} sur la première année."
    )
    out["next"] = ("Ces chiffres sont un calcul, pas un avis : dis ce que tu en penses "
                   "(le bien vaut-il le coup, quoi négocier, quel régime choisir) et quels "
                   "chiffres réels changeraient le plus le résultat.")
    return out


def _is_furnished(regime: str) -> bool:
    return regime.startswith("lmnp")


def _premium(home: Rental, local: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The gap between the two states, and where it comes from; None when the
    state of the rent given is not known, as nothing is adjusted then."""
    if home.furnished is None:
        return None
    if home.furnished_premium_pct is None:
        return local or rents.national_premium(home.property_type)
    return {"pct": home.furnished_premium_pct, "origin": "given",
            "source": "prime donnée avec le calcul", "source_url": None,
            "n_furnished": None, "n_unfurnished": None, "note": None}


def _best_note(home: Rental, best: dict[str, Any]) -> str:
    """What the better regime's figure holds that the headline does not."""
    if not _is_furnished(best["regime"]):
        return (f" ; loyer ramené à {_eur(best['rent_monthly'])} en non meublé"
                if best["rent_adjusted"] else "")
    if home.furnished is None:
        return " ; en meublé, le loyer et le mobilier ne sont pas ajustés"
    if not best["rent_adjusted"]:
        return ""
    furniture = "" if home.furniture_cost else ", mobilier à acheter non compté"
    return f" ; loyer porté à {_eur(best['rent_monthly'])} en meublé{furniture}"


def _furnished_warning(home: Rental, regimes: list[dict[str, Any]],
                       premium: Optional[dict[str, Any]], clash: bool) -> Optional[str]:
    """What the comparison of the regimes did with the rent given."""
    if premium is None:
        return ("Meublé ou non, l'état du logement n'est pas donné : les régimes de location "
                "nue et LMNP sont comparés au même loyer, alors qu'un meublé se loue en "
                "général plus cher.")
    state = "meublé" if home.furnished else "non meublé"
    if clash:
        return (f"Le loyer saisi est celui d'un logement {state}, le régime choisi celui d'une "
                f"location {'nue' if home.furnished else 'meublée'} : le calcul garde le loyer "
                "saisi pour tous les régimes, à revoir.")
    adjusted = next((r for r in regimes if r["rent_adjusted"]), None)
    if adjusted is None:
        return None
    other = "de location nue" if home.furnished else "LMNP"
    return (f"Loyer saisi pour un logement {state}, gardé tel quel ; les régimes {other} sont "
            f"comparés avec {_eur(adjusted['rent_monthly'])} par mois (prime du meublé "
            f"{_num(premium['pct'])} %, {premium['source']}).")


def _assumptions(home: Rental, terms: borrowing.LoanTerms, out: dict[str, Any],
                 used: list[str], vacancy: float, unpaid: float, maintenance: float,
                 management: float, regime: str, bracket: int, social: float,
                 notary: float) -> list[str]:
    def tag(*names: str) -> str:
        return " (hypothèse par défaut)" if any(n in used for n in names) else ""

    costs = out["annual"]["owner_costs_detail"]
    loan = out["loan"]
    lines = []
    if home.lots:
        lines.append(_lots_line(home))
    elif home.rent_charges_monthly:
        lines.append(f"Loyer {_eur(home.rent_monthly)} charges comprises, dont "
                     f"{_eur(home.rent_charges_monthly)} de charges récupérables retirées : "
                     f"{_eur(home.rent_hc)} hors charges retenus.")
    if home.building and "co_ownership_annual" in used:
        co_ownership = (f"Immeuble entier {home.described} : pas de copropriété, "
                        "le gros entretien des parties communes (toiture, façade, réseaux) "
                        "est compté dans l'entretien.")
    elif home.kind == "house" and "co_ownership_annual" in used:
        co_ownership = ("Maison : pas de copropriété, mais le propriétaire porte toiture, "
                        "façade et extérieurs : assurance propriétaire non occupant d'une "
                        "maison et entretien plus élevés qu'en appartement.")
    else:
        co_ownership = (f"Charges de copropriété non récupérables {_eur(costs['co_ownership'])} "
                        f"par an{tag('co_ownership_annual')}.")
    insured = {"building": "de l'immeuble",
               "house": "propriétaire non occupant (maison)"}.get(home.kind,
                                                                  "propriétaire non occupant")
    lines += [
        f"Vacance {_num(vacancy)} mois par an et provision d'impayés {_num(unpaid)} % des loyers"
        f"{tag('vacancy_months', 'unpaid_pct')}.",
        _property_tax_line(out, costs["property_tax"], tag("property_tax_annual")),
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
    if "works" in out:
        lines += _works_lines(out["works"], loan["source"])
    lines.append("Première année de détention : les intérêts baissent ensuite, "
                 "l'impôt au réel monte.")
    return lines


def _property_tax_line(out: dict[str, Any], amount: float, tag: str) -> str:
    if ad := out.get("property_tax_ad"):
        return f"Taxe foncière {_eur(amount)} par an, lue dans l'annonce (« {ad['quote']} »)."
    est = out.get("property_tax_estimate")
    if est is None:
        return f"Taxe foncière {_eur(amount)} par an{tag}."
    return (f"Taxe foncière estimée {_eur(amount)} par an (taux {est['commune']} "
            f"{est['year']}, fourchette {_eur(est['low'])} – {_eur(est['high'])}), hors TEOM "
            f"de {_eur(est['teom'])} récupérable sur les locataires.")


def _works_lines(works: dict[str, Any], source: str) -> list[str]:
    """How the works are paid, and what they do to the tax this year and after."""
    cost = _eur(works["cost"])
    if not works["financed"]:
        paid = "payés comptant, en plus de l'apport"
    elif source == "given":
        paid = "financés par le prêt (supposés compris dans la mensualité donnée)"
    else:
        paid = "financés par le prêt"
    treatment = works["tax"]
    if treatment == "deducted":
        tax = ("supposés d'entretien, de réparation ou d'amélioration (rénovation énergétique "
               "comprise), donc déduits en entier des loyers de la première année ; un "
               "agrandissement ou une reconstruction ne se déduirait pas")
        after = ("Les années suivantes, plus de travaux à déduire : l'impôt remonte, et le "
                 "déficit non imputé sur le revenu global s'impute sur les loyers des 10 "
                 "années suivantes.")
    elif treatment == "depreciated":
        tax = (f"amortis sur {WORKS_YEARS} ans en LMNP au réel ({_eur(works['cost'] / WORKS_YEARS)} "
               "par an), sans créer de déficit")
        after = (f"Les années suivantes, l'amortissement des travaux continue {WORKS_YEARS} ans ; "
                 "la part non déduite faute de bénéfice se reporte sans limite de durée.")
    else:
        tax = "sans effet sur l'impôt en régime micro : l'abattement forfaitaire couvre tout"
        after = ("Au réel, ces travaux seraient déduits (location nue) ou amortis (LMNP) : "
                 "voir la comparaison des régimes.")
    return [f"Travaux à l'achat {cost}, {paid}, comptés dans l'investissement ; {tax}.", after]


def _lots_line(home: Rental) -> str:
    """« Loyers par lot : T2 300 € (annonce), garage 50 € (annonce)… : 1 445 €
    hors charges par mois. »"""
    each = ", ".join(f"{lot.name} {_eur(lot.rent_monthly)} ({LOT_SOURCES[lot.source]})"
                     for lot in home.lots)
    charges = home.rent_charges_monthly
    extra = (f", plus {_eur(charges)} de charges récupérables payées par les locataires, "
             "qui ne sont pas un revenu" if charges else "")
    return f"Loyers par lot : {each} — {_eur(home.rent_hc)} hors charges par mois{extra}."


def _warnings(home: Rental, asked: str, regime: str, collected: float, deficit: float, imputed: float,
              bracket: int, before_tax: float, used: list[str]) -> list[str]:
    warn = []
    if home.shops:
        warn.append("Local commercial : il ne se loue pas en LMNP, les régimes du meublé sont "
                    "écartés pour l'ensemble ; un logement meublé à côté en relèverait seul, "
                    "calcul à part.")
    micro = BARE_OF.get(asked, asked) if home.shops else asked
    if micro != regime:
        warn.append(f"Loyers au-dessus de {_eur(MICRO_CEILING[micro])} : le régime micro n'est "
                    "plus possible, le calcul est fait au réel.")
    if deficit and regime == "reel":
        rest = deficit - imputed
        carried = (f" ; le reste ({_eur(rest)}) se reporte sur les revenus fonciers des "
                   "10 années suivantes, gain non compté ici" if round(rest) else "")
        warn.append(f"Résultat fiscal négatif ({_eur(-deficit)}) : déficit foncier, dont "
                    f"{_eur(imputed)} imputés sur le revenu global, soit "
                    f"{_eur(imputed * bracket / 100)} d'impôt sur le revenu en moins à la "
                    f"tranche {bracket} % (comptés ici, rendus à la déclaration de l'année "
                    "suivante ; le bien doit rester loué jusqu'au 31 décembre de la 3e année "
                    f"après){carried}.")
        if home.works_cost and imputed >= GLOBAL_DEFICIT_CEILING:
            warn.append(f"Plafond de {_eur(GLOBAL_DEFICIT_CEILING)} retenu : il passe à "
                        f"{_eur(ENERGY_DEFICIT_CEILING)} si les travaux font passer le DPE "
                        "de E, F ou G à A, B, C ou D (dépenses payées en 2026 ou 2027, loi de "
                        "finances pour 2026) — à vérifier avec l'audit énergétique.")
    elif deficit:
        # LMNP réel: a loss comes off furnished-letting profits only.
        warn.append(f"Résultat fiscal négatif ({_eur(-deficit)}) : impôt nul, et ce déficit "
                    "est reportable sur les revenus de location meublée des 10 années "
                    "suivantes — gain non compté ici.")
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


def _signed(v: float) -> str:
    """« +150 € », « −241 € », « 0 € »: next to a cash-flow called négatif, a
    positive figure before tax must not read as a loss."""
    euros = round(v)
    return f"+{_eur(euros)}" if euros > 0 else _eur(euros)


def _eur(v: float) -> str:
    return borrowing._eur(v).replace("-", "−")
