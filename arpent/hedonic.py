"""What a car should cost, fitted from its own market.

The car detector's reference used to be the median of the k nearest ads in
(year, mileage). That works in the middle of a cohort and misleads at its
edges: the 20 nearest examples of a 2016 Clio at 210 000 km are mostly cars
with 60 000 km less, so the median they set is a price no such car sells for,
and the "discount" it produces is really the mileage.

So the reference is a regression instead — a hedonic price model, the standard
tool for exactly this problem:

    log(price) = a + b_year·(year − year₀) + b_km·(km / 100 000)
                   + fuel dummies + gearbox dummies
                   + trim dummies + department dummies

Log price, not price, because depreciation is multiplicative: a year costs a
Clio ~8 % and a Panamera ~8 %, not both 1 200 €. Fitted per (brand, model),
because those percentages differ by model.

What this buys over a median:

* **An expected price for the exact car**, mileage and age included, instead of
  for the middle of a neighbourhood of cars.
* **A residual with a scale.** σ of the residuals is the dispersion the model
  cannot explain, so a listing 25 % below expectation in a tight market
  (σ = 8 %) and one 25 % below in a scattered one (σ = 30 %) stop looking
  alike — the first is a find, the second is noise.
* **A prediction interval**, which a median never had.

What the model sees, and what it still does not:

* **The trim** (finition), read from the ad's title by `trims.extract_trim` in
  the caller. Without it a Golf GTI and a Golf Life of the same year and
  mileage were one car to the model, and their gap went into σ, inflating it.
  An ad naming no trim is the reference, so each trim's premium is measured
  against plain ads rather than against whichever trim happens to be common.
* **The department**, when the cohort spans several: the most frequent one is
  the reference. A single-department cohort has no such term at all.
* **Not seen:** options outside the trim (sunroof, leather, towbar), condition,
  maintenance history, number of owners. They stay in σ, which is why σ is
  reported next to every expected price.

Fitted with plain OLS on the normal equations. The rows are few (a cohort, not
the market) and the parameters fewer still: a dummy is only fitted while the
rows carry ROWS_PER_PARAM of them per parameter. The solve is pure Python, so
its cost grows with n·p², which is why the parameter count stays guarded.
Two passes, the second on rows within 3 robust σ of the first — a single €300
wreck in a 40-car cohort otherwise drags the whole curve.

The fit is **refused** rather than trusted when it cannot be sound: too few
rows for the number of parameters, a mileage coefficient that comes out
positive (more km, more money), or a σ so wide the model says nothing. The
caller then falls back to the k-nearest median, and says which one it used.
"""
from __future__ import annotations

import logging
import math
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Optional

from .scoring import MAD_SCALE, mad, median
from .text import fold

log = logging.getLogger(__name__)

# A fit needs rows to spare over its parameters, or it interpolates noise:
# 25 rows minimum, and at least 5 per parameter beyond that.
MIN_ROWS = 25
ROWS_PER_PARAM = 5

# A categorical level under this many rows is folded into the reference level
# instead of getting its own coefficient nobody can defend.
MIN_LEVEL_ROWS = 3

# Trim and department levels need more rows than fuel or gearbox. The live ads
# being graded are part of their own cohort, and a dummy fitted on k rows sets
# their mean residual to zero: it absorbs about 1/k of each member's own gap. At
# 3 rows a real bargain would lose a third of its z to its own trim or
# department. At 10 it loses at most a tenth. Under the bar the level folds into
# the reference, which is how every car was priced before these dummies existed:
# never worse than that.
MIN_EFFECT_ROWS = 10

# Residual scale bounds, in log points. Under 2 % the cohort is a handful of
# identical ads (often the same car posted twice) and every z blows up; over
# 60 % (±80 % in price) the model explains nothing worth scoring against.
SIGMA_MIN, SIGMA_MAX = 0.02, 0.60

# Trim threshold for the second pass, in robust σ.
TRIM_SIGMA = 3.0
_INTERVAL_SIGMAS = 1.96

