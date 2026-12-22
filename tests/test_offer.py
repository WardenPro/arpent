"""`arpent.offer`: how much to offer, by hand-checked cases. No file, no network."""
from __future__ import annotations

import statistics

import pytest
from hypothesis import given, strategies as st

from arpent import market, offer

NOW = 1_800_000_000
DAY = 86_400


def cohort(centre: float = 4_000.0, n: int = 40, spread: float = 0.10, *, radius_m: float = 300.0,
           surfaces: float = 50.0, basis: str = market.BUILT, scope=None) -> market.LocalMarket:
    """`n` sales evenly spread over centre ± spread: the median is the centre."""
    values = [centre * (1 + spread * (2 * i / (n - 1) - 1)) for i in range(n)]
    quart = statistics.quantiles(values, n=4, method="inclusive")
    return market.LocalMarket(
        n=n, median_ppsqm=statistics.median(values), p25_ppsqm=quart[0], p75_ppsqm=quart[2],
        radius_m=radius_m, sample=values, surfaces=[surfaces] * n, basis=basis, scope=scope)


def ad(price=200_000, **extra) -> dict:
    return {"id": "a", "kind": "for_sale", "property_type": "apartment", "surface": 50.0,
            "price": price, "dpe": "C", "seller_kind": "private", "title": "Appartement T2",
            "description": "Lumineux.", "lat": 48.69, "lng": 6.18, "removed_at": None,
            "posted_at": NOW - 10 * DAY, **extra}


def advise(row=None, local=None, **kwargs) -> dict:
    kwargs.setdefault("days_online", 10)
    return offer.advise(row or ad(), local or cohort(), now=NOW, **kwargs)


def advice(row=None, local=None, **kwargs) -> dict:
    out = advise(row, local, **kwargs)
    assert out["status"] == "advice", out["reason"]
    assert out["reason"] is None
    return out["advice"]


def figures(a: dict) -> tuple[int, int, int]:
    return a["opening"], a["target"], a["ceiling"]


def line(a: dict, key: str) -> dict:
    return next(x for x in a["lines"] if x["key"] == key)


# ------------------------------------------------------------------ the cases
#
# 40 sales from 3 600 to 4 400 €/m², median 4 000: 200 000 € for 50 m².
# The sales sit at ±1/39, ±3/39… of the 400 € spread, so their median absolute
# deviation is 400 · 20/39 = 205 and the margin is
# 1.96 · 1.2533 · 1.4826 · 205/4000 / √40 = 2.95 %, or 5 906 €.

def test_the_margin_is_the_precision_of_the_median():
    local = cohort()
    assert offer.sale_margin(local.sample, local.median_ppsqm) == pytest.approx(0.0295, abs=1e-4)
    # The same spread on four times the sales: about twice as precise.
    many = cohort(n=160)
    assert offer.sale_margin(many.sample, 4_000) == pytest.approx(0.0145, abs=1e-4)
    assert offer.sale_margin([4_000, 4_100], 4_000) == 0
    assert offer.sale_margin([1, 2, 3], 0) == 0


def test_an_overpriced_ad_is_brought_back_to_the_sales():
    a = advice(ad(230_000))
    # 200 000 − 5 906, 200 000, 200 000 + 5 906, down to the thousand.
    assert figures(a) == (194_000, 200_000, 205_000)
    assert a["position"] == "above" and a["gap_pct"] == 15.0
    assert a["verdict"] == "Prix affiché 15\u00a0% au-dessus des ventes proches."
    assert a["confidence"] in ("medium", "high")
    assert (a["n_sales"], a["radius_m"], a["margin_pct"]) == (40, 300, 3.0)
    assert a["checks"][0].startswith("Aucune des 40 ventes proches n’a atteint ce prix au m².")
    assert line(a, "sales")["amount"] == 200_000
    assert line(a, "sales")["source"] == "Ventes DVF"
    assert "4\u202f000\u00a0€/m² × 50\u00a0m²" in line(a, "sales")["detail"]


