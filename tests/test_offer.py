"""`arpent.offer`: how much to offer, by hand-checked cases. No file, no network."""
from __future__ import annotations

import dataclasses
import math
import statistics

import pytest
from hypothesis import given, strategies as st

from arpent import market, offer, scoring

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


# ------------------------------------------------- the words, whole and exact

NB = "\u00a0"
ASK = ("Demandez ce qui justifie ce prix : état, étage, vue, extérieur, prestations. Sans raison "
       "solide, le vendeur peut refuser une offre au prix des ventes.")
SALES = f"Médiane de 40 ventes comparables jusqu’à 300{NB}m : 4\u202f000{NB}€/m² × 50{NB}m²."
NO_WORKS = ("works", "Travaux", None, "Saisissez un montant s’il y en a à prévoir.", None, False)


def rows(a: dict) -> list[tuple]:
    return [tuple(x[k] for k in ("key", "label", "amount", "detail", "source", "assumed"))
            for x in a["lines"]]


def test_a_whole_advice_on_a_dear_ad_with_works():
    a = advice(ad(230_000), works=10_000, days_online=200)
    assert {k: v for k, v in a.items() if k not in ("lines", "checks", "assumptions")} == {
        "opening": 184_000, "target": 190_000, "ceiling": 195_000, "price": 230_000,
        "position": "above", "gap_pct": 20.0, "confidence": "high", "n_sales": 40,
        "radius_m": 300, "margin_pct": 3.0, "works": 10_000,
        "verdict": f"Prix affiché 20{NB}% au-dessus des ventes proches, travaux compris."}
    assert rows(a) == [
        ("sales", "Ventes proches", 200_000, SALES, "Ventes DVF", False),
        ("works", "Travaux", -10_000, "Déduits du prix des ventes proches, supposées en état "
         "courant, et non du prix affiché.", "Votre montant", True),
        ("time", "Durée en ligne", None, f"200 jours au prix actuel : jusqu’à 3{NB}% sous le prix "
         f"affiché. L’offre visée est déjà 17,4{NB}% en dessous : rien de plus à déduire.",
         "Dates de l’annonce", True)]
    assert a["checks"] == [f"Aucune des 40 ventes proches n’a atteint ce prix au m². {ASK}"]
    assert a["assumptions"] == [
        "Estimation, pas une expertise : elle ne remplace ni une visite, ni l’avis d’un "
        "professionnel.",
        f"Fourchette de ± 3{NB}% autour des ventes proches : la précision de leur médiane sur 40 "
        "ventes, pas l’état de ce bien.",
        f"Hypothèse, non mesurée : un vendeur accepte 1{NB}% de moins par tranche de 60 jours au "
        f"même prix, 3{NB}% au plus.",
        "Hypothèse, non mesurée : les ventes proches sont en état courant, et les travaux saisis "
        "y ramènent ce bien.",
        "Les ventes ne sont pas corrigées de l’évolution des prix depuis leur date.",
        "Hors frais de notaire."]


def test_a_whole_advice_on_a_cheap_ad_of_unknown_date():
    a = advice(ad(170_000), days_online=None)
    assert a["verdict"] == (
        f"Prix affiché déjà bas : 15{NB}% sous les ventes proches. Vérifiez pourquoi avant "
        "d’offrir ; rien ne justifie de proposer beaucoup moins.")
    assert rows(a) == [
        ("sales", "Ventes proches", 200_000, SALES, "Ventes DVF", False), NO_WORKS,
        ("asking", "Ramené au prix affiché", -30_000,
         "Une offre ne dépasse jamais le prix demandé.", "Annonce", False),
        ("time", "Durée en ligne", None, "Date de mise en ligne inconnue : rien de déduit.",
         "Dates de l’annonce", False)]
    assert a["checks"] == ["Un prix si bas a d’ordinaire une raison : état réel, surface, "
                           "occupation, charges, servitudes."]
    assert not any("travaux" in x for x in a["assumptions"])