# Sanity band on prices entering a fit: below this it is a deposit or a scam,
# above it a truck or a typo.
PRICE_MIN, PRICE_MAX = 300.0, 500_000.0

# How the audit trail names the reference trim: an ad whose title names none.
UNNAMED_TRIM = "sans finition lue"


@dataclass
class Fit:
    """A fitted price model for one (brand, model) cohort."""
    names: list[str]                      # coefficient names, aligned with beta
    beta: list[float]
    year0: int                            # centring year, so `a` is readable
    fuel_levels: list[str]                # dummy levels, reference level excluded
    gearbox_levels: list[str]
    n: int                                # rows kept by the trimmed refit
    n_raw: int                            # rows offered
    sigma: float                          # robust σ of residuals, log points
    r2: float
    years: list[int] = field(default_factory=list)
    kms: list[int] = field(default_factory=list)
    prices: list[float] = field(default_factory=list)
    # Trim and department dummies, empty when the cohort cannot carry them.
    # trim_reference is None when an ad naming no trim is the reference, which
    # is the usual case; otherwise it is the trim every ad names, the one left
    # out of the dummies.
    trim_levels: list[str] = field(default_factory=list)
    dept_levels: list[str] = field(default_factory=list)
    trim_reference: Optional[str] = None
    dept_reference: Optional[str] = None

    def row(self, year: int, km: float, fuel: Optional[str],
            gearbox: Optional[str], *, trim: Optional[str] = None,
            department: Optional[str] = None) -> list[float]:
        """One design-matrix row, in the same order as `beta`."""
        x = [1.0, float(year - self.year0), float(km) / 100_000.0]
        f, g = fold(fuel), fold(gearbox)
        t, d = _key(trim), _key(department)
        x += [1.0 if f == lvl else 0.0 for lvl in self.fuel_levels]
        x += [1.0 if g == lvl else 0.0 for lvl in self.gearbox_levels]
        x += [1.0 if t == lvl else 0.0 for lvl in self.trim_levels]
        x += [1.0 if d == lvl else 0.0 for lvl in self.dept_levels]
        return x

    def expected(self, year: int, km: float, fuel: Optional[str] = None,
                 gearbox: Optional[str] = None, *, trim: Optional[str] = None,
                 department: Optional[str] = None) -> float:
        """The price this model predicts, in €.

        Without a trim or a department the reference one is used: an ad naming
        no trim, and the most frequent department of the cohort.
        """
        x = self.row(year, km, fuel, gearbox, trim=trim, department=department)
        return math.exp(sum(b * xi for b, xi in zip(self.beta, x, strict=True)))

    def z(self, price: float, year: int, km: float, fuel: Optional[str] = None,
          gearbox: Optional[str] = None, *, trim: Optional[str] = None,
          department: Optional[str] = None) -> float:
        """Residual in σ units, positive when the ad is *under* expectation.

        Same orientation as `scoring.robust_z`, so the two references feed the
        same ranking formula without a sign flip hiding somewhere.
        """
        exp_price = self.expected(year, km, fuel, gearbox,
                                  trim=trim, department=department)
        return self.residual_z(price, exp_price)

    def residual_z(self, price: float, expected: float) -> float:
        return (math.log(expected) - math.log(price)) / self.sigma

    def interval(self, year: int, km: float, fuel: Optional[str] = None,
                 gearbox: Optional[str] = None, sigmas: float = _INTERVAL_SIGMAS, *,
                 trim: Optional[str] = None,
                 department: Optional[str] = None) -> tuple[float, float]:
        """Prediction interval in €, from the residual scale."""
        exp_price = self.expected(year, km, fuel, gearbox,
                                  trim=trim, department=department)
        return self.price_interval(exp_price, sigmas)

    def price_interval(self, expected: float,
                       sigmas: float = _INTERVAL_SIGMAS) -> tuple[float, float]:
        return (expected * math.exp(-sigmas * self.sigma),
                expected * math.exp(sigmas * self.sigma))

    def as_dict(self) -> dict:
        """The audit trail: nobody should act on a coefficient they cannot see.

        `depreciation_*` restate the two coefficients that matter as the
        percentages a human argues about, rather than as log points.
        `trim_premiums_pct` and `department_effects_pct` do the same for the
        trim and department dummies, against their reference level.
        """
        by_name = dict(zip(self.names, self.beta, strict=True))
        return {
            "model": "hedonic",
            "n": self.n,
            "n_offered": self.n_raw,
            "sigma_pct": round((math.exp(self.sigma) - 1) * 100, 1),
            "r2": round(self.r2, 3),
            "depreciation_per_year_pct": round(
                (1 - math.exp(-by_name.get("year", 0.0))) * 100, 1),
            "depreciation_per_100k_km_pct": round(
                (1 - math.exp(by_name.get("km_100k", 0.0))) * 100, 1),
            "trim_reference": ((self.trim_reference or UNNAMED_TRIM)
                               if self.trim_levels else None),
            "trim_premiums_pct": {lvl: _premium_pct(by_name[f"trim:{lvl}"])
                                  for lvl in self.trim_levels},
            "department_reference": self.dept_reference if self.dept_levels else None,
            "department_effects_pct": {lvl: _premium_pct(by_name[f"dept:{lvl}"])
                                       for lvl in self.dept_levels},
            "terms": {k: round(v, 4) for k, v in by_name.items()},
            "year_range": [min(self.years), max(self.years)] if self.years else None,
            "km_range": [min(self.kms), max(self.kms)] if self.kms else None,
        }


