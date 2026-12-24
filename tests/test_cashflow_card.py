"""The cash-flow card (`ui_tools.present_cashflow`): the site does the sums, the
model only passes the figures; one card per answer, a specialist's included."""
from __future__ import annotations

import json

import pytest

from arpent import property_tax
from arpent.assistant import loop, ui_tools
from arpent.assistant.providers import Message
from arpent.assistant.providers.fake import FakeProvider
from arpent.tools import borrowing, cashflow

from .test_property_tax import reference  # noqa: F401 — the REI built into a DVF file

F2 = {"label": "F2 rue Danseuse", "listing_id": "a1", "price": 44500, "rent_monthly": 460,
      "rent_note": "annonce : 460 € CC"}
F2_BIS = {"label": "F2 Langevin", "price": 44500, "rent_monthly": 440}


def exists(ids):
    assert ids, "the cache is asked about no ad"
    return {i for i in ids if i in {"a1", "a2"}}


def show(args):
    return ui_tools.handle("present_cashflow", args, exists)


def test_the_card_holds_the_calculators_own_figures():
    text, block = show({"title": "Cash-flow des F2", "rentals": [F2, F2_BIS]})
    own = cashflow.rental_cashflow(cashflow.Rental(44500, 460), cashflow.Tax(),
                                   borrowing.LoanTerms())
    first = block["items"][0]
    assert block["type"] == "cashflow" and first["monthly"] == own["monthly"]
    assert first["yields"] == own["yields"] and first["loan"] == own["loan"]
    assert first["annual"]["cashflow_after_tax"] == own["annual"]["cashflow_after_tax"]
    assert first["listing_id"] == "a1" and block["items"][1]["listing_id"] is None
    assert first["rent_note"] == "annonce : 460 € CC" and "summary" not in first
    assert block["regime"] == cashflow.REGIMES["micro_foncier"]
    # What both share is said once; the taxe foncière differs, so stays with each.
    assert any(a.startswith("Vacance 1 mois") for a in block["assumptions"])
    assert first["assumptions"] == ["Taxe foncière 460 € par an (hypothèse par défaut)."]
    assert block["warnings"] == ["Tranche d'imposition non donnée : 30 % retenue, à confirmer."]
    # The better regime is worth its own figures, so it stays with each property.
    assert len(first["warnings"]) == 1
    assert first["warnings"][0].startswith("Régime le plus favorable ici : meublé LMNP")
    assert first["regimes"] == own["regimes"]
    assert first["price"] == 44500 and block["subtitle"] == ""
    assert "derrière « Détails »" in text  # written as is, not as \u escapes
    second = block["items"][1]
    # « 460 € CC » with no charges given: said, first of its warnings.
    assert [c[:24] for c in first["checks"]] == ["Loyer charges comprises,"]
    assert "checks" not in second
    assert json.loads(text) == {
        "shown": "Cash-flow des F2",
        "biens": [{"bien": i["label"], "resume": r["summary"], "rendements": i["yields"],
                   "alertes": [*i.get("checks", []), *i["warnings"]]}
                  for i, r in ((first, own), (second, _own(440)))],
        "hypotheses": block["assumptions"], "alertes": block["warnings"],
        "consigne": "La carte montre ce qu'il reste par mois, et tout le calcul derrière "
                    "« Détails » : n'en recopie pas les chiffres. Dans le texte, en deux ou trois "
                    "phrases simples : ton avis, le bien à retenir et ce qu'il faut encore "
                    "obtenir."}


def _own(rent, **kw):
    return cashflow.rental_cashflow(cashflow.Rental(44500, rent), cashflow.Tax(),
                                    borrowing.LoanTerms(**kw))


def test_texts_are_cut_to_their_length():
    _, block = show({"title": "T" * 90, "subtitle": "S" * 130,
                     "rentals": [{**F2, "label": "L" * 70, "rent_note": "N" * 90}]})
    assert block["title"] == "T" * 80 and block["subtitle"] == "S" * 120
    item = block["items"][0]
    assert item["label"] == "L" * 60 and item["rent_note"] == "N" * 80
    _, block = show({"title": "T", "rentals": [F2_BIS]})
    assert block["items"][0]["rent_note"] == ""


def test_every_figure_given_for_a_property_is_used():
    figures = {"co_ownership_annual": 300, "property_tax_annual": 700, "insurance_annual": 90,
               "management_pct": 7, "maintenance_pct": 2, "vacancy_months": 0.5,
               "unpaid_pct": 1, "furniture_cost": 3000}
    _, block = show({"title": "T", "tax_regime": "lmnp_reel",
                     "rentals": [{**F2_BIS, **figures, "down_payment": 9000}]})
    own = cashflow.rental_cashflow(cashflow.Rental(44500, 440, **figures),
                                   cashflow.Tax("lmnp_reel"), borrowing.LoanTerms(), 9000)
    item = block["items"][0]
    assert (item["monthly"], item["owner_costs_detail"], item["loan"], item["yields"]) == (
        own["monthly"], own["annual"]["owner_costs_detail"], own["loan"], own["yields"])


def test_the_loan_terms_are_the_persons():
    _, block = show({"title": "T", "rate_pct": 2.5, "new_build": True, "rentals": [F2_BIS]})
    assert block["items"][0]["loan"] == _own(440, rate_pct=2.5, new_build=True)["loan"]
    _, block = show({"title": "T", "new_build": False, "rentals": [F2_BIS]})
    assert block["items"][0]["loan"] == _own(440)["loan"]


def test_the_persons_figures_and_terms_are_used():
    _, block = show({"title": "T", "tax_regime": "reel", "tax_bracket_pct": 11, "years": 20,
                     "rate_pct": 3, "rentals": [{**F2_BIS, "monthly_payment": 300,
                                                 "property_tax_annual": 600}]})
    item = block["items"][0]
    assert item["loan"]["monthly_payment"] == 300 and item["loan"]["years"] == 20
    assert item["owner_costs_detail"]["property_tax"] == 600
    # One property: all its warnings are the card's.
    assert item["tax_regime"] == "reel" and item["warnings"] == []
    assert block["warnings"] == [
        "Régime le plus favorable ici : meublé LMNP, régime réel (amortissement du bien), "
        "−11 € par mois après impôt (29 € de plus) ; en meublé, le loyer et le mobilier ne "
        "sont pas ajustés."]


