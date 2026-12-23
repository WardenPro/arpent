"""The model reads the ad, the site checks what it read (`arpent.ad_reading`)."""
from __future__ import annotations

import asyncio
import json

import pytest

from arpent import ad_reading as ar, listing_facts as lf
from arpent.assistant import ui_tools

BAKERY = ("Ancienne boulangerie avec logement à l'étage.\nTaxe foncière 1 400 €, toiture en "
          "mauvais état.")


def units(value, quote):
    return {"units": {"value": value, "quote": quote}}


def shops(value, quote):
    return {"shops": {"value": value, "quote": quote}}


def tax(value, quote):
    return {"property_tax_annual": {"value": value, "quote": quote}}


def work(what, quote, **cost):
    return {"works": [{"what": what, "quote": quote, **cost}]}


def refused(text, said):
    with pytest.raises(ar.Unproved) as e:
        ar.read(text, said)
    return str(e.value)


# --------------------------------------------- what the patterns miss

def test_a_shop_and_a_home_said_in_other_words():
    rules = lf.for_card(BAKERY)
    assert rules["units"] is rules["shops"] is None  # the patterns read neither
    ad = ar.merge(rules, ar.read(BAKERY, {
        **units(1, "logement à l'étage"), **shops(1, "Ancienne boulangerie")}))
    assert (ad["units"]["value"], ad["shops"]["value"]) == (1, 1)
    assert ad["doubts"] == []
    assert [w["what"] for w in ad["works"]] == ["toiture"]  # the patterns' stay
    assert lf.from_ad(ad, {}) == {"units": 1, "shops": 1, "property_type": "building"}


@pytest.mark.parametrize("text, n", [
    ("Immeuble libre, 3 T2 et 1 T3", 4),
    ("RDC T2 loué 450 €, 1er T3 loué 560 €, 2e T2 loué 430 €", 3),
    ("Immeuble de 4 logements : 3 T2 et 1 T3", 4),
    ("Immeuble de 4 logements dont 1 studio", 4),
    ("Maison divisée en deux logements", 2),
    ("Une maison et 2 appartements", 3),
    ("Un appartement T4 traversant", 1),
    ("Appartement de type T3 bis", 1),
    ("potentiel de 5 lots, actuellement un appartement", 1),
    ("2 logements : 1 T2 et 1 T3", 2), ("Immeuble de 50 logements", 50),
    ("Trois beaux appartements, possibilité d'en créer un 4e", 3)])
def test_homes_counted_in_their_passage(text, n):
    found = ar.read(text, units(n, text))
    assert found == {"doubts": [], "units": {"value": n, "quote": text, "by": "assistant"}}


@pytest.mark.parametrize("text, n", [
    ("Un appartement par niveau, sur 3 niveaux", 3), ("Loge de gardien occupée", 1),
    ("3 appartements et 1 studio", 3), ("Un T2 au 1er, un T3 au 2e", 1)])
def test_a_count_the_passage_only_suggests_is_to_confirm(text, n):
    doubt, = ar.read(text, units(n, text))["doubts"]
    assert doubt == {"about": "units", "line": (
        f"Nombre de logements à confirmer : l'assistant en compte {n} d'après « {text} ».")}


# --------------------------------------------- what is refused

def test_a_passage_that_is_not_in_the_ad_is_refused():
    why = refused("Immeuble 220 m², un appartement", units(4, "4 appartements"))
    assert why.startswith("reading.units : « 4 appartements » ne figure pas dans l'annonce")


@pytest.mark.parametrize("text, quote, n", [
    ("Immeuble 220 m²", "Immeuble 220 m²", 4),
    ("Un appartement de 4 pièces, 4 chambres, loué 4 ans, 4 €, 4 m²", "Un appartement de 4 "
     "pièces, 4 chambres, loué 4 ans, 4 €, 4 m²", 4)])