def test_a_whole_advice_on_a_price_cut_that_has_waited():
    a = advice(ad(200_000), levels=levels(220_000, 210_000, 200_000, last=70))
    assert figures(a) == (194_000, 198_000, 200_000)
    assert rows(a)[1:] == [
        NO_WORKS,
        ("time", "Durée en ligne", -2_000, f"70 jours au prix actuel : jusqu’à 1{NB}% sous le "
         "prix affiché.", "Dates de l’annonce", True),
        ("cuts", "2 baisses déjà faites", None, f"Déjà dans le prix affiché (9,1{NB}% de moins "
         "depuis la première observation) : rien de plus à déduire.", "Historique du prix", False)]
    assert a["checks"] == []


def test_the_rounding_is_a_line_of_its_own():
    a = advice(ad(230_000), cohort(4_011.0))
    assert a["target"] == 200_000
    assert rows(a)[-1] == ("rounding", "Arrondi", -550, "À un montant rond.", None, False)
    assert all(x["key"] != "rounding" for x in advice()["lines"])


def test_a_surface_with_decimals_and_a_single_day():
    a = advice(ad(215_000, surface=50.5), days_online=1)
    assert line(a, "sales")["detail"].endswith(f"4\u202f000{NB}€/m² × 50,5{NB}m².")
    assert line(a, "time")["detail"] == (
        "1 jour au prix actuel : trop peu pour en tenir compte.")
    assert a["checks"] == [ASK]


def test_every_check_of_a_house_in_full():
    row = ad(dpe="G", seller_kind="pro", property_type="house",
             description="Vendu loué, gros travaux à prévoir, toiture à refaire.")
    occupied = ("Bien occupé : pas de jouissance immédiate (« Vendu loué »), non compté ici.")
    heavy = ("Gros œuvre : budget travaux du même ordre que le prix (« gros travaux »), non "
             "compté ici.")
    known = [
        "DPE G : logement interdit à la location depuis 2025. Rien n’est déduit pour autant : les "
        "ventes proches comptent aussi des logements énergivores.",
        "Le terrain n’entre pas dans le calcul : les maisons sont comparées au m² habitable.",
        "Vendeur professionnel : demandez si ses honoraires sont dans le prix affiché, les ventes "
        "DVF ne les comprennent pas toujours."]
    a = advice(row)
    assert a["checks"] == [occupied, heavy, *known]
    assert line(a, "works")["detail"] == (
        "L’annonce en parle, mais leur montant n’est pas compté : saisissez un devis.")
    assert line(a, "works")["source"] == "Annonce"
    # An amount typed for the works answers the ad's own mention of them.
    assert advice(row, works=20_000)["checks"] == [ASK, occupied, *known]
    assert advice(ad(dpe=" f "))["checks"] == [
        "DPE F : logement interdit à la location à partir de 2028. Rien n’est déduit pour autant "
        ": les ventes proches comptent aussi des logements énergivores."]


def test_a_garage_is_told_by_the_whole_price_and_without_the_energy_rating():
    row = ad(18_000, property_type="parking", surface=None, title="Garage", dpe="G")
    a = advice(row, cohort(15_000.0, 30, basis=market.UNIT))
    assert a["checks"] == [f"Aucune des 30 ventes proches n’a atteint ce prix. {ASK}"]
    assert line(a, "sales")["detail"] == (
        f"Médiane de 30 ventes comparables jusqu’à 300{NB}m : prix entier.")


def test_doubts_on_a_price_are_said_in_full():
    assert advice(ad(130_000), cohort(spread=0.12))["checks"] == [
        "Écart inhabituel avec les ventes proches : une erreur de surface, un bien occupé ou une "
        "vente particulière l’expliquent plus souvent qu’une bonne affaire."]
    assert advice(ad(200_000), levels=levels(400_000, 200_000))["checks"] == [
        f"Prix baissé de 50{NB}% : vérifiez que c’est bien le prix du bien entier (vente à terme, "
        "erreur de saisie)."]