def test_refusals_say_why():
    needed = {"error": "title et rentals sont obligatoires"}
    assert show({"rentals": [F2]}) == (json.dumps(needed, ensure_ascii=False), None)
    assert show({"title": "T", "rentals": {"a": F2}})[1] is None
    unknown = [{**F2, "listing_id": f"z{n}"} for n in range(6)]
    text, block = show({"title": "T", "rentals": unknown})
    assert block is None and json.loads(text)["error"] == (
        "annonces inconnues : z0, z1, z2, z3, z4 — reprends les id renvoyés par "
        "search_cache, ou ne passe pas listing_id")
    text, block = show({"title": "T", "rentals": [{"label": "x", "price": 1000}]})
    assert block is None and "rent_monthly" in text
    text, block = show({"title": "T", "tax_bracket_pct": 12, "rentals": [F2]})
    assert block is None and "chiffres invalides" in text
    _, block = show({"title": "T", "rentals": [{**F2, "label": ""}, 3]})
    assert [i["label"] for i in block["items"]] == ["Bien 1"]


async def run(script, consult=None):
    history = [Message("system", loop.system_prompt()), Message("user", "cash-flow ?")]
    turn = loop.Turn(FakeProvider(script), None, exists, consult=consult)
    events = [e async for e in loop.run(turn, history)]
    return events, history


async def test_one_cashflow_card_per_answer():
    card = {"name": "present_cashflow", "arguments": {"title": "Un", "rentals": [F2]}}
    script = [{"tool_calls": [card]},
              {"tool_calls": [{**card, "arguments": {"title": "Deux", "rentals": [F2_BIS]}}]},
              {"text": "Le premier."}]
    events, history = await run(script)
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["Un"]
    assert [e.data["ok"] for e in events if e.type == "tool_end"] == [True, False]
    assert history[-2].content == json.dumps({"error": loop.SECOND_CASHFLOW}, ensure_ascii=False)


async def test_a_listings_card_leaves_room_for_the_cashflow_card():
    script = [{"tool_calls": [{"name": "present_listings",
                               "arguments": {"title": "Annonces", "listing_ids": ["a1"]}}]},
              {"tool_calls": [{"name": "present_cashflow",
                               "arguments": {"title": "Cash-flow", "rentals": [F2]}}]},
              {"text": "Les deux."}]
    events, _ = await run(script)
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["Annonces", "Cash-flow"]


async def test_a_specialists_card_is_shown_once_and_not_redone():
    shown = loop.LoopEvent("ui_block", show({"title": "Spécialiste", "rentals": [F2]})[1])

    listed = loop.LoopEvent("ui_block", {"type": "listings", "title": "Annonces",
                                         "listing_ids": ["a1"]})
    usage = loop.LoopEvent("usage", {"input_tokens": 1, "output_tokens": 1})

    async def consult(args):
        return json.dumps({"answers": []}), [listed, shown, shown, usage]

    spec = loop.ToolSpec("consult_agents", "", {"type": "object"})
    script = [{"tool_calls": [{"name": "consult_agents", "arguments": {}}]},
              {"tool_calls": [{"name": "present_cashflow",
                               "arguments": {"title": "Général", "rentals": [F2]}}]},
              {"text": "Avis."}]
    events, _ = await run(script, consult=(spec, consult))
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["Annonces", "Spécialiste"]
    assert [e.type for e in events].count("usage") == 1 + 3  # the specialist's, then 3 calls


def test_the_prompts_ask_for_the_card_and_not_a_list():
    assert "present_cashflow" in loop.system_prompt()
    assert "cashflow_shown" in loop.system_prompt(delegate=True)


def test_the_card_takes_the_charges_inside_the_rent_and_a_whole_building():
    """Mulhouse, 3 flats sold together: 300 € + 410 € HC and 625 € CC summed."""
    building = {"label": "Mulhouse, 3 appartements", "price": 165000, "rent_monthly": 1335,
                "rent_charges_monthly": 55, "units": 3,
                "rent_note": "annonce : 300 € + 410 € HC ; F2 estimé 625 € CC"}
    _, block = show({"title": "Cash-flow de l'immeuble", "rentals": [building],
                     "tax_regime": "reel", "tax_bracket_pct": 30})
    own = cashflow.rental_cashflow(
        cashflow.Rental(165000, 1335, rent_charges_monthly=55, units=3),
        cashflow.Tax("reel", 30), borrowing.LoanTerms())
    item = block["items"][0]
    assert item["monthly"] == own["monthly"] and item["monthly"]["rent"] == 1280
    assert item["owner_costs_detail"]["insurance"] == 600
    assert any(a.startswith("Immeuble entier de 3 logements") for a in block["assumptions"])
    assert block["assumptions"][0].startswith("Loyer 1\u202f335 € charges comprises")


def test_the_card_takes_a_house_and_its_works():
    house = {"label": "Maison 4 pièces", "price": 150000, "rent_monthly": 900,
             "property_type": "house", "works_cost": 20000}
    cash = {**house, "label": "Même maison, travaux comptant", "works_financed": False}
    _, block = show({"title": "Maison", "rentals": [house, cash],
                     "tax_regime": "reel", "tax_bracket_pct": 30})
    own = cashflow.rental_cashflow(
        cashflow.Rental(150000, 900, property_type="house", works_cost=20000),
        cashflow.Tax("reel", 30), borrowing.LoanTerms())
    first, second = block["items"]
    assert first["monthly"] == own["monthly"] and first["works"] == own["works"] == {
        "cost": 20000, "financed": True, "tax": "deducted"}
    assert first["owner_costs_detail"]["insurance"] == 250
    assert second["works"]["financed"] is False
    assert second["loan"]["amount"] < first["loan"]["amount"]
    assert any(a.startswith("Maison : pas de copropriété") for a in block["assumptions"])
    # A flat has no works key: the card says nothing of them.
    _, flat = show({"title": "F2", "rentals": [F2_BIS]})
    assert "works" not in flat["items"][0]