def test_a_number_the_passage_does_not_hold_is_refused(text, quote, n):
    assert refused(text, units(n, quote)) == (
        f"reading.units : « {lf._norm(quote)} » ne dit pas {n} logements ; cite le passage qui les "
        "compte, ou retire units")


@pytest.mark.parametrize("text, quote", [
    ("Possibilité de créer 4 logements", "Possibilité de créer 4 logements"),
    ("Possibilité de créer 4 logements", "4 logements"),  # the passage cut short
    ("Un hangar. 4 logements possibles", "4 logements possibles")])
def test_homes_that_could_be_made_are_refused(text, quote):
    assert "dit ce qu'on pourrait y créer" in refused(text, units(4, quote))


@pytest.mark.parametrize("text", [
    "Immeuble proche commerces", "Commerces à pied", "À deux pas des boutiques"])
def test_the_shops_of_the_street_are_refused(text):
    assert refused(text, shops(1, text)) == (
        f"reading.shops : « {lf._norm(text)} » parle des environs, pas d'un local vendu ; "
        "retire shops")


def test_a_shop_that_could_be_made_is_refused():
    for text, quote in (("Possibilité de créer un commerce", "possibilité de créer un commerce"),
                        ("Rez-de-chaussée transformable en atelier",
                         "rez-de-chaussée transformable en atelier"),
                        # The passage cut short, whether the patterns know the word or not.
                        ("Possibilité de créer un commerce", "un commerce"),
                        ("Possibilité de créer une boulangerie", "une boulangerie")):
        assert refused(text, shops(1, quote)) == (
            f"reading.shops : « {quote} » dit un local possible, pas un local vendu ; retire shops")


@pytest.mark.parametrize("text, n, sure", [
    ("Situé en centre-ville, immeuble avec une boutique", 1, True),
    ("Proche gare, un commerce au rdc", 1, True),
    ("Deux cellules commerciales", 2, True), ("Boulangerie et salon de coiffure", 2, False)])
def test_shops_backed_or_to_confirm(text, n, sure):
    found = ar.read(text, shops(n, text))
    assert found["shops"] == {"value": n, "quote": text, "by": "assistant"}
    assert found["doubts"] == ([] if sure else [{"about": "shops", "line": (
        f"Nombre de locaux commerciaux à confirmer : l'assistant en compte {n} d'après « {text} ».")}])


@pytest.mark.parametrize("text, value", [
    ("Foncier 1 950 €/an", 1950), ("TF : 890 €", 890), ("Taxe foncière 2200", 2200),
    ("Taxe foncière 75 € par mois", 900), ("Taxe foncière 890,60 €", 891),
    ("Taxe foncière 890 €", 891),  # rounded by the model
    ("Taxe foncière 100 €", 100), ("Taxe foncière 50 000 €", 50000)])
def test_the_tax_of_its_passage(text, value):
    assert ar.read(text, tax(value, text))["property_tax_annual"] == {
        "amount": float(value), "quote": text, "by": "assistant"}


@pytest.mark.parametrize("text, value, why", [
    ("Taxe foncière 2 200 €", 876, "« taxe foncière 2 200 € » ne contient pas 876 € ; recopie le "
     "montant de l'annonce"),
    ("Taxe foncière 890 €", 892, "« taxe foncière 890 € » ne contient pas 892 € ; recopie le "
     "montant de l'annonce"),
    ("Charges 1 200 € par an", 1200, "« charges 1 200 € par an » ne parle pas de taxe foncière ; "
     "cite son passage"),
    *((f"Taxe foncière {n} €", v, "value en € par an, entre 100 € et 50 000 €")
      for n, v in ((20, 20), (890, True), (890, "890")))])
def test_a_tax_its_passage_does_not_back_is_refused(text, value, why):
    assert refused(text, tax(value, text)).replace("\u202f", " ") == (
        f"reading.property_tax_annual : {why}")