def _premium_pct(coef: float) -> float:
    """A log-price coefficient as the percentage premium it stands for."""
    return round((math.exp(coef) - 1) * 100, 1)


def _key(value: Any) -> str:
    """A categorical value, folded. None and blanks are "", which no level is."""
    return fold(None if value is None else str(value))


def _solve(xtx: list[list[float]], xty: list[float]) -> Optional[list[float]]:
    """Gaussian elimination with partial pivoting, with a whisper of ridge.

    The ridge term is numerical, not statistical: it keeps a near-collinear
    design (a cohort where every diesel is also automatic) from dividing by
    something indistinguishable from zero. At 1e-9 of the trace it cannot move
    a coefficient anyone would notice.
    """
    p = len(xty)
    a = [row[:] + [xty[i]] for i, row in enumerate(xtx)]
    ridge = 1e-9 * sum(xtx[i][i] for i in range(p)) or 1e-12
    for i in range(p):
        a[i][i] += ridge
    for col in range(p):
        pivot = max(range(col, p), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None                      # singular: no usable fit
        a[col], a[pivot] = a[pivot], a[col]
        inv = 1.0 / a[col][col]
        for r in range(col + 1, p):
            factor = a[r][col] * inv
            if factor:
                for c in range(col, p + 1):
                    a[r][c] -= factor * a[col][c]
    beta = [0.0] * p
    for i in range(p - 1, -1, -1):
        s = a[i][p] - sum(a[i][c] * beta[c] for c in range(i + 1, p))
        beta[i] = s / a[i][i]
    return beta


def _ols(rows: list[list[float]], y: list[float]) -> Optional[list[float]]:
    """β minimising ‖Xβ − y‖², via the normal equations."""
    p = len(rows[0])
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for x, yi in zip(rows, y, strict=True):
        for i in range(p):
            xty[i] += x[i] * yi
            xi = x[i]
            for j in range(i, p):
                xtx[i][j] += xi * x[j]
    for i in range(p):                       # mirror the symmetric half
        for j in range(i):
            xtx[i][j] = xtx[j][i]
    return _solve(xtx, xty)


def _residuals(x: list[list[float]], y: list[float],
               beta: list[float]) -> tuple[list[float], float]:
    """Log-price errors and their robust scale for one fit."""
    errors = [yi - sum(b * xi for b, xi in zip(beta, xr, strict=True))
              for xr, yi in zip(x, y, strict=True)]
    return errors, MAD_SCALE * mad(errors)


def _counts(values: list[str]) -> dict[str, int]:
    return Counter(v for v in values if v)


def _ranked(counts: dict[str, int], min_rows: int = MIN_LEVEL_ROWS) -> list[str]:
    """Levels with enough rows to get a coefficient, most common first."""
    return sorted((v for v, c in counts.items() if c >= min_rows),
                  key=lambda v: (-counts[v], v))


def _split_levels(values: list[str],
                  min_rows: int = MIN_LEVEL_ROWS) -> tuple[Optional[str], list[str]]:
    """Reference and dummy levels of a categorical column.

    The most common level is the reference and every other level with enough
    rows gets a dummy. Levels under `min_rows` fold into the reference, and
    blank values carry no dummy, so they sit there too.
    """
    ranked = _ranked(_counts(values), min_rows)
    if not ranked:
        return None, []
    return ranked[0], ranked[1:]


def _levels(values: list[str]) -> list[str]:
    """Dummy levels of a categorical column (see `_split_levels`)."""
    return _split_levels(values)[1]


def _trim_split(values: list[str]) -> tuple[Optional[str], list[str]]:
    """Reference and dummy levels of the trim column.

    Unlike the other columns, the reference is the ad that names no trim, not
    the most common trim. Taking the common trim as reference would price every
    unnamed ad like it and measure every other trim against it, which hides that
    trim's own premium. The most common trim takes the role only when every ad
    names one: otherwise the dummies would add up to the intercept and the
    design would be singular.
    """
    counts = _counts(values)
    ranked = _ranked(counts, MIN_EFFECT_ROWS)
    unnamed = any(counts.get(v, 0) < MIN_EFFECT_ROWS for v in values)
    if unnamed or not ranked:
        return None, ranked
    return ranked[0], ranked[1:]


def fit_cohort(rows: list[dict]) -> Optional[Fit]:
    """Fit one (brand, model) cohort, or None when it cannot be fitted soundly.

    `rows` need `price`, `year`, `mileage_km`. `fuel` and `gearbox` are used when
    present, and so are `trim` (the caller reads it from the title, see
    `trims.extract_trim`) and `department` (the caller derives it from the
    zipcode when the stored column is empty). A key that is absent means
    "unknown", which is the reference level.
    """
    clean = [
        r for r in rows
        if r.get("year") and r.get("mileage_km") is not None
        and r.get("price") and PRICE_MIN <= float(r["price"]) <= PRICE_MAX
    ]
    if len(clean) < MIN_ROWS:
        return None

    years = [int(r["year"]) for r in clean]
    year0 = int(median(years))
    fuel_levels = _levels([fold(r.get("fuel")) for r in clean])
    gearbox_levels = _levels([fold(r.get("gearbox")) for r in clean])
    trim_reference, trim_levels = _trim_split([_key(r.get("trim")) for r in clean])
    dept_reference, dept_levels = _split_levels(
        [_key(r.get("department")) for r in clean], MIN_EFFECT_ROWS)

    def names_for(fuel: list[str], gearbox: list[str], trims: list[str],
                  depts: list[str]) -> list[str]:
        return (["intercept", "year", "km_100k"]
                + [f"fuel:{lvl}" for lvl in fuel]
                + [f"gearbox:{lvl}" for lvl in gearbox]
                + [f"trim:{lvl}" for lvl in trims]
                + [f"dept:{lvl}" for lvl in depts])

    # Too few rows for every dummy: drop the least reliable first, each step only
    # while the cohort is still short. Geography goes first (a department effect
    # rests on the fewest rows), then the trim, then fuel and gearbox together.
    # The bare three-parameter model is the last resort. Before, any shortfall
    # dropped every dummy at once.
    for step in ("all", "department", "trim", "fuel"):
        if step == "department":
            dept_reference, dept_levels = None, []
        elif step == "trim":
            trim_reference, trim_levels = None, []
        elif step == "fuel":
            fuel_levels, gearbox_levels = [], []
        names = names_for(fuel_levels, gearbox_levels, trim_levels, dept_levels)
        if len(clean) >= ROWS_PER_PARAM * len(names):
            break

    shape = Fit(names=names, beta=[], year0=year0, fuel_levels=fuel_levels,
                gearbox_levels=gearbox_levels, n=0, n_raw=len(clean),
                sigma=0.0, r2=0.0, trim_levels=trim_levels, dept_levels=dept_levels,
                trim_reference=trim_reference, dept_reference=dept_reference)

    def design(subset: list[dict]) -> tuple[list[list[float]], list[float]]:
        return (
            [shape.row(int(r["year"]), float(r["mileage_km"]),
                       r.get("fuel"), r.get("gearbox"),
                       trim=r.get("trim"), department=r.get("department"))
             for r in subset],
            [math.log(float(r["price"])) for r in subset],
        )

    x, y = design(clean)
    beta = _ols(x, y)
    if beta is None:
        return None

    # Second pass without the outliers the first pass exposed. A €300 "for
    # parts" ad in a 40-car cohort tilts the whole curve otherwise.
    resid, sigma = _residuals(x, y, beta)
    kept = clean
    if sigma > 0:
        trimmed = [r for r, e in zip(clean, resid, strict=True)
                   if abs(e) <= TRIM_SIGMA * sigma]
        if MIN_ROWS <= len(trimmed) < len(clean):
            kept = trimmed
            x, y = design(kept)
            beta = _ols(x, y) or beta
            resid, sigma = _residuals(x, y, beta)

    if not (SIGMA_MIN <= sigma <= SIGMA_MAX):
        log.info("hedonic fit refused: sigma %.3f outside [%.2f, %.2f]",
                 sigma, SIGMA_MIN, SIGMA_MAX)
        return None

    ybar = sum(y) / len(y)
    sse = sum(e * e for e in resid)
    sst = sum((yi - ybar) ** 2 for yi in y) or 1e-12
    by_name = dict(zip(names, beta, strict=True))
    # A cohort can fit a curve where a car gains value with mileage. That is
    # not a market, it is a coincidence of 30 rows, and scoring against it
    # would flag every high-mileage example as a bargain.
    if by_name["year"] < 0 or by_name["km_100k"] > 0:
        log.info("hedonic fit refused: implausible signs (year=%.3f km=%.3f)",
                 by_name["year"], by_name["km_100k"])
        return None

    shape.beta = beta
    shape.n = len(kept)
    shape.sigma = sigma
    shape.r2 = 1.0 - sse / sst
    shape.years = [int(r["year"]) for r in kept]
    shape.kms = [int(r["mileage_km"]) for r in kept]
    shape.prices = [float(r["price"]) for r in kept]
    return shape


# ------------------------------------------------------------------ anchor
#
# Everything above is fitted on *asking* prices from one marketplace. It
# measures how a car compares to its neighbours on leboncoin, and it cannot
# see the level: if every seller of that model in that region is 15 % over the
# going rate, the model learns the inflated level and calls the whole cohort
# fairly priced.
#
# An external quote (lacentrale / argus, see adapters/lacentrale.py) is the
# only thing here that can. It is one number, scraped, for a car whose options
# and condition we do not know — so it corrects *confidence*, never the
# expected price. A cohort 15 % above the quote does not make its members
# 15 % cheaper; it makes every discount measured against it less believable.
#
# The kind of quote decides the direction. A lacentrale figure is the median
# asking price of ads, mostly from professionals, which private sellers
# normally undercut: a cohort *below* it is the ordinary shape of a private
# market and is not penalised. An argus cote is a price guide, and a cohort
# sitting off it in either direction is penalised alike.

# Below this the gap is ordinary marketplace spread, not a bubble.
ANCHOR_TOLERANCE_PCT = 5.0
# Never let the anchor halve a score on its own: it is one scraped figure.
ANCHOR_FLOOR = 0.5

KIND_ASKING_PRICE = "asking_price"   # lacentrale: median of asking prices
KIND_COTE = "cote"                   # argus: price guide


def anchor_bias(cohort_reference: float, anchor_price: float,
                kind: Optional[str] = "cote") -> dict:
    """How far a cohort sits from an external quote, and what to do about it.

    Returns `bias_pct` (positive = the cohort asks more than the quote),
    `confidence_factor` to multiply into the ranking's confidence, and a
    sentence saying why — the factor must never be a silent hand on the scale.
    `kind` is `KIND_ASKING_PRICE` or `KIND_COTE`; anything else is treated as
    a cote, the symmetric case.
    """
    if not anchor_price or anchor_price <= 0 or not cohort_reference:
        return {"bias_pct": None, "confidence_factor": 1.0, "note": None}
    bias = (cohort_reference - anchor_price) / anchor_price * 100.0
    asking = kind == KIND_ASKING_PRICE
    if asking:
        article, noun = "du", "prix demandé lacentrale"
    elif kind == KIND_COTE:
        article, noun = "de la", "cote argus"
    else:
        article, noun = "de la", "cote externe"
    excess = max(0.0, abs(bias) - ANCHOR_TOLERANCE_PCT)
    if asking and bias < 0:
        # Private sellers asking less than a pro-heavy quote: no penalty in
        # that direction, but the note says why the confidence was left alone.
        note = None
        if excess > 0:
            note = (f"la cohorte est {abs(bias):.0f} % en-dessous {article} {noun} : "
                    f"normal sur un marché de particuliers, aucune pénalité de confiance")
        return {"bias_pct": round(bias, 1), "confidence_factor": 1.0, "note": note}
    factor = max(ANCHOR_FLOOR, 1.0 / (1.0 + excess / 100.0))
    note = None
    if excess > 0:
        direction = "au-dessus" if bias > 0 else "en-dessous"
        note = (f"la cohorte est {abs(bias):.0f} % {direction} {article} {noun} : "
                f"la décote mesurée contre elle est d'autant moins fiable "
                f"(confiance ×{factor:.2f})")
    return {"bias_pct": round(bias, 1), "confidence_factor": round(factor, 3),
            "note": note}


def anchor_decote(price: float, anchor_price: Optional[float]) -> Optional[float]:
    """Discount against the external quote itself, in %."""
    if not anchor_price or anchor_price <= 0:
        return None
    return round((anchor_price - price) / anchor_price * 100.0, 2)


# The dashes `fold` leaves apart from « - ». It has already turned the
# non-breaking hyphen into U+2010, the small and full-width ones into « - ».
_DASHES = str.maketrans(dict.fromkeys("\u2010\u2012\u2013\u2014\u2015\u2212", "-"))


# Kept: the ranking folds the brand and the model of every car of its pool, up to
# 20 000, and they are the same few thousand labels.
@lru_cache(maxsize=16_384)
def car_fold(label: Optional[str]) -> str:
    """A car's brand or model as it is compared: `fold`, one kind of dash
    (« Mercedes‑Benz » typed with a non-breaking hyphen is Mercedes-Benz) and
    none of the characters that show nothing."""
    text = label or ""
    # Format characters (soft hyphen, zero-width space and joiners, BOM): pasted
    # text carries them. Removed before `fold`, so the spaces around one close up.
    # equivalent mutant: an ASCII text holds none, this only spares the reading of it
    if not text.isascii():
        text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return fold(text).translate(_DASHES)


def model_key(row: dict) -> tuple[str, str]:
    """Use the same spelling for the fit and its fallback cohort."""
    return car_fold(row.get("brand")), car_fold(row.get("model"))


def fits_by_model(rows: list[dict]) -> dict[tuple[str, str], Fit]:
    """Fit every (brand, model) group a batch contains, in one pass.

    Groups too thin to fit are simply absent, which is the caller's signal to
    fall back to the k-nearest median for those cars.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault(model_key(r), []).append(r)
    return fit_groups(groups)


def fit_groups(groups: dict[tuple[str, str], list[dict]]) -> dict[tuple[str, str], Fit]:
    """Use groups already assembled for the nearest-neighbour comparisons."""
    out: dict[tuple[str, str], Fit] = {}
    for key, group in groups.items():
        if not key[0]:
            continue
        fit = fit_cohort(group)
        if fit:
            out[key] = fit
    return out