@pytest.mark.parametrize("extra, reason", [
    ({"kind": "for_rent"}, "Location : il n’y a pas de prix d’achat à proposer."),
    ({"kind": "car"}, "Le prix d’offre ne se calcule que pour un bien immobilier à vendre."),
    ({"description": "Vente en viager occupé"},
     "Viager : le montant affiché n’est pas le prix d’une vente classique."),
    ({"price": None}, "Annonce sans prix : rien à comparer aux ventes proches."),
    ({"removed_at": NOW}, "Annonce retirée du site : le bien n’est plus proposé à ce prix."),
    ({"property_type": "immeuble"}, "Immeuble entier : il se vend moins cher au m² que ses "
     "logements un par un, et cette décote n’est pas mesurée ici."),
    ({"property_type": "other"},
     "Type de bien non reconnu : on ne sait pas à quelles ventes le comparer."),
    ({"surface": None}, "Surface absente de l’annonce : le prix au m² ne peut pas être comparé."),
    ({"lat": None}, "Annonce sans position : on ne sait pas quelles ventes sont proches."),
    ({"title": "Local commercial"},
     "Local commercial : autre marché que le logement (« Local commercial »)."),
    ({"title": "Mobil-home"}, "Résidence de loisirs / mobil-home : pas de foncier, €/m² sans "
     "rapport (« Mobil-home »)."),
    ({"title": None, "description": "Immeuble de rapport"},
     "Immeuble entier : autre marché, €/m² non comparable (« Immeuble de rapport »)."),
])
def test_a_refusal_in_full(extra, reason):
    assert advise(ad(**extra)) == {"status": "refused", "reason": reason, "advice": None}


def test_another_market_in_the_description_alone_is_only_a_check():
    a = advice(ad(description="Au-dessus d’un local commercial."))
    assert a["checks"] == ["Local commercial : autre marché que le logement (« local commercial »),"
                           " non compté ici."]


def test_the_refusals_that_quote_a_figure_in_full():
    def why(*args, **kwargs):
        return advise(*args, **kwargs)["reason"]
    assert why(works=100_000) == (
        f"Travaux de 100\u202f000{NB}€, au moins la moitié de la valeur des ventes proches "
        f"(200\u202f000{NB}€) : ces ventes, de logements en état courant, ne décrivent plus ce "
        "bien.")
    assert why(ad(900_000)) == (
        f"Prix affiché 350{NB}% au-dessus des ventes proches : trop loin d’elles pour qu’elles "
        "décrivent ce bien. Vérifiez la surface et le type du bien.")
    assert why(None, cohort(radius_m=2_900)) == (
        f"Comparaison trop fragile, des ventes trop éloignées : 40 ventes jusqu’à 2,9{NB}km, "
        "confiance faible.")
    assert offer.advise(ad(), None, now=NOW)["reason"] == (
        f"Moins de 8 ventes comparables à moins de 3,0{NB}km : pas de quoi fonder un prix.")
    bare = cohort(120.0, 12, surfaces=600.0, basis=market.LAND, scope="terrain nu")
    assert why(ad(90_000, property_type="land", surface=600.0, title="Terrain"), bare) == (
        "Trop peu de ventes de terrains à bâtir autour : celles trouvées mêlent champs et "
        "parcelles constructibles, dont les prix n’ont rien à voir.")


# ------------------------------------------------------------- the small parts

def test_a_note_becomes_a_sentence():
    assert offer._sentence("bien occupé: loué: oui") == "Bien occupé : loué: oui."


def test_figures_as_they_are_written():
    assert [offer._distance(m) for m in (999, 1_000)] == [f"999{NB}m", f"1,0{NB}km"]
    assert [offer._pct(v) for v in (-3.0, 2.55, 10.0)] == [f"3{NB}%", f"2,5{NB}%", f"10{NB}%"]
    assert offer._count(1, "vente", "ventes") == "1 vente"
    assert offer._count(2, "vente", "ventes") == "2 ventes"
    assert offer._line("k", "l", 1.6, "d", None) == {
        "key": "k", "label": "l", "amount": 2, "detail": "d", "source": None, "assumed": False}


