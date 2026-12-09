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

Fitted with plain OLS on the normal equations: p is at most 8 and n at most a
few thousand, so a 8×8 solve is instant and numpy stays out of the
dependencies. Two passes, the second on rows within 3 robust σ of the first —
a single €300 wreck in a 40-car cohort otherwise drags the whole curve.

The fit is **refused** rather than trusted when it cannot be sound: too few
rows for the number of parameters, a mileage coefficient that comes out
positive (more km, more money), or a σ so wide the model says nothing. The
caller then falls back to the k-nearest median, and says which one it used.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Optional

from .text import fold

log = logging.getLogger(__name__)

# A fit needs rows to spare over its parameters, or it interpolates noise:
# 25 rows minimum, and at least 5 per parameter beyond that.
MIN_ROWS = 25
ROWS_PER_PARAM = 5

# A categorical level under this many rows is folded into the reference level
# instead of getting its own coefficient nobody can defend.
MIN_LEVEL_ROWS = 3

# Residual scale bounds, in log points. Under 2 % the cohort is a handful of
# identical ads (often the same car posted twice) and every z blows up; over
# 60 % (±80 % in price) the model explains nothing worth scoring against.
SIGMA_MIN, SIGMA_MAX = 0.02, 0.60

# Trim threshold for the second pass, in robust σ.
TRIM_SIGMA = 3.0

MAD_SCALE = 1.4826