def test_the_card_takes_a_building_whose_dwellings_nobody_counted():
    _, block = show({"title": "x", "rentals": [{**F2_BIS, "property_type": "building"}]})
    item, = block["items"]
    assert item["figures"]["units"] is None and item["figures"]["property_type"] == "building"
    assert any("(nombre de logements non donné)" in a for a in block["assumptions"])
    # A type the schema does not know is left out, not an error.
    _, block = show({"title": "x", "rentals": [{**F2_BIS, "property_type": "parking"}]})
    assert block is not None and block["items"][0]["monthly"] == _own(440)["monthly"]


def test_the_card_refuses_charges_larger_than_the_rent():
    text, block = show({"title": "x", "rentals": [{**F2_BIS, "rent_charges_monthly": 500}]})
    assert block is None and "rent_charges_monthly" in text


TAXED = {"label": "Mulhouse, 3 appartements", "price": 165000, "rent_monthly": 1335,
            "rent_charges_monthly": 55, "units": 3}


def test_the_card_estimates_the_taxe_fonciere_of_the_commune(reference):  # noqa: F811
    _, block = show({"title": "Cash-flow de l'immeuble",
                     "rentals": [{**TAXED, "insee": " 68224 ", "surface": 180}]})
    est = property_tax.estimate(insee="68224", surface=180, units=3)
    item = block["items"][0]
    assert item["owner_costs_detail"]["property_tax"] == est["estimate"]["property_tax"]
    own = cashflow.rental_cashflow(
        cashflow.Rental(165000, 1335, rent_charges_monthly=55, units=3), cashflow.Tax(),
        borrowing.LoanTerms(), property_tax_estimate=est)
    assert item["monthly"] == own["monthly"]
    assert item["property_tax_estimate"] == own["property_tax_estimate"]
    assert item["property_tax_estimate"]["commune"] == "Mulhouse"
    line = next(a for a in block["assumptions"] if a.startswith("Taxe foncière"))
    assert line.startswith("Taxe foncière estimée") and "taux Mulhouse 2025" in line


def test_a_given_tax_or_no_commune_asks_nothing(reference, monkeypatch):  # noqa: F811
    monkeypatch.setattr(property_tax, "for_cashflow", lambda *a: pytest.fail("looked up"))
    for rental in ({**TAXED, "insee": "68224", "property_tax_annual": 2000},
                   {**TAXED, "insee": "  "}, {**TAXED, "insee": 68224}, TAXED):
        _, block = show({"title": "x", "rentals": [rental]})
        item = block["items"][0]
        assert item["property_tax_estimate"] is None
        assert item["owner_costs_detail"]["property_tax"] == rental.get(
            "property_tax_annual", 1280)


def test_a_commune_without_reference_keeps_the_month_and_says_why(reference):  # noqa: F811
    _, block = show({"title": "x", "rentals": [{**TAXED, "insee": "99999"}]})
    item = block["items"][0]
    assert item["owner_costs_detail"]["property_tax"] == 1280
    warnings = item["warnings"] + block["warnings"]
    assert ("Taxe foncière non estimée (pas de taxe foncière de référence pour la commune "
            "99999) : un mois de loyer retenu.") in warnings


def test_the_card_offers_the_commune_and_the_surface():
    schema = ui_tools.PRESENT_CASHFLOW.input_schema["properties"]["rentals"]["items"]
    assert schema["properties"]["insee"]["type"] == "string"
    assert schema["properties"]["surface"]["exclusiveMinimum"] == 0
    assert "insee" in ui_tools.PRESENT_CASHFLOW.description


# ------------------------------------------------------------ lots

MULHOUSE = ("Immeuble de rapport 3 appartements\nVendu loué. Au RDC : T2 loué 300 € HC.\n"
            "Au 1er étage : T3 loué 410 € HC + 30 € de charges.\n3 garages loués 50 € chacun.")
BUILDING = {"label": "Mulhouse, 3 appartements", "listing_id": "a1", "price": 165000, "reading": {},
            "lots": [
                {"kind": "logement", "label": "T2", "rent_monthly": 300, "source": "annonce",
                 "quote": "T2 loué 300 € HC"},
                {"kind": "logement", "label": "T3", "rent_monthly": 410, "charges_monthly": 30,
                 "source": "annonce", "quote": "T3 loué 410 € HC + 30 € de charges"},
                {"kind": "logement", "label": "T3 libre", "rent_monthly": 585,
                 "charges_monthly": 40, "source": "estime"},
                {"kind": "garage", "label": "3 garages", "rent_monthly": 150,
                 "source": "utilisateur"}]}


def texts(ids):
    return {i: MULHOUSE for i in ids if i == "a1"}


def show_lots(rentals, **args):
    return ui_tools.handle("present_cashflow", {"title": "Immeuble", "rentals": rentals, **args},
                           exists, texts=texts)


def test_the_card_takes_the_lots_read_in_the_ad():
    text, block = show_lots([BUILDING], tax_regime="reel", tax_bracket_pct=30)
    item = block["items"][0]
    own = cashflow.rental_cashflow(
        cashflow.Rental.from_lots(165000, cashflow.lots_from(BUILDING["lots"])),
        cashflow.Tax("reel", 30), borrowing.LoanTerms())
    assert item["monthly"] == own["monthly"] and item["monthly"]["rent"] == 1445
    assert item["lots"] == own["lots"] and item["lots"][0]["quote"] == "T2 loué 300 € HC"
    assert [lot["source"] for lot in item["lots"]] == ["annonce", "annonce", "estime",
                                                       "utilisateur"]
    assert item["owner_costs_detail"]["insurance"] == 600  # 3 logements: a building
    assert block["assumptions"][0].startswith("Loyers par lot : T2 300 € (annonce)")
    assert "Loyers estimés" in " ".join(block["warnings"])
    assert "lots" not in show({"title": "T", "rentals": [F2_BIS]})[1]["items"][0]