@pytest.mark.parametrize("gap, said", [
    (0.0, "au niveau"), (0.049, "au niveau"), (0.05, f"0,1{NB}% au-dessus"),
    (0.5, f"0,5{NB}% au-dessus"), (-0.5, f"0,5{NB}% en dessous")])
def test_an_ordinary_price_against_the_median(gap, said):
    assert offer._verdict("at", gap, 0.0, firm=False) == (
        f"Prix affiché courant : {said} de la médiane des ventes proches.")


def test_an_ordinary_price_with_nothing_to_argue():
    assert offer._verdict("at", 0.0, 1.0, firm=True) == (
        "Prix affiché courant : au niveau de la médiane des ventes proches, travaux compris. "
        "Elles ne donnent pas d’argument pour proposer moins.")


def grade(comparability: float, confidence_raw: float) -> scoring.Grade:
    known = {f.name: None for f in dataclasses.fields(scoring.Grade)}
    return scoring.Grade(**{**known, "comparability": comparability,
                            "confidence_raw": confidence_raw})


@pytest.mark.parametrize("local, comparability, raw, why", [
    # A large cohort counts as full, not as more than full.
    (cohort(n=400, radius_m=0), 0.9, 0.85, "une surface trop différente de celle des ventes trouvées"),
    (cohort(n=8, radius_m=0), 1.0, 0.13, "trop peu de ventes"),
    (cohort(n=60, radius_m=0), 1.0, 0.3, "des prix trop dispersés"),
])
def test_the_weakest_factor_is_the_one_named(local, comparability, raw, why):
    assert offer._weakness(local, grade(comparability, raw)) == why


def test_the_distance_weighs_whole_on_a_garage_and_by_its_root_on_a_home():
    near = scoring.proximity_fit(2_000)
    # One dispersion between the distance and its root: which one is weaker depends on the basis.
    between = (near + math.sqrt(near)) / 2
    far = {"n": 60, "radius_m": 2_000}
    garage = cohort(basis=market.UNIT, **far)
    assert offer._weakness(garage, grade(near, near * between)) == "des ventes trop éloignées"
    home = cohort(**far)
    assert offer._weakness(home, grade(math.sqrt(near), math.sqrt(near) * between)) == (
        "des prix trop dispersés")


def test_the_whole_ad_is_read_for_what_it_says():
    assert offer._text({"title": "T2", "description": "Clair"}) == "T2 Clair"
    assert offer._text({}) == " "
    assert advice(ad(title="Appartement loué", description=None))["checks"] == [
        "Bien occupé : pas de jouissance immédiate (« loué »), non compté ici."]
    # Occupied is not a matter of works.
    assert rows(advice(ad(description="Vendu loué.")))[1] == NO_WORKS


def test_a_figure_is_positive_and_finite():
    assert [offer._number(v) for v in (0.5, 1, 0, -1, math.inf, "3", None)] == [
        0.5, 1.0, None, None, None, None, None]
    assert offer._distance(100_000) == f"100,0{NB}km"


def test_the_smallest_histories_and_samples():
    assert offer.price_moves(levels(2, 1)) == {
        "cuts": 1, "changed_at": NOW - 20 * DAY, "drop_pct": 50.0}
    assert offer.price_moves(levels(1, 2))["drop_pct"] == -100
    assert offer.sale_margin([3_000, 4_000, 5_000], 4_000) > 0
    assert offer.sale_margin([0.5, 1.0, 1.5], 1.0) > 0
    # Around the median it is given, not one of its own.
    assert offer.sale_margin([90, 100, 110], 120) == pytest.approx(
        1.96 * 1.2533 * 1.4826 * 20 / 120 / math.sqrt(3))


def test_each_step_of_the_wait_is_worth_its_percentage(monkeypatch):
    monkeypatch.setattr(offer, "TIME_STEP_PCT", 0.5)
    assert offer.time_allowance_pct(120) == 1.0


