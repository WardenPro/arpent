"""The rent of a furnished home, and what the cash-flow does with it."""
from __future__ import annotations

from types import SimpleNamespace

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


def test_the_caveats_say_what_the_rent_stands_for(reference, monkeypatch):  # noqa: F811
    def said(furnished, gap=None):
        monkeypatch.setattr(rents, "premium", lambda *_a: gap or rents.national_premium())
        return rents.estimate(insee="68224", surface=50, furnished=furnished)["caveats"][1:-1]

    assert said(None) == ["location VIDE (non meublée) : un meublé se loue plus cher, ce chiffre ne le dit pas"]
    assert said(False) == ["loyer d'une location VIDE (non meublée)"]
    no_interval = "pas d'intervalle à 95 % : celui du modèle ne vaut que pour une location vide"
    assert said(True, {"pct": 12.5, "origin": "local", "note": None}) == [
        "loyer MEUBLÉ estimé : le loyer vide du modèle augmenté d'une prime de 12.5 % "
        "(mesurée sur les annonces de la commune)", no_interval]
    assert said(True, {"pct": 10.0, "origin": "national", "note": "trop peu"}) == [
        "loyer MEUBLÉ estimé : le loyer vide du modèle augmenté d'une prime de 10 % "
        "(moyenne nationale, pas une mesure de la commune)", no_interval, "prime du meublé : trop peu"]


def test_the_source_shown_keeps_its_reserve_and_no_note_to_ourselves():
    source = rents.national_premium()["source"]
    assert source.startswith("ANIL, étude 2026")
    assert source.endswith("ordre de grandeur national, à vérifier localement")
    assert "relire" not in source and "extraits" not in source