def test_a_lot_the_ad_does_not_back_is_refused_with_why():
    added = {**BUILDING, "lots": [{"kind": "logement", "rent_monthly": 1335,
                                   "source": "annonce", "quote": "T2 loué 300 € HC"}]}
    text, block = show_lots([added])
    assert block is None and json.loads(text)["error"].startswith(
        "bien 1, lot 1 (logement) : aucun montant de « T2 loué 300 € HC » ne fait 1\u202f335 €")
    invented = {**BUILDING, "lots": [{"kind": "garage", "rent_monthly": 150,
                                      "source": "annonce", "quote": "3 garages loués 150 €"}]}
    assert "ne figure pas dans l'annonce" in show_lots([invented])[0]
    unsourced = {**BUILDING, "listing_id": None}
    assert "source « annonce » sans listing_id" in show_lots([unsourced])[0]
    text, block = show_lots([{**BUILDING, "listing_id": "a2"}])  # in the cache, no text
    assert block is None and "annonce a2 introuvable dans le cache" in text


def test_a_house_let_by_lots_keeps_its_type_and_the_figures_given():
    house = {"label": "Maison et son garage", "price": 150000, "property_type": "house",
             "insurance_annual": 300, "works_cost": 20000,
             "lots": [{"kind": "logement", "rent_monthly": 900, "source": "estime"},
                      {"kind": "garage", "rent_monthly": 60, "source": "utilisateur"}]}
    _, block = show_lots([house], tax_regime="reel", tax_bracket_pct=30)
    own = cashflow.rental_cashflow(
        cashflow.Rental.from_lots(150000, cashflow.lots_from(house["lots"]),
                                  insurance_annual=300, works_cost=20000,
                                  property_type="house"),
        cashflow.Tax("reel", 30), borrowing.LoanTerms())
    item, = block["items"]
    assert item["monthly"] == own["monthly"] and item["works"] == own["works"]
    assert item["owner_costs_detail"]["insurance"] == 300
    assert any(a.startswith("Maison : pas de copropriété") for a in block["assumptions"])


@pytest.mark.parametrize("rental", [{**BUILDING, "rent_monthly": 1445},
                                    {**F2_BIS, "rent_monthly": None},
                                    {**BUILDING, "price": None}])
def test_a_price_and_a_rent_or_lots_are_needed(rental):
    text, block = show_lots([rental])
    assert block is None and json.loads(text)["error"] == (
        "chiffres invalides : bien 1 : price, et rent_monthly ou lots (l'un des deux) sont "
        "obligatoires")


def test_lots_or_a_rent_and_valid_lots():
    text, block = show_lots([{**BUILDING, "rent_monthly": 1445}])
    assert block is None and "rent_monthly ou lots (l'un des deux)" in text
    text, block = show_lots([{**BUILDING, "lots": [{"kind": "logement", "source": "estime"}]}])
    assert block is None and json.loads(text)["error"].startswith(
        "chiffres invalides : bien 1, lot 1 : rent_monthly (hors charges) est obligatoire")


def test_the_cached_texts_are_read_once_and_a_broken_cache_reads_as_none(monkeypatch):
    from arpent.tools import cache_search
    monkeypatch.setattr(cache_search, "texts", lambda ids: dict.fromkeys(ids, MULHOUSE))
    assert ui_tools._cached_texts(["a1"]) == {"a1": MULHOUSE}

    def broken(ids):
        raise RuntimeError("no listings.db")

    monkeypatch.setattr(cache_search, "texts", broken)
    assert ui_tools._cached_texts(["a1"]) == {}
    # The default lookup is the cache's: with it gone, an ad lot is not checked.
    text, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": [BUILDING]},
                                  exists)
    assert block is None and "introuvable dans le cache" in text


def test_the_card_estimates_the_tax_of_a_building_let_by_lots(reference):  # noqa: F811
    _, block = show_lots([{**BUILDING, "insee": "68224"}])
    item = block["items"][0]
    # No `units`: the three dwellings of the lots; the garage is no dwelling.
    est = property_tax.estimate(insee="68224", units=3)
    assert item["owner_costs_detail"]["property_tax"] == est["estimate"]["property_tax"]
    assert item["property_tax_estimate"]["commune"] == "Mulhouse" and len(item["lots"]) == 4
    _, block = show_lots([{**BUILDING, "insee": "68224", "surface": 180}])
    sized = property_tax.estimate(insee="68224", surface=180, units=3)["estimate"]
    assert block["items"][0]["owner_costs_detail"]["property_tax"] == sized["property_tax"]
    assert block["items"][0]["property_tax_estimate"]["high"] == sized["property_tax_high"]


def test_the_card_estimates_the_tax_of_a_house(reference):  # noqa: F811
    house = {"label": "Maison", "price": 200000, "rent_monthly": 1100,
             "property_type": "house", "insee": "68224", "surface": 110, "works_cost": 30000}
    _, block = show({"title": "Maison", "rentals": [house]})
    item = block["items"][0]
    est = property_tax.estimate(insee="68224", surface=110)["estimate"]
    assert item["owner_costs_detail"]["property_tax"] == est["property_tax"]
    assert item["works"]["cost"] == 30000
    assert any(a.startswith("Maison : pas de copropriété") for a in block["assumptions"])


# ------------------------------------------------------------ changed on the card

