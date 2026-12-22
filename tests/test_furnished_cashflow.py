"""The rent of a furnished home, and what the cash-flow does with it."""
from __future__ import annotations

import pytest

from arpent import rents
from arpent.assistant import ui_tools
from arpent.tools import borrowing, cashflow
from arpent.tools.cashflow import Lot, Rental, Tax

from .test_rents import reference  # noqa: F401 — pytest fixture

BARE = {"co_ownership_annual": 0, "property_tax_annual": 600, "insurance_annual": 0,
        "management_pct": 0, "maintenance_pct": 0, "vacancy_months": 0, "unpaid_pct": 0}


def run(regime=None, premium=None, **home):
    return cashflow.rental_cashflow(
        Rental(100_000, home.pop("rent", 600), **{**BARE, **home}), Tax(regime, 11),
        borrowing.LoanTerms(rate_pct=3.5), None, 400.0, furnished_premium=premium)


def rents_of(out):
    return {r["regime"]: (r["rent_monthly"], r["rent_adjusted"]) for r in out["regimes"]}


# -------------------------------------------------------------- rent_estimate


def test_a_furnished_rent_is_the_model_raised_by_the_premium(reference):  # noqa: F811
    empty = rents.estimate(insee="68224", property_type="apartment", surface=50, furnished=False)
    with_ = rents.estimate(insee="68224", property_type="apartment", surface=50, furnished=True)
    assert empty["rent_ppsqm"] == 11.4 and empty["interval_ppsqm"] == [8.7, 14.9]
    assert with_["rent_ppsqm"] == 12.54 and with_["unfurnished_rent_ppsqm"] == 11.4
    assert with_["premium"]["pct"] == 10.0 and with_["premium"]["origin"] == "national"
    assert with_["premium"]["source_url"].startswith("https://www.anil.org/")
    # The model's 95 % interval is about unfurnished lets: none is promised here.
    assert with_["interval_ppsqm"] is None
    assert with_["estimate"] == {"surface": 50.0, "rent_monthly": 627, "low": None, "high": None}
    assert any("prime de 10 % (moyenne nationale" in c for c in with_["caveats"])
    assert any(c.startswith("pas d'intervalle à 95 %") for c in with_["caveats"])


def test_each_item_has_its_own_state(reference):  # noqa: F811
    out = rents.estimate_many(
        [{"id": "a", "surface": 50}, {"id": "b", "surface": 50, "furnished": False},
         {"id": "c", "surface": 50, "furnished": "oui"}],
        insee="68224", property_type="apartment", furnished=True)
    a, b, c = out["estimates"]
    assert (a["furnished"], a["estimate"]["rent_monthly"]) == (True, 627)
    assert (b["furnished"], b["estimate"]["rent_monthly"]) == (False, 570)
    assert c == {"id": "c", "error": "furnished : true (meublé) ou false (non meublé)"}
    assert out["premium"]["pct"] == 10.0 and "premium" not in a  # said once


# ------------------------------------------------------------------ cash-flow


def test_the_state_unknown_changes_nothing_and_says_so():
    out = run("micro_foncier")
    assert set(rents_of(out).values()) == {(600, False)}
    assert out["furnished"] is None and out["furnished_premium"] is None
    assert run("lmnp_reel")["warnings"][-1].startswith("Meublé ou non, l'état du logement")


def test_an_unfurnished_rent_is_raised_for_the_furnished_regimes():
    out = run("micro_foncier", furnished=False)
    assert rents_of(out) == {"micro_foncier": (600, False), "reel": (600, False),
                             "lmnp_micro": (660, True), "lmnp_reel": (660, True)}
    # The rent given is the one the headline runs on.
    assert out["monthly"]["rent"] == 600
    assert out["monthly"] == run("micro_foncier")["monthly"]
    said = " ".join(out["warnings"])
    assert "loyer porté à 660" in said and "mobilier à acheter non compté" in said
    assert "gardé tel quel" in said and "prime du meublé 10 %, ANIL" in said


def test_a_furnished_rent_is_lowered_for_the_unfurnished_regimes():
    out = run(rent=660, furnished=True)
    assert out["tax_regime"] == "lmnp_micro"  # a furnished rent is not a location nue
    assert rents_of(out) == {"micro_foncier": (600, True), "reel": (600, True),
                             "lmnp_micro": (660, False), "lmnp_reel": (660, False)}
    assert out["monthly"]["rent"] == 660


def test_an_adjusted_regime_is_the_same_sum_as_its_own_run():
    """The comparison and a run at the adjusted rent cannot tell two stories."""
    compared = {r["regime"]: r["cashflow_after_tax"] for r in run(
        "micro_foncier", furnished=False)["regimes"]}
    for regime in ("lmnp_micro", "lmnp_reel"):
        own = run(regime, rent=660, furnished=True)
        assert compared[regime] == own["monthly"]["cashflow_after_tax"]


def test_a_regime_that_contradicts_the_state_moves_no_rent():
    out = run("micro_foncier", furnished=True)
    assert set(rents_of(out).values()) == {(600, False)} and out["tax_regime"] == "micro_foncier"
    assert any("celui d'un logement meublé, le régime choisi celui d'une location nue" in w
               for w in out["warnings"])


def test_the_premium_is_the_one_given_then_the_local_one():
    local = {**rents.national_premium(), "pct": 20.0, "origin": "local"}
    assert rents_of(run("reel", local, furnished=False))["lmnp_reel"] == (720, True)
    given = run("reel", local, furnished=False, furnished_premium_pct=5)
    assert rents_of(given)["lmnp_reel"] == (630, True)
    assert given["furnished_premium"]["origin"] == "given"
    with pytest.raises(ValueError, match="furnished_premium_pct"):
        run(furnished_premium_pct=101)


def test_only_the_homes_of_a_building_ask_more_furnished():
    home = Rental(100_000, 700, furnished=False, lots=(
        Lot("logement", 600, "annonce"), Lot("garage", 100, "annonce")))
    assert home.rent_as(True, 10) == pytest.approx(760)
    assert home.rent_as(False, 10) == 700


# ----------------------------------------------------------- the card, the tool


def test_the_card_carries_the_state(reference):  # noqa: F811
    item = {"label": "T2", "price": 100_000, "rent_monthly": 600, "insee": "68224",
            "property_tax_annual": 600, "furnished": False}
    _, block = ui_tools.handle("present_cashflow", {"title": "x", "rentals": [item]}, lambda i: set(i))
    shown = block["items"][0]
    assert shown["furnished"] is False and shown["furnished_premium"]["pct"] == 10.0
    assert rents_of(shown)["lmnp_reel"] == (660, True)


async def test_the_mcp_tools_take_the_state(reference):  # noqa: F811
    from arpent import server

    out = await server.rental_cashflow(price=100_000, rent_monthly=600, monthly_payment=400,
                                       insee="68224", property_tax_annual=600, furnished=False)
    assert out["furnished"] is False and out["furnished_premium"]["n_furnished"] == 0
    assert rents_of(out)["lmnp_reel"] == (660, True)
    rent = await server.rent_estimate(insee="68224", surface=50, furnished=True)
    assert rent["furnished"] is True and rent["estimate"]["rent_monthly"] == 627