def test_a_price_some_sales_reached_is_not_said_unheard_of():
    a = advice(ad(215_000))
    assert a["position"] == "above"
    assert a["checks"][0].startswith("Demandez ce qui justifie ce prix")


def test_a_cheap_ad_gets_its_own_price_not_a_lowball():
    a = advice(ad(170_000))
    assert figures(a) == (170_000, 170_000, 170_000)
    assert a["position"] == "below" and a["gap_pct"] == -15.0
    assert "déjà bas" in a["verdict"] and "Vérifiez pourquoi" in a["verdict"]
    assert line(a, "asking")["amount"] == -30_000
    assert a["checks"][0].startswith("Un prix si bas a d’ordinaire une raison")


def test_a_price_far_under_every_sale_is_a_reason_to_doubt_it():
    a = advice(ad(130_000), cohort(spread=0.12))
    assert a["position"] == "below"
    assert a["checks"][0].startswith("Écart inhabituel")


def test_an_ordinary_price_leaves_little_to_argue():
    a = advice(ad(200_000))
    assert figures(a) == (194_000, 200_000, 200_000)
    assert a["position"] == "at"
    assert a["verdict"] == ("Prix affiché courant : au niveau de la médiane des ventes proches.")
    under = advice(ad(192_500))
    assert figures(under) == (192_500, 192_500, 192_500)
    assert under["position"] == "at"
    assert under["verdict"].endswith("Elles ne donnent pas d’argument pour proposer moins.")


# --------------------------------------------------------------- time online

@pytest.mark.parametrize("days, pct", [
    (None, 0), (0, 0), (59.9, 0), (60, 1), (119, 1), (120, 2), (180, 3), (2_000, 3)])
def test_the_time_allowance_is_small_and_bounded(days, pct):
    assert offer.time_allowance_pct(days) == pct


def test_a_long_wait_opens_under_a_fair_price():
    a = advice(ad(200_000), days_online=200)
    # 3 % off the asking price: 194 000. The margin alone gave 194 094.
    assert figures(a) == (194_000, 194_000, 200_000)
    waited = line(a, "time")
    assert waited["amount"] == -6_000 and waited["assumed"] is True
    assert waited["detail"] == "200 jours au prix actuel : jusqu’à 3\u00a0% sous le prix affiché."


def test_the_wait_is_not_added_to_the_gap_with_the_sales():
    a = advice(ad(230_000), days_online=200)
    assert figures(a) == figures(advice(ad(230_000), days_online=10))
    waited = line(a, "time")
    assert waited["amount"] is None and "rien de plus à déduire" in waited["detail"]


def test_the_wait_is_said_as_a_floor_when_only_our_first_sighting_is_known():
    a = advice(ad(posted_at=None), days_online=10)
    assert line(a, "time")["detail"].startswith("Au moins 10 jours au prix actuel")
    unknown = advice(days_online=None)
    assert "inconnue" in line(unknown, "time")["detail"]
    assert line(unknown, "time")["amount"] is None


# ---------------------------------------------------------------- price cuts

def levels(*prices: float, every: int = 100, last: int = 20) -> list[dict]:
    """Prices seen `every` days apart, the latest `last` days ago."""
    n = len(prices)
    return [{"price": p, "observed_at": NOW - (last + every * (n - 1 - i)) * DAY}
            for i, p in enumerate(prices)]


def test_a_cut_is_told_not_deducted_and_restarts_the_wait():
    a = advice(ad(200_000), days_online=220, levels=levels(220_000, 210_000, 200_000))
    assert figures(a) == figures(advice(ad(200_000), days_online=20))
    cut = line(a, "cuts")
    assert cut["label"] == "2 baisses déjà faites" and cut["amount"] is None
    assert "9,1\u00a0% de moins" in cut["detail"]
    assert line(a, "time")["detail"].startswith("20 jours au prix actuel")


