"""The comparison's answer to the model, figure by figure and word for word:
ads made up here, no cache read (`assistant/comparison.py`)."""
from __future__ import annotations

import asyncio
import json

import pytest

from arpent import cars
from arpent.assistant import comparison
from arpent.tools import cache_search, environs

GAP = "% sous le marché (négatif : au-dessus)"
RISKS = "risques à regarder (numéros des annonces)"
NOTE = ("tableau affiché sous ta réponse, ne le recopie pas ; null : non connu ; la mensualité (ou "
        "le revenu nécessaire) y est aussi, selon des réglages que tu n'as pas")
EMPTY = {"risks": [{"label": "Radon", "status": "low"}]}


def ad(lid, listing=None, **page):
    return {"listing": {"id": lid, "kind": "for_sale", **(listing or {})}, **page}


@pytest.fixture
def site(monkeypatch):
    """`site(ads, around)`: the ads of the cache, and what is around each."""
    def put(ads, around=None):
        async def build(listing):
            found = (around or {}).get(listing["id"], EMPTY)
            if isinstance(found, Exception):
                raise found
            return found

        monkeypatch.setattr(environs, "build", build)
        monkeypatch.setattr(cache_search, "detail", {a["listing"]["id"]: a for a in ads}.get)
        monkeypatch.setattr(cache_search, "car_ids", lambda ids: [i for i in ids if i == "car"])
        return lambda: compare(*(a["listing"]["id"] for a in ads))
    return put


def compare(*ids):
    text, block = asyncio.run(comparison.compare({"listing_ids": list(ids)}))
    answer = json.loads(text)
    assert text == json.dumps(answer, ensure_ascii=False)
    return answer, block


def place(key, *metres):
    return {"key": key, "nearest": [{"distance_m": m} for m in metres]}


def test_two_sales_line_by_line(site):
    said, block = site([
        ad("a", {"price": 150_000.4, "price_per_sqm": 2000.4, "surface": 75.4, "rooms": 3, "dpe": "c",
                 "days_online": 12.6, "property_type": "apartment", "city": "Nancy",
                 "market": {"decote_pct": 12.4}},
           price_history=[{"price": 160_000}, {"price": 155_000}, {"price": 150_000}]),
        ad("b", {"price": 175_000, "price_per_sqm": 2500.6, "surface": 70, "rooms": None, "dpe": "H",
                 "property_type": "house", "removed_at": 5, "market": {"decote_pct": -3.6},
                 "proximity": {"station_m": 0, "ecole_m": 250.6}}, price_history=[]),
    ], {
        "a": {"risks": [{"label": "Argiles", "status": "high"}, {"label": "Radon", "status": "low"}],
              "transports": [place("bus_stop", 10), place("rail_station", 900.4, 1200)],
              "schools": [place("nursery_school", 500), place("primary_school", 450), place("college", 5)]},
        "b": {"risks": [{"label": "Argiles", "status": "high"}, {"label": "Bruit", "status": "high"}],
              "transports": [place("rail_station", 5)], "schools": [place("primary_school", 5)]},
    })()
    assert block == {"type": "comparison", "kind": "for_sale", "listing_ids": ["a", "b"]}
    assert said == {
        "annonces": ["1 (a) : appartement à Nancy", "2 (b) : maison, annonce retirée du site"],
        "lignes": {
            "prix (€)": [150_000, 175_000], "prix au m² (€)": [2000, 2501], GAP: [12, -4],
            "surface (m²)": [75, 70], "pièces": [3, None], "DPE": ["C", None],
            "jours en ligne": [13, None], "évolution du prix (%)": [-6.2, None],
            "gare (m)": [900, 0], "école (m)": [450, 251]},
        "écarts": ["prix (€) : le 1 le plus bas, écart de 25000",
                   "prix au m² (€) : le 1 le plus bas, écart de 501",
                   f"{GAP} : le 1 le plus haut, écart de 16",
                   "gare (m) : le 2 le plus bas, écart de 900",
                   "école (m) : le 2 le plus bas, écart de 199"],
        RISKS: {"Argiles": [1, 2], "Bruit": [2]},
        "note": NOTE,
    }


def test_two_rentals_line_by_line(site):
    rents = [{"median": None}, {"median": 800}, {"median": 100}]
    said, block = site([
        ad("a", {"kind": "for_rent", "price": 700, "price_per_sqm": 11.666, "property_type": "studio"},
           rents={"summaries": rents}),
        ad("b", {"kind": "for_rent", "price": 900, "price_per_sqm": 11.5},
           rents={"summaries": rents}),
        ad("c", {"kind": "for_rent"}, rents={"summaries": rents}),
        ad("d", {"kind": "for_rent", "price": 700}, rents={"summaries": [{}]}),
    ], {"a": {"schools": [place("nursery_school", 300), place("primary_school", 400)]}})()
    assert block == {"type": "comparison", "kind": "for_rent", "listing_ids": ["a", "b", "c", "d"]}
    assert list(said["lignes"])[:2] == ["loyer (€/mois)", "loyer au m² (€)"]
    assert said["lignes"]["loyer au m² (€)"] == [11.67, 11.5, None, None]
    assert said["lignes"][GAP] == [12, -12, None, None]
    assert said["lignes"]["école (m)"] == [300, None, None, None]
    assert said["écarts"] == ["loyer (€/mois) : le 1 et le 4 le plus bas, écart de 200",
                              "loyer au m² (€) : le 2 le plus bas, écart de 0.17",
                              f"{GAP} : le 1 le plus haut, écart de 24"]
    assert said["annonces"][1] == "2 (b) : bien"