@pytest.mark.parametrize("text, cost, amount", [
    ("Prévoir un coup de neuf sur les huisseries", {}, None),
    ("La toiture n'est pas en bon état", {}, None),
    ("Le toit prend l'eau", {}, None),
    ("Toiture à refaire, devis 18 000 €", {"cost": 18000}, 18000.0),
    ("Toiture à refaire, devis 18 000 €", {"cost": 18001}, 18001.0),  # rounded
    # Read piece by piece: what one says done or not needed is not the other's.
    ("Façade refaite, toiture à prévoir", {}, None), ("Façade refaite et toiture à prévoir", {}, None),
    ("Pas de travaux intérieurs, toiture à prévoir", {}, None),
    ("Pas de travaux intérieurs et toiture à prévoir", {}, None)])
def test_works_however_said(text, cost, amount):
    assert ar.read(text, work("toiture", text, **cost))["works"] == [
        {"what": "toiture", "amount": amount, "quote": text, "by": "assistant"}]


@pytest.mark.parametrize("text", ["Toiture refaite en 2022", "Aucun travaux à prévoir"])
def test_works_done_or_not_needed_are_refused(text):
    assert refused(text, work("toiture", text)) == (
        f"reading.works : « {text.lower()} » dit des travaux déjà faits, ou aucun à prévoir ; "
        "retire-les")


GIVE = {
    "units": lambda quote: units(2, quote), "shops": lambda quote: shops(1, quote),
    "property_tax_annual": lambda quote: tax(900, quote),
    "works": lambda quote: work("toiture", quote)}


@pytest.mark.parametrize("name", GIVE)
def test_each_fact_says_what_it_lacks(name):
    text = "Toiture à refaire. Un appartement"
    assert refused(text, {name: [1] if name == "works" else 1}) == (
        f"reading.{name} : {{value, quote}} attendu")
    assert refused(text, GIVE[name](" ")) == (
        f"reading.{name} : quote manquante, cite le passage exact de l'annonce")
    assert refused(text, GIVE[name]("2 studios " * 20)) == (
        f"reading.{name} : « {('2 studios ' * 12).strip()} » ne figure pas dans l'annonce, cite "
        "son passage exact ; ce que l'annonce ne dit pas ne se passe pas").replace(
            "studios »", "studios  »")  # cut at 120 characters, a space


def test_malformed_readings_say_what_to_give():
    text = "Toiture à refaire. Un appartement"
    assert refused(text, []).startswith("reading : un objet attendu ; lis l'annonce entière")
    for n in (0, 51, 1.5, True, "1"):
        assert "value entier entre 1 et 50" in refused(text, units(n, "Un appartement"))
    assert refused(text, {"works": {}}) == "reading.works : une liste de {what, quote, cost}"
    assert refused(text, work("piscine", "Toiture à refaire")) == (
        "reading.works : what parmi toiture, façade, électricité, chauffage, menuiseries, "
        "plomberie, isolation, travaux")
    text = "Toiture à refaire, devis 2 €"
    for cost in (9000, 4, True, "x"):
        assert refused(text, work("toiture", text, cost=cost)) == (
            "reading.works : « toiture à refaire, devis 2 € » ne contient pas ce montant ; cost "
            "absent quand l'annonce ne le donne pas")
    assert ar.read(text, {}) == {"doubts": []}


# What the clause says before the passage is read with it, wherever it is cut.
@pytest.mark.parametrize("text, quote, n, homes", [
    ("Un T2, possibilité de créer un T2", "un T2", 1, True),  # the first of the two
    ("Un T2 avec grand jardin, possibilité de créer un T2 avec grand balcon",
     "un T2 avec grand balcon", 1, False),
    # Over two clauses: found by its first words.
    ("Possibilité de créer 4 logements avec jardin. Cour", "4 logements avec jardin. Cour", 4, False),
    ("4 logements. Possibilité de créer 4 logements", "4 logements", 4, True),
    ("3 T2 rénovés et 1 T3", "3 T2 … 1 T3", 4, True)])
