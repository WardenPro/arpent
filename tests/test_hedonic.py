"""Offline tests for the car price model and the external anchor.

The fit is checked against data generated from known coefficients: if the
estimator cannot recover a depreciation it was handed, nothing downstream of it
means anything. Everything here is deterministic — a seeded generator, no
network, no database.
"""
from __future__ import annotations

import math
import random

from mcp_scraper import hedonic

# The market the fixtures are drawn from: a 2016 car at 100 000 km worth
# 9 000 €, losing 9 % a year and 22 % per 100 000 km, diesel worth 6 % more.
BASE_PRICE = 9_000.0
BASE_YEAR = 2016
PER_YEAR = 0.09
PER_100K = 0.22
DIESEL = 0.06


def _cohort(n: int = 120, noise: float = 0.07, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        year = 2012 + i % 10
        km = 30_000 + (i * 7919) % 220_000
        fuel = "Diesel" if i % 3 == 0 else "Essence"
        log_price = (
            math.log(BASE_PRICE)
            + PER_YEAR * (year - BASE_YEAR)
            - PER_100K * (km / 100_000)
            + (DIESEL if fuel == "Diesel" else 0.0)
            + 0.22                              # 100 000 km is the reference
        )
        rows.append({
            "id": f"c{i}",
            "price": round(math.exp(log_price + rng.gauss(0, noise))),
            "year": year,
            "mileage_km": km,
            "fuel": fuel,
            "gearbox": "Manuelle" if i % 2 else "Automatique",
            "brand": "Citroën",
            "model": "C3",
        })
    return rows


def test_the_fit_recovers_the_depreciation_it_was_given():
    fit = hedonic.fit_cohort(_cohort())
    d = fit.as_dict()
    # The fixtures are generated in log points (0.09 and 0.22); the report is
    # in the percentages a human argues about, so the truth converts:
    # a year older is worth exp(-0.09) of the newer car, i.e. 8.6 % less.
    truth_year = (1 - math.exp(-PER_YEAR)) * 100          # 8.6 %
    truth_km = (1 - math.exp(-PER_100K)) * 100            # 19.7 %
    assert abs(d["depreciation_per_year_pct"] - truth_year) < 2.0
    assert abs(d["depreciation_per_100k_km_pct"] - truth_km) < 3.0
    assert abs(d["sigma_pct"] - 7.0) < 2.5      # the noise that was injected
    assert d["r2"] > 0.85
    assert d["model"] == "hedonic" and d["n"] == 120


def test_the_expected_price_lands_on_the_truth():
    fit = hedonic.fit_cohort(_cohort())
    expected = fit.expected(BASE_YEAR, 100_000, "Diesel")
    truth = BASE_PRICE * math.exp(DIESEL)
    assert abs(expected - truth) / truth < 0.05


def test_a_car_under_expectation_gets_a_positive_z():
    """Sign convention: positive z means cheap, as in `scoring.robust_z`."""
    fit = hedonic.fit_cohort(_cohort())
    at_market = fit.expected(2018, 80_000, "Essence")
    assert abs(fit.z(at_market, 2018, 80_000, "Essence")) < 0.01
    assert fit.z(at_market * 0.7, 2018, 80_000, "Essence") > 3
    assert fit.z(at_market * 1.3, 2018, 80_000, "Essence") < -2


def test_the_interval_widens_with_the_residual_scale():
    tight = hedonic.fit_cohort(_cohort(noise=0.05))
    loose = hedonic.fit_cohort(_cohort(noise=0.25, seed=11))
    lo_t, hi_t = tight.interval(2016, 100_000)
    lo_l, hi_l = loose.interval(2016, 100_000)
    assert (hi_t - lo_t) < (hi_l - lo_l)
    assert lo_t < tight.expected(2016, 100_000) < hi_t


def test_a_wreck_does_not_bend_the_curve():
    """One 300 € "for parts" ad in a 120-car cohort used to drag the whole
    fit; the second pass drops it."""
    clean = hedonic.fit_cohort(_cohort())
    polluted = hedonic.fit_cohort(
        _cohort() + [{"price": 300, "year": 2018, "mileage_km": 90_000,
                      "fuel": "Essence", "gearbox": "Manuelle"}])
    assert polluted.n == polluted.n_raw - 1     # the wreck was trimmed
    assert abs(polluted.as_dict()["depreciation_per_100k_km_pct"]
               - clean.as_dict()["depreciation_per_100k_km_pct"]) < 1.0


def test_a_thin_cohort_is_refused_rather_than_fitted():
    assert hedonic.fit_cohort(_cohort(n=12)) is None
    assert hedonic.fit_cohort([]) is None


def test_a_fit_where_mileage_adds_value_is_refused():
    """30 rows can fit a curve where a car gains value with every kilometre.
    That is not a market, and scoring against it would flag every high-mileage
    example as a bargain."""
    rows = [
        {"price": 5_000 + km, "year": 2018, "mileage_km": km}
        for km in range(10_000, 210_000, 5_000)
    ] * 2
    assert hedonic.fit_cohort(rows) is None


def test_dummies_are_dropped_before_the_fit_is():
    """A cohort with enough rows for year and mileage but not for a dummy per
    fuel keeps the two coefficients that matter instead of losing everything.

    30 rows, four fuels and two gearboxes would be 7 parameters — 4 rows each.
    Year and mileage carry most of the signal and need far fewer.
    """
    rows = _cohort(n=30)
    for i, r in enumerate(rows):
        r["fuel"] = ["Essence", "Diesel", "Électrique", "Hybride"][i % 4]
    fit = hedonic.fit_cohort(rows)
    assert fit is not None
    assert fit.names == ["intercept", "year", "km_100k"]
    assert not fit.fuel_levels and not fit.gearbox_levels


def test_rare_levels_fold_into_the_reference():
    rows = _cohort()
    rows[0]["fuel"] = "GPL"                     # a single GPL car
    fit = hedonic.fit_cohort(rows)
    assert "gpl" not in fit.fuel_levels
    # And it is still priceable — it just gets the reference level's coefficient.
    assert fit.expected(2016, 100_000, "GPL") > 0


def test_fits_by_model_groups_and_skips_what_it_cannot_fit():
    rows = _cohort()
    thin = [{**r, "model": "C5 Aircross", "id": f"x{i}"}
            for i, r in enumerate(_cohort(n=8, seed=3))]
    fits = hedonic.fits_by_model(rows + thin)
    assert ("citroen", "c3") in fits
    assert ("citroen", "c5 aircross") not in fits


# ------------------------------------------------------------------ anchor


def test_an_inflated_cohort_lowers_confidence_without_moving_the_price():
    bias = hedonic.anchor_bias(cohort_reference=11_500, anchor_price=10_000)
    assert bias["bias_pct"] == 15.0
    assert 0.5 <= bias["confidence_factor"] < 1.0
    assert "au-dessus" in bias["note"]


def test_ordinary_spread_is_not_a_bubble():
    bias = hedonic.anchor_bias(cohort_reference=10_200, anchor_price=10_000)
    assert bias["bias_pct"] == 2.0
    assert bias["confidence_factor"] == 1.0     # inside the tolerance
    assert bias["note"] is None


def test_the_anchor_can_never_halve_a_score_on_its_own():
    """It is one scraped figure for a car whose options we do not know."""
    bias = hedonic.anchor_bias(cohort_reference=100_000, anchor_price=10_000)
    assert bias["confidence_factor"] == hedonic.ANCHOR_FLOOR


def test_a_missing_quote_changes_nothing():
    for quote in (None, 0, -1):
        bias = hedonic.anchor_bias(10_000, quote)
        assert bias["confidence_factor"] == 1.0 and bias["bias_pct"] is None
    assert hedonic.anchor_decote(9_000, None) is None
    assert hedonic.anchor_decote(9_000, 10_000) == 10.0