def test_price_moves():
    assert offer.price_moves([]) == {"cuts": 0, "changed_at": None, "drop_pct": 0.0}
    same = offer.price_moves(levels(100, 100))
    assert same["cuts"] == 0 and same["changed_at"] is None
    up = offer.price_moves(levels(100, 90, 120))
    assert up["cuts"] == 1 and up["drop_pct"] == -20 and up["changed_at"] == NOW - 20 * DAY


def test_a_cut_undone_by_a_raise_claims_no_drop():
    a = advice(ad(210_000), levels=levels(200_000, 190_000, 210_000))
    assert line(a, "cuts")["detail"] == "Déjà dans le prix affiché : rien de plus à déduire."


def test_an_implausible_drop_is_something_to_check():
    a = advice(ad(200_000), levels=levels(400_000, 200_000))
    assert any(c.startswith("Prix baissé de 50\u00a0%") for c in a["checks"])


# --------------------------------------------------------------------- works

def test_works_come_off_the_sales_not_off_a_price_that_already_counts_them():
    # 30 000 € under its neighbours, 30 000 € of works: the price is fair.
    a = advice(ad(170_000), works=30_000)
    assert a["gap_pct"] == 0 and a["position"] == "at"
    assert (a["target"], a["ceiling"]) == (170_000, 170_000)
    assert line(a, "works")["amount"] == -30_000 and line(a, "works")["assumed"] is True
    assert line(a, "works")["source"] == "Votre montant"
    # The same works on a home asked at the price of its neighbours do count.
    b = advice(ad(200_000), works=30_000)
    assert figures(b) == (164_000, 170_000, 175_000)
    assert b["verdict"].endswith("au-dessus des ventes proches, travaux compris.")
    assert any("état courant" in x for x in b["assumptions"])


def test_works_without_an_amount_are_only_said_to_be_missing():
    quiet = line(advice(), "works")
    assert quiet["amount"] is None and quiet["source"] is None
    said = advice(ad(description="Travaux à prévoir."))
    assert "L’annonce en parle" in line(said, "works")["detail"]
    assert figures(said) == figures(advice())


def test_works_worth_half_the_home_are_refused():
    assert advise(works=99_999)["status"] == "advice"
    out = advise(works=100_000)
    assert out["status"] == "refused" and out["advice"] is None
    assert "Travaux de 100\u202f000\u00a0€" in out["reason"]


# --------------------------------------------------------- the other markets

def test_a_plot_is_priced_on_building_plots_only():
    row = ad(90_000, property_type="land", surface=600.0, title="Terrain", dpe=None)
    plots = cohort(120.0, 12, surfaces=600.0, basis=market.LAND, scope=market.BUILDING_PLOTS)
    a = advice(row, plots)
    assert a["target"] == 72_000 and a["position"] == "above"
    bare = cohort(120.0, 12, surfaces=600.0, basis=market.LAND, scope="terrain nu")
    assert "terrains à bâtir" in advise(row, bare)["reason"]


def test_a_garage_is_priced_whole_without_a_surface():
    row = ad(18_000, property_type="parking", surface=None, title="Garage", dpe=None)
    a = advice(row, cohort(15_000.0, 30, basis=market.UNIT))
    assert a["target"] == 15_000 and "prix entier" in line(a, "sales")["detail"]
    assert a["checks"][0].startswith("Aucune des 30 ventes proches n’a atteint ce prix.")


# ------------------------------------------------------------------ refusals