def test_what_cannot_be_ranked(site):
    said, _ = site([
        ad("a", {"price": 65_000.4, "price_warning": "viager"}),
        ad("b", {"price": 90_000, "price_per_sqm": 9, "property_type": "land"}),
        ad("c", {"price": 90_000, "price_per_sqm": 9, "property_type": "parking"},
           price_history=[{"price": 0}, {"price": 5}]),
        ad("d", {"city": "C" * 61, "dpe": "X"}, price_history=[{"price": 3}, {"price": 4}]),
    ], {"a": {}, "b": {"risks": [{"label": "x", "status": "unknown"}, {"label": "y", "status": "error"}]},
        "c": {"risks": [{"label": "x", "status": "unknown"}, {"label": "y", "status": "low"}]},
        "d": OSError("down")})()
    assert said["lignes"]["prix (€)"] == [None, 90_000, 90_000, None]
    assert said["lignes"]["prix au m² (€)"] == [None] * 4
    assert said["lignes"]["évolution du prix (%)"] == [None, None, None, 33.3]
    assert (said["écarts"], said[RISKS], said["lignes"]["DPE"]) == ([], {}, [None] * 4)
    assert said["risques non connus"] == [1, 2, 4]
    assert said["attention"] == ["1 : viager, prix 65000 € non comparable"]
    assert said["annonces"][1:] == ["2 (b) : terrain", "3 (c) : parking", f"4 (d) : bien à {'C' * 60}"]


def test_surroundings_too_slow_or_broken_are_left_out(site, monkeypatch, caplog):
    caplog.set_level("INFO", logger=comparison.log.name)
    ask = site([ad("a"), ad("b")], {"a": ValueError("secret")})
    assert ask()[0]["risques non connus"] == [1]
    assert [r.getMessage() for r in caplog.records] == ["comparison: no surroundings (ValueError)"]

    async def slow(_):
        await asyncio.sleep(5)

    monkeypatch.setattr(environs, "build", slow)
    monkeypatch.setattr(comparison, "ENVIRONS_TIMEOUT_S", 0.01)
    assert ask()[0]["risques non connus"] == [1, 2]


def test_the_ads_asked_for_are_the_ones_whose_surroundings_are_read(site, monkeypatch):
    ask, seen = site([ad("a", {"lat": 1}), ad("b", {"lat": 2})]), []

    async def build(listing):
        seen.append(listing["lat"])
        return EMPTY

    monkeypatch.setattr(environs, "build", build)
    ask()
    assert seen == [1, 2]


TWO = ("il faut au moins 2 annonces différentes : demande à la personne lesquelles, ou reprends les "
       "id de search_cache ou des cartes déjà affichées")


@pytest.mark.parametrize(("args", "why"), [
    ({}, TWO), ({"listing_ids": "ab"}, TWO), ({"listing_ids": ["a", "a"]}, TWO),
    ({"listing_ids": list("abcde")}, "4 annonces au plus : garde les plus proches de la demande, et dis "
                                     "lesquelles tu laisses de côté"),
    ({"listing_ids": ["a", "y" * 65, 7]}, f"annonces inconnues : {'y' * 64}, 7 — reprends les id "
                                          "renvoyés par search_cache"),
    ({"listing_ids": ["a", "none", "car"]}, cars.REFUSED),
    ({"listing_ids": ["a", "boat"]}, "seuls des biens immobiliers à vendre ou à louer se comparent"),
    ({"listing_ids": ["a", "rent", "b"]},
     "une vente ne se compare pas à une location, leurs prix ne disent pas la même chose (ventes : a, b ; "
     "locations : rent). Dis-le, et propose de comparer celles de même nature"),
])
def test_what_is_refused(site, args, why):
    site([ad("a"), ad("b"), ad("rent", {"kind": "for_rent"}), ad("boat", {"kind": "boat"})])
    assert asyncio.run(comparison.compare(args)) == (json.dumps({"error": why}, ensure_ascii=False), None)


def test_a_car_unknown_while_cars_are_on_is_an_unknown_ad(site, monkeypatch):
    monkeypatch.setenv("ARPENT_CARS", "1")
    assert cars.enabled()
    site([ad("a")])
    assert compare("a", "car") == ({"error": "annonces inconnues : car — reprends les id renvoyés par "
                                             "search_cache"}, None)


def test_a_cache_that_cannot_be_read(site, monkeypatch, caplog):
    monkeypatch.setattr(cache_search, "detail", lambda _: 1 / 0)
    assert compare("a", "b") == (
        {"error": "les annonces ne peuvent pas être lues pour le moment : pas de comparatif"}, None)
    assert [r.getMessage() for r in caplog.records] == [
        "comparison: the listings cache could not be read"]
