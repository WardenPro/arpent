"""The cash-flow card (`ui_tools.present_cashflow`): the site does the sums, the
model only passes the figures; one card per answer, a specialist's included."""
from __future__ import annotations

import json

from arpent.assistant import loop, ui_tools
from arpent.assistant.providers import Message
from arpent.assistant.providers.fake import FakeProvider
from arpent.tools import borrowing, cashflow

F2 = {"label": "F2 rue Danseuse", "listing_id": "a1", "price": 44500, "rent_monthly": 460,
      "rent_note": "annonce : 460 € CC"}
F2_BIS = {"label": "F2 Langevin", "price": 44500, "rent_monthly": 440}


def exists(ids):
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
    assert first["warnings"] == []
    answer = json.loads(text)
    assert [b["bien"] for b in answer["biens"]] == ["F2 rue Danseuse", "F2 Langevin"]
    assert answer["biens"][0]["resume"] == own["summary"]
    assert "ne les répète pas" in answer["consigne"]


def test_the_persons_figures_and_terms_are_used():
    _, block = show({"title": "T", "tax_regime": "reel", "tax_bracket_pct": 11, "years": 20,
                     "rate_pct": 3, "rentals": [{**F2_BIS, "monthly_payment": 300,
                                                 "property_tax_annual": 600}]})
    item = block["items"][0]
    assert item["loan"]["monthly_payment"] == 300 and item["loan"]["years"] == 20
    assert item["owner_costs_detail"]["property_tax"] == 600
    assert item["tax_regime"] == "reel" and block["warnings"] == []


def test_refusals_say_why():
    assert show({"rentals": [F2]})[1] is None
    assert show({"title": "T", "rentals": "x"})[1] is None
    text, block = show({"title": "T", "rentals": [{**F2, "listing_id": "zz"}]})
    assert block is None and "zz" in text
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
    assert "déjà affiché" in json.loads(history[-2].content)["error"]


async def test_a_specialists_card_is_shown_once_and_not_redone():
    shown = loop.LoopEvent("ui_block", show({"title": "Spécialiste", "rentals": [F2]})[1])

    async def consult(args):
        return json.dumps({"answers": []}), [shown, shown]

    spec = loop.ToolSpec("consult_agents", "", {"type": "object"})
    script = [{"tool_calls": [{"name": "consult_agents", "arguments": {}}]},
              {"tool_calls": [{"name": "present_cashflow",
                               "arguments": {"title": "Général", "rentals": [F2]}}]},
              {"text": "Avis."}]
    events, _ = await run(script, consult=(spec, consult))
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["Spécialiste"]


def test_the_prompts_ask_for_the_card_and_not_a_list():
    assert "present_cashflow" in loop.system_prompt()
    assert "cashflow_shown" in loop.system_prompt(delegate=True)