@pytest.mark.parametrize("extra, said", [
    ({"kind": "for_rent"}, "Location"),
    ({"kind": "car"}, "bien immobilier à vendre"),
    ({"description": "Vente en viager occupé"}, "vente classique"),
    ({"title": "Recherche appartement T2"}, "Demande d’achat"),
    ({"price": 1}, "Prix symbolique"),
    ({"price": None}, "Annonce sans prix"),
    ({"price": float("nan")}, "Annonce sans prix"),
    ({"removed_at": NOW}, "Annonce retirée"),
    ({"property_type": "immeuble"}, "Immeuble entier"),
    ({"property_type": "other"}, "non reconnu"),
    ({"property_type": None}, "non reconnu"),
    ({"surface": None}, "Surface absente"),
    ({"surface": 0}, "Surface absente"),
    ({"lat": None}, "sans position"),
    ({"lng": None}, "sans position"),
])
def test_what_has_no_offer_says_why(extra, said):
    out = advise(ad(**extra))
    assert out["status"] == "refused" and out["advice"] is None
    assert said in out["reason"]


def test_too_few_sales_is_a_refusal():
    for local in (None, cohort(n=7)):
        out = offer.advise(ad(), local, now=NOW)
        assert out["status"] == "refused"
        assert out["reason"].startswith("Moins de 8 ventes comparables")


@pytest.mark.parametrize("local, why", [
    (cohort(n=8, radius_m=900), "trop peu de ventes"),
    (cohort(radius_m=2_900), "des ventes trop éloignées"),
    (cohort(surfaces=250.0), "une surface trop différente"),
    (cohort(spread=0.95), "des prix trop dispersés"),
])
def test_a_low_confidence_names_its_cause(local, why):
    out = advise(local=local)
    assert out["status"] == "refused"
    assert why in out["reason"] and "confiance faible" in out["reason"]


def test_a_price_out_of_all_proportion_is_not_compared():
    out = advise(ad(900_000))
    assert out["status"] == "refused" and "trop loin d’elles" in out["reason"]


# -------------------------------------------------------------------- checks

def test_what_is_known_but_not_priced_is_listed():
    a = advice(ad(dpe="G", seller_kind="pro", property_type="house",
                  description="Vendu loué, gros travaux à prévoir, toiture à refaire."))
    checks = " ".join(a["checks"])
    for said in ("DPE G", "professionnel", "Le terrain n’entre pas"):
        assert said in checks
    assert figures(a) == figures(advice())
    assert "DPE F" in " ".join(advice(ad(dpe="f"))["checks"])
    assert advice()["checks"] == []


def test_it_always_says_it_is_an_estimate_and_names_its_assumption():
    said = advice()["assumptions"]
    assert said[0].startswith("Estimation, pas une expertise")
    assert any("Hypothèse, non mesurée" in x and "60 jours" in x and "3\u00a0% au plus" in x
               for x in said)


# ---------------------------------------------------------------- invariants

@pytest.mark.parametrize("price, step", [
    (19_999, 100), (20_000, 500), (99_999, 500), (100_000, 1_000), (499_999, 1_000),
    (500_000, 5_000)])
def test_rounding_step(price, step):
    assert offer.rounding_step(price) == step


@given(price=st.integers(2, 3_000_000), surface=st.floats(1, 5_000), works=st.floats(0, 200_000),
       days=st.one_of(st.none(), st.floats(0, 3_000)), centre=st.floats(200, 15_000),
       n=st.integers(8, 60), spread=st.floats(0, 0.6), radius=st.floats(0, 3_000))
def test_whatever_the_ad_the_figures_hold_together(
        price, surface, works, days, centre, n, spread, radius):
    out = advise(ad(price, surface=surface), cohort(centre, n, spread, radius_m=radius),
                 works=works, days_online=days)
    if out["status"] == "refused":
        assert out["reason"] and out["advice"] is None
        return
    a = out["advice"]
    assert 0 <= a["opening"] <= a["target"] <= a["ceiling"] <= price
    assert sum(x["amount"] or 0 for x in a["lines"]) == a["target"]


@given(price=st.integers(100_000, 300_000), works=st.integers(0, 80_000))
def test_more_works_never_raise_the_offer(price, works):
    a, b = advise(ad(price), works=works), advise(ad(price), works=works + 5_000)
    if "refused" not in (a["status"], b["status"]):
        assert all(y <= x for x, y in zip(figures(a["advice"]), figures(b["advice"]), strict=True))