def test_a_date_to_come_allows_nothing():
    assert offer.time_allowance_pct(-10) == 0
    assert line(advice(days_online=-10), "time")["detail"] == (
        "0 jour au prix actuel : trop peu pour en tenir compte.")


def test_the_surface_of_a_garage_counts_for_nothing():
    row = ad(18_000, property_type="parking", surface=12.0, title="Garage")
    a = advice(row, cohort(15_000.0, 30, basis=market.UNIT))
    assert a["target"] == 15_000 and line(a, "sales")["detail"].endswith(": prix entier.")


def test_the_price_is_held_against_the_median_it_is_given():
    local = dataclasses.replace(cohort(), median_ppsqm=5_000.0)
    assert advise(ad(900_000), local)["reason"].startswith(f"Prix affiché 260{NB}% au-dessus")


def test_the_limits_of_what_can_be_compared(monkeypatch):
    dear, cheap = ad(240_000), ad(160_000)
    z = scoring.robust_z(4_800, cohort().sample)
    monkeypatch.setattr(scoring, "IMPLAUSIBLE_HARD_Z", -z)
    assert advise(dear)["status"] == "refused"
    monkeypatch.setattr(scoring, "IMPLAUSIBLE_HARD_Z", -z + 1e-6)
    assert advise(dear)["status"] == "advice"
    monkeypatch.setattr(scoring, "IMPLAUSIBLE_KNEE_Z",
                        scoring.robust_z(3_200, cohort().sample))
    assert advice(cheap)["checks"][0].startswith("Écart inhabituel")


def test_the_middle_half_of_the_sales_includes_its_ends():
    local = dataclasses.replace(cohort(), p25_ppsqm=3_800.0, p75_ppsqm=4_200.0)
    assert [advice(ad(price), local)["position"]
            for price in (189_999, 190_000, 210_000, 210_001)] == ["below", "at", "at", "above"]


def test_a_wide_margin_to_the_decimal():
    a = advice(ad(215_555), cohort(spread=0.5))
    assert (a["margin_pct"], a["gap_pct"]) == (14.8, 7.8)
    row = ad(19_000, property_type="parking", surface=None, title="Garage")
    b = advice(row, cohort(15_000.0, 40, 0.5, basis=market.UNIT))
    assert figures(b) == (12_700, 15_000, 17_200)


def test_a_wait_on_a_cheap_ad_comes_off_its_own_price():
    a = advice(ad(170_000), days_online=200)
    assert line(a, "time")["amount"] == -5_100 and a["target"] == 164_000
    # Works that already bring the offer as low as the wait does: nothing more.
    even = advice(ad(200_000), days_online=60, works=2_000)
    assert line(even, "time")["amount"] is None


def test_a_short_wait_and_a_long_one_seen_late():
    assert rows(advice())[2] == (
        "time", "Durée en ligne", None, "10 jours au prix actuel : trop peu pour en tenir compte.",
        "Dates de l’annonce", False)
    late = advice(ad(posted_at=None), days_online=70)
    assert line(late, "time")["detail"] == (
        f"Au moins 70 jours au prix actuel : jusqu’à 1{NB}% sous le prix affiché.")


@pytest.mark.parametrize("prices, said", [
    ((200_000, 190_000, 200_000), ""),
    ((201_000, 200_000), f" (0,5{NB}% de moins depuis la première observation)")])
def test_a_small_drop_is_said_and_none_is_not(prices, said):
    a = advice(ad(200_000), levels=levels(*prices))
    assert line(a, "cuts")["label"] == "1 baisse déjà faite"
    assert line(a, "cuts")["detail"] == f"Déjà dans le prix affiché{said} : rien de plus à déduire."


def test_a_check_starts_right_at_its_limit():
    a = advice(ad(195_000), levels=levels(300_000, 195_000))
    assert a["checks"][0].startswith(f"Prix baissé de 35{NB}%")
    # A price one sale reached is not unheard of.
    local = cohort()
    local.sample[-1] = 4_400.0
    assert advice(ad(220_000), local)["checks"] == [ASK]