def test_the_estimate_asks_the_premium_of_its_commune_and_type(reference, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(rents, "premium", lambda *a: asked.append(a) or rents.national_premium())
    rents.estimate(insee="68224", property_type="house", furnished=True)
    assert asked == [("68224", "house")]


def test_a_furnished_rent_per_m2_is_given_to_the_cent(reference, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rents, "premium", lambda *_a: {**rents.national_premium(), "pct": 12.3})
    assert rents.estimate(insee="68224", furnished=True)["rent_ppsqm"] == 12.8  # 11.4 × 1.123 = 12.8022


def test_a_state_that_cannot_be_read_does_not_stop_the_batch(reference, monkeypatch):  # noqa: F811
    asked = []

    def premium(insee, ptype):
        asked.append((insee, ptype))
        return rents.national_premium(ptype)

    monkeypatch.setattr(rents, "premium", premium)
    out = rents.estimate_many(
        [{"id": "bad", "surface": 50, "furnished": "oui"}, {"id": "flat", "surface": 50},
         {"id": "house", "surface": 90, "property_type": "house"},
         {"id": "again", "surface": 60, "property_type": "house"}],
        insee="68224", property_type="apartment", furnished=True)
    bad, flat, house, again = out["estimates"]
    assert "error" in bad and flat["estimate"]["rent_monthly"] == 627
    # One premium for the flats, one for the houses, each asked once.
    assert asked == [("68224", "apartment"), ("68224", "house")]
    assert flat["premium"]["note"] is None and "maison" in house["premium"]["note"]
    assert again["premium"] == house["premium"]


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


def _last(out):
    return out["warnings"][-1]


def test_the_warnings_say_which_rent_each_regime_ran_on():
    source = f"(prime du meublé 10 %, {rents.PREMIUM_SOURCE})."
    assert _last(run("micro_foncier", furnished=False)) == (
        "Loyer saisi pour un logement non meublé, gardé tel quel ; les régimes LMNP sont "
        f"comparés avec 660 € par mois {source}")
    assert _last(run("lmnp_micro", rent=660, furnished=True)) == (
        "Loyer saisi pour un logement meublé, gardé tel quel ; les régimes de location nue sont "
        f"comparés avec 600 € par mois {source}")
    assert _last(run("lmnp_micro", furnished=False)) == (
        "Le loyer saisi est celui d'un logement non meublé, le régime choisi celui d'une "
        "location meublée : le calcul garde le loyer saisi pour tous les régimes, à revoir.")
    assert _last(run("reel", furnished=True)) == (
        "Le loyer saisi est celui d'un logement meublé, le régime choisi celui d'une "
        "location nue : le calcul garde le loyer saisi pour tous les régimes, à revoir.")
    # No premium, no rent moved: nothing to say.
    assert not any("gardé tel quel" in w for w in run(
        "micro_foncier", furnished=False, furnished_premium_pct=0)["warnings"])


def test_the_premium_is_the_one_given_then_the_local_one():
    local = {**rents.national_premium(), "pct": 20.0, "origin": "local"}
    assert rents_of(run("reel", local, furnished=False))["lmnp_reel"] == (720, True)
    given = run("reel", local, furnished=False, furnished_premium_pct=5)
    assert rents_of(given)["lmnp_reel"] == (630, True)
    assert given["furnished_premium"] == {
        "pct": 5, "origin": "given", "source": "prime donnée avec le calcul", "source_url": None,
        "n_furnished": None, "n_unfurnished": None, "note": None}
    assert rents_of(run("reel", furnished=False, furnished_premium_pct=100))["lmnp_reel"] == (1200, True)
    for wrong in (101, -1):
        with pytest.raises(ValueError, match="^furnished_premium_pct entre 0 et 100 %$"):
            run(furnished_premium_pct=wrong)
    house = run("reel", furnished=False, property_type="house")["furnished_premium"]
    assert house == rents.national_premium("house") != rents.national_premium()


def test_the_better_regime_says_how_its_rent_was_moved():
    def note(regime, adjusted, **home):
        return cashflow._best_note(Rental(100_000, 600, **home), {
            "regime": regime, "rent_adjusted": adjusted, "rent_monthly": 660})

    eur = cashflow._eur(660)
    assert note("reel", True, furnished=True) == f" ; loyer ramené à {eur} en non meublé"
    assert note("reel", False, furnished=False) == ""
    assert note("lmnp_reel", False) == " ; en meublé, le loyer et le mobilier ne sont pas ajustés"
    assert note("lmnp_reel", False, furnished=True) == ""
    assert note("lmnp_reel", True, furnished=False) == (
        f" ; loyer porté à {eur} en meublé, mobilier à acheter non compté")
    assert note("lmnp_reel", True, furnished=False, furniture_cost=5000) == (
        f" ; loyer porté à {eur} en meublé")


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


def test_the_card_asks_the_premium_of_the_commune_and_the_type(monkeypatch):
    asked = []
    local = {**rents.national_premium(), "pct": 20.0, "origin": "local"}
    monkeypatch.setattr(rents, "premium", lambda *a: asked.append(a) or local)
    given = {"price": 100_000, "rent_monthly": 600, "insee": " 68224 ", "property_tax_annual": 600,
             "property_type": "house", "furnished": False}
    out = ui_tools.calculate(given)
    assert asked == [("68224", "house")] and out["furnished_premium"] == local
    assert rents_of(out)["lmnp_reel"] == (720, True)


@pytest.mark.parametrize("insee,furnished,pct", [
    ("68224", None, None), ("68224", True, 5.0), (None, True, None), (68224, True, None), ("  ", True, None)])
def test_no_premium_is_asked_without_a_use_for_it(monkeypatch, insee, furnished, pct):
    monkeypatch.setattr(rents, "premium", lambda *_a: pytest.fail("asked"))
    home = SimpleNamespace(furnished=furnished, furnished_premium_pct=pct, property_type="apartment")
    assert ui_tools._local_premium({"insee": insee}, home) is None


def test_a_state_that_is_no_yes_or_no_is_refused():
    with pytest.raises(ValueError, match=r"^furnished : true \(meublé\), false \(non meublé\) ou absent$"):
        ui_tools.calculate({"price": 100_000, "rent_monthly": 600, "furnished": "oui"})


def test_the_recap_says_the_state_and_the_rent_of_each_regime():
    assert (ui_tools._figure("furnished", True), ui_tools._figure("furnished", False)) == (
        "meublé", "non meublé")
    line = ui_tools._regimes_line([
        {"short": "nu micro", "cashflow_after_tax": -87, "rent_monthly": 600, "rent_adjusted": False},
        {"short": "LMNP réel", "cashflow_after_tax": 12, "rent_monthly": 660, "rent_adjusted": True}])
    assert line == (" ; après impôt selon le régime : nu micro -87 €, "
                    "LMNP réel 12 € (loyer ajusté à 660 €)")


async def test_the_mcp_tools_take_the_state(reference):  # noqa: F811
    from arpent import server

    out = await server.rental_cashflow(price=100_000, rent_monthly=600, monthly_payment=400,
                                       insee="68224", property_tax_annual=600, furnished=False)
    assert out["furnished"] is False and out["furnished_premium"]["n_furnished"] == 0
    assert rents_of(out)["lmnp_reel"] == (660, True)
    rent = await server.rent_estimate(insee="68224", surface=50, furnished=True)
    assert rent["furnished"] is True and rent["estimate"]["rent_monthly"] == 627