def test_a_passage_is_read_with_what_comes_before_it(text, quote, n, homes):
    if homes:
        assert ar.read(text, units(n, quote))["doubts"] == []
    else:
        assert refused(text, units(n, quote)) == (
            f"reading.units : « {quote.lower()} » dit ce qu'on pourrait y créer, pas ce qui existe ; "
            "passe les logements existants, ou retire units")


def test_a_passage_over_several_clauses_has_nothing_before_it():
    assert ar._passage("Cave. T2. T3. T4.", "T2. T3 … T4.", "units") == ("", "t2. t3 t4")


# --------------------------------------------- two readings

def test_two_readings_that_differ_are_both_said():
    text = "Immeuble de 3 appartements.\nTaxe foncière 2 200 €.\nT2, T2, T3, T4 libres. Foncier 1 100 €"
    ad = ar.merge(lf.for_card(text), ar.read(text, {
        **units(4, "T2, T2, T3, T4 libres"), **tax(1100, "Foncier 1 100 €")}))
    assert ad["units"]["value"] == 4 and ad["property_tax_annual"]["amount"] == 1100
    said = [d["line"].replace("\u202f", " ").replace("\u00a0", " ") for d in ad["doubts"]]
    assert said == [
        "Nombre de logements à confirmer, deux lectures de l'annonce : 4 (« T2, T2, T3, T4 libres ») "
        "ou 3 (« Immeuble de 3 appartements. »).",
        "Taxe foncière à confirmer, deux lectures de l'annonce : 1 100 € (« Foncier 1 100 € ») "
        "ou 2 200 € (« Taxe foncière 2 200 €. »)."]
    used = {"units": 4, "property_tax_annual": 1100, "property_type": "building"}
    assert [short for short, _ in lf.open_points(ad, used)] == [
        "nombre de logements", "taxe foncière"]
    lines = lf.checks(ad, {"units": 4, "property_tax_annual": 1100, "property_type": "building"})
    assert len(lines) == 2
    # Set by the person: no longer a doubt between two readings, but not the ad's.
    lines = lf.checks(ad, {"units": 3, "property_tax_annual": 2200, "property_type": "building"})
    assert not any("deux lectures" in line for line in lines) and len(lines) == 2


def test_the_same_reading_twice_is_no_doubt():
    text = "Immeuble de 3 appartements, travaux à prévoir, façade à ravaler"
    ad = ar.merge(lf.for_card(text), ar.read(text, {
        **units(3, "3 appartements"), **work("façade", "façade à ravaler")}))
    assert ad["doubts"] == [] and [w["what"] for w in ad["works"]] == ["façade"]
    # A home with neither: the patterns' reading, untouched.
    rules = lf.for_card(text)
    assert ar.merge(rules, ar.read(text, {})) == {**rules, "doubts": []}


def test_two_counts_of_shops_are_both_said():
    text = "Deux boutiques.\nTrois commerces loués"
    ad = ar.merge(lf.for_card(text), ar.read(text, shops(2, "Deux boutiques")))
    assert [d["line"] for d in ad["doubts"]] == [
        "Nombre de locaux commerciaux à confirmer, deux lectures de l'annonce : 2 (« Deux "
        "boutiques ») ou 3 (« Trois commerces loués »)."]
    assert lf.open_points(ad, {})[0][0] == "nombre de locaux"


@pytest.mark.parametrize("text, what, quote, works", [
    ("Toiture à refaire. Façade à ravaler", "façade", "Façade à ravaler", ["façade", "toiture"]),
    # « travaux », said no more precisely, are those the model named.
    ("Travaux à prévoir. Le toit prend l'eau", "toiture", "Le toit prend l'eau", ["toiture"])])