def test_the_card_keeps_the_models_figures_to_be_changed():
    _, block = show({"title": "T", "tax_regime": "reel", "years": 20, "new_build": False,
                     "rentals": [{**F2, "units": 2, "vacancy_months": "x"}]})
    item = block["items"][0]
    assert block["terms"] == {"tax_regime": "reel", "years": 20, "new_build": False}
    assert item["inputs"] == {"price": 44500, "rent_monthly": 460, "units": 2}
    own = ui_tools.calculate({**block["terms"], **item["inputs"]})
    assert item["figures"] == own["figures"] and item["figures"]["years"] == 20
    assert item["figures"]["vacancy_months"] == 1.0  # the default the sums ran on
    assert "edited" not in item and "changes" not in item


def test_each_change_is_said_against_the_models_figure():
    theirs = {"price": 44500, "rent_monthly": 460, "monthly_payment": 300, "units": 2}
    mine = {"price": 40000, "rent_monthly": 460, "down_payment": 5000, "new_build": True,
            "rate_pct": 3.25}
    theirs_out, mine_out = ui_tools.calculate(theirs), ui_tools.calculate(mine)
    before, after = theirs_out["figures"], mine_out["figures"]
    assert ui_tools._changes(mine, mine_out, theirs, theirs_out) == [
        "prix 40\u202f000 € (au lieu de 44\u202f500 €)",
        "logements par défaut, 1 (au lieu de 2)",
        "apport 5\u202f000 €",  # the model's loan came from its payment: no apport to compare
        f"mensualité par défaut, {after['monthly_payment']} €/mois (au lieu de 300 €/mois)",
        f"taux 3,25 % (au lieu de {str(before['rate_pct']).replace('.', ',')} % par défaut)",
        "logement neuf oui (au lieu de non par défaut)",
    ]
    assert ui_tools._changes(theirs, theirs_out, theirs, theirs_out) == []


def test_a_refusal_names_the_figures_in_french():
    assert ui_tools.readable("bien 2 : price et rent_monthly sont obligatoires") == \
        "bien 2 : prix et loyer sont obligatoires"
    assert ui_tools.readable("unpaid_pct entre 0 et 50 %") == "impayés entre 0 et 50 %"


def test_the_recap_marks_the_persons_figures():
    _, block = show({"title": "T", "rentals": [F2_BIS]})
    edited = ui_tools.edit_cashflow(block, 0, {"price": 44500, "rent_monthly": 500})
    line = ui_tools.recap([edited])
    assert line.endswith("\n    modifié par l'utilisateur sur la carte (ses chiffres font foi, "
                         "ceux ci-dessus en sont recalculés) : loyer 500 €/mois (au lieu de "
                         "440 €/mois)]")
    assert "loyer 500 €/mois ;" in line
    assert "modifié" not in ui_tools.recap([block])


def test_the_card_keeps_every_figure_the_model_gave():
    house = {"label": "Maison", "price": 200000, "rent_monthly": 1100, "property_type": "house",
             "works_cost": 30000, "works_financed": False, "insee": " 68224 ", "surface": 110}
    _, block = show({"title": "T", "rentals": [house]})
    assert block["items"][0]["inputs"] == {
        "price": 200000, "rent_monthly": 1100, "works_cost": 30000, "surface": 110,
        "property_type": "house", "works_financed": False, "insee": "68224"}
    # What the calculator would not take is not kept either.
    _, block = show({"title": "T", "rentals": [{**F2_BIS, "property_type": "castle",
                                                "works_financed": "no", "insee": " "}]})
    assert block["items"][0]["inputs"] == {"price": 44500, "rent_monthly": 440}
    _, block = show_lots([BUILDING])
    assert block["items"][0]["inputs"] == {"price": 165000, "lots": BUILDING["lots"]}


def test_the_figures_of_a_property_let_by_lots():
    out = ui_tools.calculate({"price": 165000, "lots": BUILDING["lots"], "works_cost": 9000,
                              "works_financed": False, "insee": " 68224", "surface": 180})
    f = out["figures"]
    assert f["lots"] == out["lots"] and f["rent_monthly"] == 1445 + 70
    assert (f["rent_charges_monthly"], f["units"], f["property_type"]) == (70, 3, "building")
    assert (f["works_cost"], f["works_financed"]) == (9000, False)
    assert (f["insee"], f["surface"]) == ("68224", 180)
    f = ui_tools.calculate({"price": 1000, "rent_monthly": 10, "insee": 68224})["figures"]
    assert (f["insee"], f["surface"], f["lots"], f["works_financed"]) == (None, None, None, True)


def test_a_card_edited_asks_no_ad_again(monkeypatch):
    _, block = show_lots([BUILDING])
    monkeypatch.setattr(ui_tools, "_cached_texts", lambda ids: pytest.fail("ad read again"))
    mine = {"price": 160000, "lots": [{k: v for k, v in lot.items() if k not in ("source", "quote")}
                                      for lot in BUILDING["lots"]]}
    item = ui_tools.edit_cashflow(block, 0, mine)["items"][0]
    assert [lot["source"] for lot in item["lots"]] == ["annonce", "annonce", "estime",
                                                       "utilisateur"]
    assert item["changes"] == ["prix 160\u202f000 € (au lieu de 165\u202f000 €)"]


def test_only_as_many_lots_as_the_card_had_keep_their_source():
    garage = {"kind": "garage", "rent_monthly": 50, "source": "annonce", "quote": "50 €"}
    checked = cashflow.lots_from([garage, garage])
    mine = cashflow.lots_from([{**garage, "source": "utilisateur", "quote": None}] * 3)
    assert [lot.source for lot in ui_tools._own_lots(mine, checked)] == [
        "annonce", "annonce", "utilisateur"]
    renamed = cashflow.lots_from([{**garage, "label": "box", "source": "utilisateur"}])
    assert ui_tools._own_lots(renamed, checked) == renamed