# Sanity band on prices entering a fit: below this it is a deposit or a scam,
# above it a truck or a typo.
PRICE_MIN, PRICE_MAX = 300.0, 500_000.0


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

    def row(self, year: int, km: float, fuel: Optional[str],
            gearbox: Optional[str]) -> list[float]:
        """One design-matrix row, in the same order as `beta`."""
        x = [1.0, float(year - self.year0), float(km) / 100_000.0]
        f, g = fold(fuel), fold(gearbox)
        x += [1.0 if f == lvl else 0.0 for lvl in self.fuel_levels]
        x += [1.0 if g == lvl else 0.0 for lvl in self.gearbox_levels]
        return x

    def expected(self, year: int, km: float, fuel: Optional[str] = None,
                 gearbox: Optional[str] = None) -> float:
        """The price this model predicts, in €."""
        x = self.row(year, km, fuel, gearbox)
        return math.exp(sum(b * xi for b, xi in zip(self.beta, x, strict=True)))

    def z(self, price: float, year: int, km: float, fuel: Optional[str] = None,
          gearbox: Optional[str] = None) -> float:
        """Residual in σ units, positive when the ad is *under* expectation.

        Same orientation as `scoring.robust_z`, so the two references feed the
        same ranking formula without a sign flip hiding somewhere.
        """
        exp_price = self.expected(year, km, fuel, gearbox)
        return (math.log(exp_price) - math.log(price)) / self.sigma

    def interval(self, year: int, km: float, fuel: Optional[str] = None,
                 gearbox: Optional[str] = None,
                 sigmas: float = 1.96) -> tuple[float, float]:
        """Prediction interval in €, from the residual scale."""
        exp_price = self.expected(year, km, fuel, gearbox)
        return (exp_price * math.exp(-sigmas * self.sigma),
                exp_price * math.exp(sigmas * self.sigma))

    def as_dict(self) -> dict:
        """The audit trail: nobody should act on a coefficient they cannot see.

        `depreciation_*` restate the two coefficients that matter as the
        percentages a human argues about, rather than as log points.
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
            "terms": {k: round(v, 4) for k, v in by_name.items()},
            "year_range": [min(self.years), max(self.years)] if self.years else None,
            "km_range": [min(self.kms), max(self.kms)] if self.kms else None,
        }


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


def _median(xs: list[float]) -> float:
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _robust_sigma(residuals: list[float]) -> float:
    med = _median(residuals)
    mad = _median([abs(r - med) for r in residuals])
    return MAD_SCALE * mad


def _levels(values: list[str]) -> list[str]:
    """Dummy levels for a categorical column: everything with enough rows
    except the most frequent one, which becomes the reference."""
    counts: dict[str, int] = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    keep = sorted((v for v, c in counts.items() if c >= MIN_LEVEL_ROWS),
                  key=lambda v: (-counts[v], v))
    return keep[1:]                          # drop the reference level


def fit_cohort(rows: list[dict]) -> Optional[Fit]:
    """Fit one (brand, model) cohort, or None when it cannot be fitted soundly.

    `rows` need `price`, `year`, `mileage_km`; `fuel` and `gearbox` are used
    when present and ignored when not.
    """
    clean = [
        r for r in rows
        if r.get("year") and r.get("mileage_km") is not None
        and r.get("price") and PRICE_MIN <= float(r["price"]) <= PRICE_MAX
    ]
    if len(clean) < MIN_ROWS:
        return None

    years = [int(r["year"]) for r in clean]
    year0 = int(_median([float(y) for y in years]))
    fuel_levels = _levels([fold(r.get("fuel")) for r in clean])
    gearbox_levels = _levels([fold(r.get("gearbox")) for r in clean])
    names = (["intercept", "year", "km_100k"]
             + [f"fuel:{lvl}" for lvl in fuel_levels]
             + [f"gearbox:{lvl}" for lvl in gearbox_levels])
    if len(clean) < ROWS_PER_PARAM * len(names):
        # Drop the dummies before dropping the fit: year and mileage carry most
        # of the signal, and three parameters need far fewer rows.
        fuel_levels, gearbox_levels = [], []
        names = ["intercept", "year", "km_100k"]

    shape = Fit(names=names, beta=[], year0=year0, fuel_levels=fuel_levels,
                gearbox_levels=gearbox_levels, n=0, n_raw=len(clean),
                sigma=0.0, r2=0.0)

    def design(subset: list[dict]) -> tuple[list[list[float]], list[float]]:
        return (
            [shape.row(int(r["year"]), float(r["mileage_km"]),
                       r.get("fuel"), r.get("gearbox")) for r in subset],
            [math.log(float(r["price"])) for r in subset],
        )

    x, y = design(clean)
    beta = _ols(x, y)
    if beta is None:
        return None

    # Second pass without the outliers the first pass exposed. A €300 "for
    # parts" ad in a 40-car cohort tilts the whole curve otherwise.
    resid = [yi - sum(b * xi for b, xi in zip(beta, xr, strict=True))
             for xr, yi in zip(x, y, strict=True)]
    sigma0 = _robust_sigma(resid)
    kept = clean
    if sigma0 > 0:
        kept = [r for r, e in zip(clean, resid, strict=True)
                if abs(e) <= TRIM_SIGMA * sigma0]
        if len(kept) >= MIN_ROWS and len(kept) < len(clean):
            x, y = design(kept)
            beta = _ols(x, y) or beta
        else:
            kept = clean

    resid = [yi - sum(b * xi for b, xi in zip(beta, xr, strict=True))
             for xr, yi in zip(x, y, strict=True)]
    sigma = _robust_sigma(resid)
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

# Below this the gap is ordinary marketplace spread, not a bubble.
ANCHOR_TOLERANCE_PCT = 5.0
# Never let the anchor halve a score on its own: it is one scraped figure.
ANCHOR_FLOOR = 0.5


def anchor_bias(cohort_reference: float, anchor_price: float) -> dict:
    """How far a cohort sits from an external quote, and what to do about it.

    Returns `bias_pct` (positive = the cohort asks more than the quote),
    `confidence_factor` to multiply into the ranking's confidence, and a
    sentence saying why — the factor must never be a silent hand on the scale.
    """
    if not anchor_price or anchor_price <= 0 or not cohort_reference:
        return {"bias_pct": None, "confidence_factor": 1.0, "note": None}
    bias = (cohort_reference - anchor_price) / anchor_price * 100.0
    excess = max(0.0, abs(bias) - ANCHOR_TOLERANCE_PCT)
    factor = max(ANCHOR_FLOOR, 1.0 / (1.0 + excess / 100.0))
    note = None
    if excess > 0:
        direction = "au-dessus" if bias > 0 else "en-dessous"
        note = (f"la cohorte est {abs(bias):.0f} % {direction} de la cote "
                f"externe : la décote mesurée contre elle est d'autant moins "
                f"fiable (confiance ×{factor:.2f})")
    return {"bias_pct": round(bias, 1), "confidence_factor": round(factor, 3),
            "note": note}


def anchor_decote(price: float, anchor_price: Optional[float]) -> Optional[float]:
    """Discount against the external quote itself, in %."""
    if not anchor_price or anchor_price <= 0:
        return None
    return round((anchor_price - price) / anchor_price * 100.0, 2)


def fits_by_model(rows: list[dict]) -> dict[tuple[str, str], Any]:
    """Fit every (brand, model) group a batch contains, in one pass.

    Groups too thin to fit are simply absent, which is the caller's signal to
    fall back to the k-nearest median for those cars.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        key = (fold(r.get("brand")), fold(r.get("model")))
        if not key[0]:
            continue
        groups.setdefault(key, []).append(r)
    out: dict[tuple[str, str], Any] = {}
    for key, group in groups.items():
        fit = fit_cohort(group)
        if fit:
            out[key] = fit
    return out