def test_the_works_only_the_patterns_saw_stay(text, what, quote, works):
    ad = ar.merge(lf.for_card(text), ar.read(text, work(what, quote)))
    assert [w["what"] for w in ad["works"]] == works


def test_a_doubt_on_the_passage_gives_way_to_the_other_reading():
    text = "Immeuble de 4 appartements.\nUn logement par niveau, sur 3 niveaux"
    ad = ar.merge(lf.for_card(text), ar.read(text, units(3, "Un logement par niveau, sur 3 niveaux")))
    assert len(ad["doubts"]) == 1 and "deux lectures" in ad["doubts"][0]["line"]


def test_what_was_read_is_shown_with_its_passage():
    ad = ar.merge(lf.for_card(BAKERY), ar.read(BAKERY, {
        **units(1, "logement à l'étage"), **shops(1, "Ancienne boulangerie")}))
    assert [(s["what"].replace("\u202f", " ").replace("\u00a0", " "), s["quote"])
            for s in ar.lines(ad, True)] == [
        ("1 logement", "logement à l'étage"), ("1 local commercial", "Ancienne boulangerie"),
        ("taxe foncière 1 400 €/an", "Taxe foncière 1 400 €, toiture en mauvais état."),
        ("toiture à prévoir", "Taxe foncière 1 400 €, toiture en mauvais état.")]
    many = lf.for_card("3 appartements et 2 locaux commerciaux, travaux à prévoir : 9 000 €")
    assert [s["what"].replace("\u202f", " ").replace("\u00a0", " ") for s in ar.lines(many, True)] == [
        "3 logements", "2 locaux commerciaux", "travaux annoncés (9 000 €)"]
    two = "Deux appartements à vendre"  # what the model read is what is sold, a building or not
    ad = ar.merge(lf.for_card(two), ar.read(two, units(2, "Deux appartements")))
    assert ar.lines(ad, False) == [{"what": "2 logements", "quote": "Deux appartements"}]
    # A flat's neighbours, counted by the patterns, are not what it sells.
    flat = lf.for_card("T2 dans une résidence de 50 logements")
    assert ar.lines(flat, False) == ar.lines(None, True) == []


# --------------------------------------------- the card and the MCP tool

def _show(rental, text=BAKERY):
    answer, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [
        {"label": "Immeuble", "listing_id": "a1", "price": 90000, "rent_monthly": 900, **rental}]},
        set, texts=lambda ids: {"a1": text})
    return json.loads(answer), block


def test_the_card_asks_the_model_to_read_the_ad():
    answer, block = _show({})
    assert block is None and answer["error"].startswith("bien 1 : reading manquant ; lis l'annonce")
    # Not in the cache, there is nothing to read.
    _, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [
        {"label": "x", "listing_id": "a1", "price": 9e4, "rent_monthly": 900}]},
        set, texts=lambda ids: {})
    assert block is not None


def test_the_card_counts_what_the_model_read_and_proved():
    _, block = _show({"reading": {**units(1, "logement à l'étage"),
                                  **shops(1, "Ancienne boulangerie")}})
    item, = block["items"]
    assert item["figures"]["units"] == 1 and item["figures"]["property_type"] == "building"
    assert [s["what"] for s in item["said"]][:2] == ["1 logement", "1 local commercial"]
    assert not [r for r in item["regimes"] if r["regime"].startswith("lmnp") and r["available"]]
    # Changed by the person, the card still shows what was read.
    mine = {k: v for k, v in item["figures"].items() if v is not None}
    again = ui_tools.edit_cashflow(json.loads(json.dumps(block)), 0, {**mine, "rent_monthly": 950})
    assert again["items"][0]["said"] == item["said"]


def test_the_card_refuses_what_the_ad_does_not_prove():
    answer, block = _show({"units": 4, "reading": units(4, "4 appartements")})
    assert block is None and "ne figure pas dans l'annonce" in answer["error"]
    answer, block = _show({"units": 4, "reading": units(1, "logement à l'étage")})
    assert block is None and "units 4 : l'annonce vend 1 logement" in answer["error"]
    answer, block = _show({"units": 4, "reading": {}})
    assert block is None and "rien ne le prouve dans l'annonce" in answer["error"]