def test_a_changed_estimate_and_lots_are_said_for_what_they_were(reference):  # noqa: F811
    _, block = show({"title": "T", "rentals": [{**TAXED, "insee": "68224", "surface": 180}]})
    item = block["items"][0]
    tax = item["owner_costs_detail"]["property_tax"]
    mine = {**item["inputs"], "property_tax_annual": 900}
    edited = ui_tools.edit_cashflow(block, 0, mine)["items"][0]
    assert edited["changes"] == [
        f"taxe foncière 900 €/an (au lieu de {cashflow._eur(tax).removesuffix(' €')} €/an "
        "estimée)"]
    assert edited["property_tax_estimate"] is None
    # The rent changed, the commune kept: still the commune's estimate.
    edited = ui_tools.edit_cashflow(block, 0, {**item["inputs"], "rent_monthly": 1400})
    assert edited["items"][0]["owner_costs_detail"]["property_tax"] == tax
    assert edited["items"][0]["property_tax_estimate"] == item["property_tax_estimate"]
    edited = ui_tools.edit_cashflow(block, 0, {k: v for k, v in item["inputs"].items()
                                              if k not in ("insee", "surface")})
    assert edited["items"][0]["changes"] == ["sans surface (au lieu de 180 m²)",
                                             "sans commune (code INSEE) (au lieu de 68224)"]


def test_each_merged_figure_is_said_when_changed():
    theirs = {"price": 165000, "lots": BUILDING["lots"]}
    mine = {"price": 165000, "rent_monthly": 1500, "units": 4, "property_type": "building",
            "works_cost": 10000, "works_financed": False}
    theirs_out, mine_out = ui_tools.calculate(theirs), ui_tools.calculate(mine)
    assert ui_tools._changes(mine, mine_out, theirs, theirs_out) == [
        "loyer 1\u202f500 €/mois (au lieu de 1\u202f515 €/mois des lots)",
        "loyers par lot aucun (au lieu de T2 300 €/mois, T3 410 €/mois + 30 €/mois de charges, "
        "T3 libre 585 €/mois + 40 €/mois de charges, 3 garages 150 €/mois)",
        "logements 4 (au lieu de 3 des lots)",
        "travaux 10\u202f000 € (au lieu de 0 € par défaut)",
        "travaux financés par le prêt non (au lieu de oui par défaut)"]
    # From a rent to lots: the rent, the charges and the units are the lots' line.
    assert ui_tools._changes(theirs, theirs_out, mine, mine_out) == [
        "loyers par lot T2 300 €/mois, T3 410 €/mois + 30 €/mois de charges, T3 libre "
        "585 €/mois + 40 €/mois de charges, 3 garages 150 €/mois (au lieu de aucun)",
        # The lots make a building again: the type left out is no change.
        "travaux par défaut, 0 € (au lieu de 10\u202f000 €)",
        "travaux financés par le prêt par défaut, oui (au lieu de non)"]
    house = {"price": 165000, "rent_monthly": 1500, "property_type": "house"}
    assert ui_tools._changes(house, ui_tools.calculate(house), mine, mine_out)[:2] == [
        "logements par défaut, 1 (au lieu de 4)",
        "type de bien maison (au lieu de immeuble)"]


def test_the_merged_figures_are_written_in_french():
    assert ui_tools._figure("property_type", "house") == "maison"
    assert ui_tools._figure("property_type", "castle") == "castle"
    assert ui_tools._figure("insee", "68224") == "68224"
    assert ui_tools._figure("surface", 180.5) == "180,5 m²"
    assert ui_tools.readable("lots : une liste d'au moins un lot") == \
        "loyers par lot : une liste d'au moins un lot"


def test_a_card_is_changed_property_by_property_and_keeps_the_others_changes():
    _, block = show({"title": "T", "subtitle": "S", "rentals": [F2, F2_BIS]})
    block = ui_tools.edit_cashflow(block, 1, {"price": 44500, "rent_monthly": 500})
    block = ui_tools.edit_cashflow(block, 0, {"price": 40000, "rent_monthly": 460})
    first, second = block["items"]
    assert first["changes"] == ["prix 40\u202f000 € (au lieu de 44\u202f500 €)"]
    assert second["changes"] == ["loyer 500 €/mois (au lieu de 440 €/mois)"]
    assert (block["title"], block["subtitle"]) == ("T", "S")


def test_a_card_without_title_or_terms_is_still_changed():
    _, block = show({"title": "T", "rentals": [F2_BIS]})
    for key in ("title", "subtitle", "terms"):
        del block[key]
    edited = ui_tools.edit_cashflow(block, 0, {"price": 44500, "rent_monthly": 500})
    assert (edited["title"], edited["subtitle"], edited["terms"]) == ("", "", {})


def test_only_a_property_of_a_cashflow_card_is_changed():
    _, block = show({"title": "T", "rentals": [F2_BIS]})
    figures = {"price": 44500, "rent_monthly": 500}
    for wrong, n in (({**block, "type": "chart"}, 0), (block, 1), (block, -1)):
        with pytest.raises(LookupError) as e:
            ui_tools.edit_cashflow(wrong, n, figures)
        assert str(e.value) == "bien introuvable sur cette carte"
    del block["items"][0]["inputs"]
    with pytest.raises(ui_tools.NotEditable) as old:
        ui_tools.edit_cashflow(block, 0, figures)
    assert str(old.value) == ("carte calculée avant que ses chiffres soient gardés : "
                              "demandez-la de nouveau à l'assistant")


def test_a_refusal_names_the_property():
    text, _ = show({"title": "T", "rentals": [F2, {**F2_BIS, "price": None}]})
    assert json.loads(text)["error"].startswith("chiffres invalides : bien 2 : price")
    _, block = show({"title": "T", "rentals": [F2, F2_BIS]})
    with pytest.raises(ValueError, match=r"^bien 2, lot 1 : rent_monthly"):
        ui_tools.edit_cashflow(block, 1, {"price": 1, "lots": [{"kind": "garage"}]})


def test_a_figure_resent_as_the_model_gave_it_is_no_change():
    # The model's 150,4 € runs as 150 €: sent back as it was, it is not the person's.
    _, block = show({"title": "T", "rentals": [{**F2_BIS, "insurance_annual": 150.4}]})
    inputs = block["items"][0]["inputs"]
    assert ui_tools.edit_cashflow(block, 0, dict(inputs)) == block