def test_the_card_refuses_a_building_counted_against_its_ad():
    sold = "Immeuble de 3 appartements"
    # One home, for a building; another count, its type given or not; lots say theirs.
    for given in ({"units": 1, "property_type": "building"}, {"units": 4, "property_type": "building"},
                  {"units": 4}):
        answer, block = _show({**given, "reading": units(3, "3 appartements")}, sold)
        assert block is None and answer["error"].startswith(
            f"bien 1, units {given['units']} : l'annonce vend 3 logements")
    lots = [{"kind": "logement", "label": f"T{n}", "rent_monthly": 400, "source": "estime"}
            for n in (1, 2)]
    _, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [
        {"label": "x", "listing_id": "a1", "price": 9e4, "lots": lots, "units": 2,
         "reading": {}}]}, set, texts=lambda ids: {"a1": sold})
    assert block is not None


def test_the_card_shows_what_the_patterns_read_of_a_building_only():
    _, block = _show({"property_type": "building", "reading": {}}, "Immeuble de 3 appartements")
    assert block["items"][0]["said"] == [
        {"what": "3 logements", "quote": "Immeuble de 3 appartements"}]
    _, block = _show({"reading": {}}, "T2 dans une résidence de 50 logements")
    assert "said" not in block["items"][0]


def test_the_tax_of_the_ad_asks_no_estimate(monkeypatch):
    from arpent import property_tax
    monkeypatch.setattr(property_tax, "for_cashflow", lambda *a: pytest.fail("looked up"))
    _, block = _show({"insee": "62361", "reading": {}})
    assert block["items"][0]["owner_costs_detail"]["property_tax"] == 1400


def test_a_card_without_an_ad_reads_none():
    _, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [
        {"label": "x", "price": 9e4, "rent_monthly": 900}]},
        set, texts=lambda ids: pytest.fail("ads read for none"))
    assert "said" not in block["items"][0]


def test_the_checks_left_open_are_told_at_the_next_turn():
    assert ui_tools._checks_line(["Un.", "Deux."]) == " ; à vérifier : Un. Deux."
    assert ui_tools._checks_line(None) == ""


def test_the_mcp_tool_checks_the_reading_too(monkeypatch):
    from arpent import server
    monkeypatch.setattr(server, "_cached_texts", lambda ids: {"a1": BAKERY})

    def run(**kw):
        return asyncio.run(server.rental_cashflow(90000, 900, **kw))

    out = run(listing_id="a1", reading={**units(1, "logement à l'étage"),
                                        **shops(1, "Ancienne boulangerie")})
    assert any(w.replace("\u00a0", " ").startswith("Local commercial compté comme un logement")
               for w in out["warnings"])
    assert "ne figure pas dans l'annonce" in run(
        listing_id="a1", reading=units(4, "4 appartements"))["error"]
    for alone in ({"reading": {}}, {"reading": {}, "listing_id": "zz"}):
        assert "passe le listing_id d'une annonce du cache" in run(**alone)["error"]
    assert "error" not in run(listing_id="a1")  # the patterns alone, still


def test_the_schema_names_the_works_the_patterns_know():
    assert ar.SCHEMA["properties"]["works"]["items"]["properties"]["what"]["enum"] == [
        "toiture", "façade", "électricité", "chauffage", "menuiseries", "plomberie", "isolation",
        "travaux"]


def test_a_fact_of_the_schema_comes_with_its_passage():
    assert ar._fact({"type": "integer"}, "logements") == {
        "type": "object", "description": "logements",
        "properties": {"value": {"type": "integer"}, "quote": ar._QUOTED},
        "required": ["value", "quote"]}