def test_a_tax_cleared_back_to_the_communes_estimate_is_said_so(reference):  # noqa: F811
    _, block = show({"title": "T", "rentals": [{**TAXED, "insee": "68224",
                                                "property_tax_annual": 900}]})
    mine = {k: v for k, v in block["items"][0]["inputs"].items() if k != "property_tax_annual"}
    item = ui_tools.edit_cashflow(block, 0, mine)["items"][0]
    tax = item["owner_costs_detail"]["property_tax"]
    assert item["changes"] == [f"taxe foncière estimée, {cashflow._eur(tax).removesuffix(' €')} "
                               "€/an (au lieu de 900 €/an)"]


def test_the_figures_compare_to_the_cent():
    assert ui_tools._same(1.0, 1.004) and ui_tools._same(1, 1.004)
    assert not ui_tools._same(0.0, 0.005)
    assert ui_tools._same(True, True) and not ui_tools._same(True, False)
    assert ui_tools._figure("tax_regime", "x") == "x"
    assert ui_tools.calculate({"price": 1000, "rent_monthly": 10})["figures"][
        "rent_charges_monthly"] == 0


def test_a_lot_is_the_cards_to_the_cent():
    def lot(rent, charges=0.0):
        return cashflow.Lot("garage", rent, "annonce", charges, quote="50 €")

    mine = (cashflow.Lot("garage", 50, "utilisateur", 5),)
    for checked, kept in ((lot(50.004, 5.004), True), (lot(50.4, 5), False),
                          (lot(50, 5.4), False)):
        own, = ui_tools._own_lots(mine, (checked,))
        assert (own.source == "annonce") is kept


def test_the_persons_lots_never_carry_a_quote():
    out = ui_tools.calculate({"price": 1000, "lots": [
        {"kind": "garage", "rent_monthly": 50, "source": "annonce", "quote": "50 €"}]},
        checked=())
    assert [(lot["source"], lot["quote"]) for lot in out["lots"]] == [("utilisateur", None)]


def test_the_recap_lists_every_change():
    _, block = show({"title": "T", "rentals": [F2_BIS]})
    edited = ui_tools.edit_cashflow(block, 0, {"price": 40000, "rent_monthly": 500})
    assert ui_tools.recap([edited]).endswith(
        ": prix 40\u202f000 € (au lieu de 44\u202f500 €) ; loyer 500 €/mois (au lieu de "
        "440 €/mois)]")


# ------------------------------------------------------------------ held to the ad

# The figures the model sent for the building of Frévent, four flats at the
# commune's rent; its ad says one flat, one shop, 2 200 € of tax, a roof.
FREVENT = {"label": "Immeuble 220 m²", "listing_id": "a1", "price": 130000,
           "rent_monthly": 1806, "down_payment": 13600, "furnished": False,
           "rent_note": "Estimation Carte des loyers 2025, CC, non meublé"}
FREVENT_LOTS = [{"kind": "logement", "label": "Appartement", "rent_monthly": 700,
                 "source": "estime"},
                {"kind": "local", "label": "Local", "rent_monthly": 450, "source": "estime"}]


def plain(checks):
    """The checks, their non-breaking spaces read as spaces."""
    return [c.replace("\u00a0", " ") for c in checks]


def show_ad(rental, ad=None):
    from tests.test_listing_facts import FREVENT as SAID
    # Without a reading of its own, the model found nothing: the site's patterns stand.
    return ui_tools.handle("present_cashflow", {"title": "T", "rentals": [{"reading": {}, **rental}],
                                                "rate_pct": 3.45},
                           exists, texts=lambda ids: {"a1": ad or SAID})


def test_dwellings_the_ad_does_not_sell_are_refused():
    text, block = show_ad({**FREVENT, "units": 4})
    assert block is None and json.loads(text)["error"].startswith(
        "bien 1, units 4 : l'annonce vend 1 logement et 1 local commercial (« ")


def test_the_card_says_what_the_sums_leave_out():
    rental = {k: v for k, v in FREVENT.items() if k not in ("rent_monthly", "rent_note")}
    text, block = show_ad({**rental, "lots": FREVENT_LOTS})
    item, = block["items"]
    roof = ("Travaux annoncés, pas comptés ici : toiture (« Toiture à prévoir. »). Aucun montant "
            "donné : devis à demander.")
    assert plain(item["checks"]) == [roof]
    assert plain(json.loads(text)["biens"][0]["alertes"])[0] == roof
    assert item["owner_costs_detail"]["property_tax"] == 2200
    assert item["figures"]["units"] == 1 and item["figures"]["property_type"] == "building"
    line, = plain([ui_tools._cashflow_line(item)])
    assert " ; à vérifier : Travaux annoncés, pas comptés ici : toiture" in line
    # The works given: nothing is left out. A property without an ad: nothing to say.
    _, block = show_ad({**rental, "lots": FREVENT_LOTS, "works_cost": 15000})
    assert "checks" not in block["items"][0]
    assert "à vérifier" not in ui_tools._cashflow_line(block["items"][0])
    _, block = show({"title": "x", "rentals": [F2_BIS]})
    assert "checks" not in block["items"][0] and "ad" not in block["items"][0]


def test_the_card_says_what_to_check_in_a_few_words():
    rental = {k: v for k, v in FREVENT.items() if k not in ("rent_monthly", "rent_note")}
    _, block = show_ad({**rental, "lots": FREVENT_LOTS})
    assert block["items"][0]["to_check"] == ["devis de toiture", "loyers estimés"]
    # The works given, the rents the person's own: nothing left to check.
    mine = {k: v for k, v in block["items"][0]["figures"].items()
            if v is not None and k not in ("rent_monthly", "rent_charges_monthly")}
    theirs = [{**lot, "source": "utilisateur", "rent_monthly": 500} for lot in FREVENT_LOTS]
    done, = ui_tools.edit_cashflow(block, 0, {**mine, "lots": theirs, "works_cost": 9000})["items"]
    assert "to_check" not in done
    # One estimated lot is enough; one read in the ad or given is not one.
    _, block = show_ad({**rental, "lots": [theirs[0], FREVENT_LOTS[1]], "works_cost": 9000})
    assert block["items"][0]["to_check"] == ["loyers estimés"]


def test_an_estimated_rent_is_to_check_until_the_person_gives_theirs():
    _, block = show_ad({**FREVENT, "works_cost": 9000, "property_type": "building"},
                       "Immeuble de 2 appartements")
    before, = block["items"]
    assert before["to_check"] == ["charges du loyer", "loyer estimé"]
    mine = {k: v for k, v in before["figures"].items() if v is not None}
    after, = ui_tools.edit_cashflow(block, 0, {**mine, "rent_monthly": 1100})["items"]
    assert "to_check" not in after
    _, block = show({"title": "x", "rentals": [{**F2_BIS, "rent_note": "bail en cours"}]})
    assert "to_check" not in block["items"][0]


def test_the_same_words_are_said_once():
    points = [("devis de toiture", "a"), ("taxe foncière", "b"), ("devis de toiture", "c")]
    assert ui_tools._to_check(points, [], "") == ["devis de toiture", "taxe foncière"]


def test_a_count_the_ad_does_not_give_and_a_rent_with_its_charges_are_said():
    vague = "Bel immeuble de rapport"
    text, block = show_ad({**FREVENT, "units": 4}, vague)
    assert block is None and json.loads(text)["error"].startswith(
        "bien 1, units 4 : rien ne le prouve dans l'annonce.")
    _, block = show_ad({**FREVENT, "property_type": "building"}, vague)
    item, = block["items"]
    whole = ("Loyer charges comprises, montant des charges inconnu : compté en entier, le "
             "cash-flow est surestimé d'autant.")
    assert plain(item["checks"]) == [
        "Nombre de logements inconnu : l'assurance et les loyers en dépendent, à demander.", whole]
    assert item["tax_regime"] == "reel"  # above the micro ceiling
    # The person may say 4: theirs, and still not the ad's.
    mine = {k: v for k, v in item["figures"].items() if v is not None}
    item, = ui_tools.edit_cashflow(block, 0, {**mine, "units": 4})["items"]
    assert plain(item["checks"]) == [
        "4 logements comptés : l'annonce ne donne pas clairement leur nombre, à confirmer.", whole]


def test_the_card_changed_by_the_person_still_knows_its_ad():
    """Computed again without the ad, whose facts the card kept."""
    _, block = show_ad({**FREVENT, "property_type": "building"})
    before, = block["items"]
    assert before["figures"]["units"] == 1 and len(before["checks"]) == 3
    mine = {k: v for k, v in before["figures"].items() if v is not None}
    same = ui_tools.edit_cashflow(json.loads(json.dumps(block)), 0, mine)["items"][0]
    assert same["checks"] == before["checks"] and "changes" not in same
    after = ui_tools.edit_cashflow(block, 0, {**mine, "rent_monthly": 1100, "works_cost": 9000})
    item, = after["items"]
    assert item["checks"] == [before["checks"][1]]  # the shop; the note was the other rent's
    # Its taxe foncière emptied: the ad's again, not the commune's.
    del mine["property_tax_annual"]
    emptied = ui_tools.edit_cashflow(block, 0, {**mine, "rent_monthly": 1100})["items"][0]
    assert emptied["owner_costs_detail"]["property_tax"] == 2200


def test_a_tax_the_person_gives_is_said_against_the_one_of_the_ad():
    _, block = show_ad({**FREVENT, "property_type": "building"})
    mine = {k: v for k, v in block["items"][0]["figures"].items() if v is not None}
    item, = ui_tools.edit_cashflow(block, 0, {**mine, "property_tax_annual": 900})["items"]
    assert item["changes"] == ["taxe foncière 900 €/an (au lieu de 2\u202f200 €/an de l'annonce)"]
    assert any(c.startswith("Taxe foncière 900 € retenue, l'annonce donne 2\u202f200 €")
               for c in plain(item["checks"]))


def test_a_card_says_that_its_ad_was_read_in_part():
    asked = []

    def cut(ids):
        asked.append(ids)
        return {"a1"}

    rentals = [{**FREVENT, "property_type": "building", "reading": {}},
               {**F2_BIS, "listing_id": "a2", "reading": {}}, F2_BIS]
    text, block = ui_tools.handle("present_cashflow", {"title": "T", "rentals": rentals}, exists,
                                  texts=lambda ids: dict.fromkeys(ids, "Bel immeuble"), cut=cut)
    part, whole, no_ad = block["items"]
    assert part["to_check"] == ["texte complet de l'annonce", "nombre de logements", "charges du loyer",
                                "loyer estimé"]
    assert asked == [["a1", "a2"]]
    assert json.loads(text)["biens"][0]["alertes"][0].startswith("Texte de l'annonce peut-être coupé")
    assert "partial" not in whole["ad"] and "ad" not in no_ad
    # Still so once the person changes a figure: the ad is not read again.
    mine = {k: v for k, v in part["figures"].items() if v is not None}
    edited, *_ = ui_tools.edit_cashflow(block, 0, {**mine, "rent_monthly": 1100})["items"]
    assert edited["to_check"][0] == "texte complet de l'annonce"


def test_a_card_without_its_cache_still_computes(monkeypatch):
    from arpent.tools import cache_search

    def gone(ids):
        raise OSError("listings.db")

    monkeypatch.setattr(cache_search, "cut_short", gone)
    assert ui_tools._cached_cut(["a1"]) == set()
    monkeypatch.setattr(cache_search, "cut_short", lambda ids: set(ids))
    assert ui_tools._cached_cut(["a1"]) == {"a1"}
