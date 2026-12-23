"""The cash-flow card, changed by the person: `POST /api/v1/cashflow` computes,
`PUT|DELETE …/blocks/{index}/items/{item}` keeps the person's figures in the
stored card, and the model reads them at the next turn, marked as theirs."""
from __future__ import annotations

import json
import typing

from fastapi.testclient import TestClient

from arpent.api import main, schemas
from arpent.appdb import db
from arpent.appdb.models import Chat, ChatMessage
from arpent.assistant import compact, service, ui_tools
from arpent.tools import borrowing, cashflow

from .test_api_chats import login

F2 = {"label": "F2 rue Danseuse", "listing_id": "a1", "price": 44500, "rent_monthly": 460,
      "rent_note": "annonce : 460 € CC"}
F2_BIS = {"label": "F2 Langevin", "price": 44500, "rent_monthly": 440}


def _card(**args):
    _, block = ui_tools.present_cashflow({"title": "Cash-flow des F2", "rentals": [F2, F2_BIS],
                                          **args}, lambda ids: set(ids))
    return block


def _chat_with(blocks, email="a@x.fr"):
    """A conversation whose answer shows `blocks`; (client, chat id, message id)."""
    c = login(main.create_app(), email)
    chat_id = c.post("/api/v1/chats", json={}).json()["id"]
    with db.session() as s:
        s.add(ChatMessage(chat_id=chat_id, role="user", content="cash-flow ?"))
        row = ChatMessage(chat_id=chat_id, role="assistant", content="Le premier.",
                          meta=json.dumps({"tools": [], "blocks": blocks}, ensure_ascii=False))
        s.add(row)
        s.commit()
        return c, chat_id, row.id


def _url(chat_id, message_id, index=0, item=0):
    return f"/api/v1/chats/{chat_id}/messages/{message_id}/blocks/{index}/items/{item}"


def _stored(message_id):
    with db.session() as s:
        return json.loads(s.get(ChatMessage, message_id).meta)["blocks"]


def test_the_api_computes_like_the_tool():
    c = login(main.create_app(), "a@x.fr")
    r = c.post("/api/v1/cashflow", json={"price": 165000, "rent_monthly": 1335,
                                         "rent_charges_monthly": 55, "units": 3,
                                         "tax_regime": "reel", "years": 20})
    assert r.status_code == 200
    own = cashflow.rental_cashflow(
        cashflow.Rental(165000, 1335, rent_charges_monthly=55, units=3),
        cashflow.Tax("reel"), borrowing.LoanTerms(20))
    body = r.json()
    assert body["monthly"] == own["monthly"] and body["regimes"] == own["regimes"]
    assert body["assumptions"] == own["assumptions"]
    assert body["figures"] == {**own["figures"], "price": 165000, "rent_monthly": 1335,
                               "rent_charges_monthly": 55, "units": 3, "furniture_cost": 0,
                               "lots": None, "property_type": "building", "surface": None,
                               "insee": None, "works_cost": 0, "works_financed": True,
                               "monthly_payment": own["loan"]["monthly_payment"],
                               "tax_regime": "reel", "years": 20,
                               "rate_pct": own["loan"]["rate_pct"], "new_build": False}


def test_the_api_says_in_french_which_figure_it_refuses():
    c = login(main.create_app(), "a@x.fr")
    r = c.post("/api/v1/cashflow", json={"price": 44500, "rent_monthly": 460,
                                         "rent_charges_monthly": 500})
    assert r.status_code == 400
    assert r.json()["detail"] == ("charges comprises dans le loyer : les charges comprises "
                                  "dans le loyer, entre 0 et le loyer")
    r = c.post("/api/v1/cashflow", json={"price": 44500, "rent_monthly": 460,
                                         "vacancy_months": 13})
    assert (r.status_code, r.json()["detail"]) == (400, "vacance entre 0 et 12")
    assert c.post("/api/v1/cashflow", json={"price": 1, "rent_monthly": 1, "loyer": 2}
                  ).status_code == 422
    assert c.post("/api/v1/cashflow", json={"rent_monthly": 1}).status_code == 422
    # A rent or lots, one of the two: the calculator's refusal, in French.
    r = c.post("/api/v1/cashflow", json={"price": 1})
    assert (r.status_code, r.json()["detail"]) == (
        400, "bien 1 : prix, et loyer ou loyers par lot (l'un des deux) sont obligatoires")


def test_the_routes_need_a_session():
    anonymous = TestClient(main.create_app(), base_url="https://testserver")
    assert anonymous.post("/api/v1/cashflow",
                          json={"price": 1, "rent_monthly": 1}).status_code == 401
    _, chat_id, message_id = _chat_with([_card()])
    assert anonymous.put(_url(chat_id, message_id),
                         json={"price": 1, "rent_monthly": 1}).status_code == 401


def test_a_figure_changed_on_the_card_is_kept_and_read_by_the_model():
    block = _card()
    c, chat_id, message_id = _chat_with([block])
    r = c.put(_url(chat_id, message_id, item=0),
              json={"price": 44500, "rent_monthly": 460, "property_tax_annual": 1200})
    assert r.status_code == 200
    card = r.json()
    first, second = card["items"]
    own = ui_tools.calculate({"price": 44500, "rent_monthly": 460, "property_tax_annual": 1200})
    assert first["monthly"] == own["monthly"] and first["regimes"] == own["regimes"]
    assert first["edited"] == {"price": 44500, "rent_monthly": 460, "property_tax_annual": 1200}
    assert first["changes"] == ["taxe foncière 1\u202f200 €/an (au lieu de 460 €/an par défaut)"]
    assert first["inputs"] == block["items"][0]["inputs"]  # the model's, kept
    assert second == block["items"][1]  # the other property is untouched
    assert first["label"] == "F2 rue Danseuse" and first["rent_note"] == "annonce : 460 € CC"
    assert _stored(message_id) == [card]
    # The page draws it again on reload…
    shown = c.get(f"/api/v1/chats/{chat_id}").json()["messages"][1]["blocks"]
    assert shown == [card]
    # …and the model reads the person's figures, said to be theirs.
    with db.session() as s:
        msgs, _ = compact.compact(service.history(s, s.get(Chat, chat_id)))
    answer = msgs[-1].content
    m = first["monthly"]
    assert f"cash-flow {m['cashflow_after_tax']} €/mois après impôt" in answer
    assert ("\n    modifié par l'utilisateur sur la carte (ses chiffres font foi, ceux "
            "ci-dessus en sont recalculés) : taxe foncière 1\u202f200 €/an (au lieu de 460 €/an "
            "par défaut)") in answer


def test_back_to_the_assistants_card():
    block = _card()
    c, chat_id, message_id = _chat_with([block])
    c.put(_url(chat_id, message_id, item=1), json={"price": 40000, "rent_monthly": 440})
    r = c.delete(_url(chat_id, message_id, item=1))
    assert r.status_code == 200 and r.json() == block
    assert _stored(message_id) == [block]


def test_figures_typed_back_to_the_models_are_no_change():
    block = _card()
    c, chat_id, message_id = _chat_with([block])
    # The default typed in by hand: the same sums, so the model's card again.
    r = c.put(_url(chat_id, message_id), json={"price": 44500, "rent_monthly": 460,
                                               "vacancy_months": 1})
    assert r.json() == block


def test_the_shared_assumptions_follow_the_change():
    block = _card()
    assert any(a.startswith("Vacance 1 mois") for a in block["assumptions"])
    c, chat_id, message_id = _chat_with([block])
    card = c.put(_url(chat_id, message_id), json={"price": 44500, "rent_monthly": 460,
                                                  "vacancy_months": 0}).json()
    first, second = card["items"]
    # No longer true of both: said with each property.
    assert not any(a.startswith("Vacance") for a in card["assumptions"])
    assert any(a.startswith("Vacance 0 mois") for a in first["assumptions"])
    assert any(a.startswith("Vacance 1 mois") for a in second["assumptions"])
    assert first["changes"] == ["vacance 0 mois par an (au lieu de 1 mois par an par défaut)"]


def test_a_regime_changed_for_one_property_is_its_own():
    block = _card(tax_regime="reel", tax_bracket_pct=11)
    assert block["terms"] == {"tax_regime": "reel", "tax_bracket_pct": 11}
    c, chat_id, message_id = _chat_with([block])
    card = c.put(_url(chat_id, message_id, item=1), json={
        "price": 44500, "rent_monthly": 440, "tax_regime": "lmnp_reel",
        "tax_bracket_pct": 11}).json()
    assert card["regime"] == "régime fiscal propre à chaque bien"
    assert card["items"][1]["changes"] == [
        "régime fiscal meublé LMNP, régime réel (amortissement du bien) (au lieu de location "
        "nue, régime réel (charges et intérêts déduits))"]
    assert card["items"][0] == block["items"][0] | {"assumptions": card["items"][0]["assumptions"]}


def test_a_refused_figure_changes_nothing():
    block = _card()
    c, chat_id, message_id = _chat_with([block])
    r = c.put(_url(chat_id, message_id), json={"price": 44500, "rent_monthly": 460,
                                               "maintenance_pct": 60})
    assert (r.status_code, r.json()["detail"]) == (400, "entretien entre 0 et 50 %")
    assert _stored(message_id) == [block]


def test_only_ones_own_cards_and_real_ones():
    block = _card()
    c, chat_id, message_id = _chat_with([{"type": "listings", "title": "A", "listing_ids": ["a1"]},
                                         block])
    body = {"price": 44500, "rent_monthly": 460}
    assert c.put(_url(chat_id, message_id, index=0), json=body).status_code == 404  # not a cash-flow
    assert c.put(_url(chat_id, message_id, index=2), json=body).status_code == 404
    assert c.put(_url(chat_id, message_id, index=1, item=2), json=body).status_code == 404
    assert c.put(_url(chat_id, message_id + 1, index=1), json=body).status_code == 404
    assert c.put(_url(chat_id, message_id - 1, index=1), json=body).status_code == 404  # the question
    other, other_chat, _ = _chat_with([block], email="b@x.fr")
    # Someone else's conversation, or their message under one's own: not found.
    assert other.put(_url(chat_id, message_id, index=1), json=body).status_code == 404
    assert other.put(_url(other_chat, message_id, index=1), json=body).status_code == 404
    assert c.put(_url(chat_id, message_id, index=1, item=8), json=body).status_code == 422
    assert c.put(_url(chat_id, message_id, index=1), json=body).status_code == 200


def test_a_card_stored_before_its_figures_were_kept_is_only_shown():
    old = _card()
    for item in old["items"]:
        del item["inputs"]
    c, chat_id, message_id = _chat_with([old])
    r = c.put(_url(chat_id, message_id), json={"price": 44500, "rent_monthly": 460})
    assert r.status_code == 409 and "demandez-la de nouveau" in r.json()["detail"]


def test_every_figure_of_the_card_is_one_of_the_api():
    assert set(schemas.CashflowFigures.model_fields) == set(ui_tools.FIGURES) == {
        *ui_tools.OWN_FIGURES, *ui_tools.TERMS}
    lots = schemas.CashflowFigures.model_fields["lots"].metadata
    assert any(getattr(m, "max_length", None) == cashflow.MAX_LOTS for m in lots)
    kinds = schemas.CashflowLot.model_fields["kind"].annotation
    assert set(typing.get_args(kinds)) == set(cashflow.LOT_KINDS)
    assert "source" not in schemas.CashflowLot.model_fields  # the server says where it comes from


# ------------------------------------------------------------ lots

AD = "Au RDC : T2 loué 300 € HC.\n3 garages loués 50 € chacun."
LOTS = [{"kind": "logement", "label": "T2", "rent_monthly": 300, "source": "annonce",
         "quote": "T2 loué 300 € HC"},
        {"kind": "logement", "label": "T3", "rent_monthly": 450, "source": "estime"},
        {"kind": "garage", "label": "garage", "rent_monthly": 50, "source": "annonce",
         "quote": "3 garages loués 50 € chacun"}]
# The lots as the form sends them back: no source, no quote.
SENT = [{k: v for k, v in lot.items() if k in ("kind", "label", "rent_monthly")} for lot in LOTS]


def _building(**rental):
    _, block = ui_tools.present_cashflow(
        {"title": "Immeuble", "rentals": [{"label": "Immeuble", "reading": {}, "listing_id": "a1",
                                           "price": 120000, "lots": LOTS, **rental}]},
        lambda ids: set(ids), lambda ids: dict.fromkeys(ids, AD))
    assert block is not None
    return block


def test_the_api_takes_lots_as_the_persons_own():
    c = login(main.create_app(), "a@x.fr")
    r = c.post("/api/v1/cashflow", json={"price": 120000, "lots": SENT})
    assert r.status_code == 200
    body = r.json()
    assert [(lot["source"], lot["quote"]) for lot in body["lots"]] == [("utilisateur", None)] * 3
    assert body["monthly"]["rent"] == 800 and body["figures"]["units"] == 2
    # Said to be read in the ad, with a quote: nothing here checks it, so refused.
    r = c.post("/api/v1/cashflow", json={"price": 120000, "lots": [LOTS[0]]})
    assert r.status_code == 422
    r = c.post("/api/v1/cashflow", json={"price": 120000, "lots": SENT, "rent_monthly": 800})
    assert r.status_code == 400 and "(l'un des deux)" in r.json()["detail"]


def test_a_lot_changed_on_the_card_is_no_longer_the_ads():
    block = _building()
    assert [lot["source"] for lot in block["items"][0]["lots"]] == ["annonce", "estime", "annonce"]
    c, chat_id, message_id = _chat_with([block])
    # The lots sent back as they were: the ad's, with their quotes, and no change.
    r = c.put(_url(chat_id, message_id), json={"price": 120000, "lots": SENT})
    assert r.json() == block
    lots = [SENT[0], {**SENT[1], "rent_monthly": 480}, {**SENT[2], "rent_monthly": 60}]
    card = c.put(_url(chat_id, message_id), json={"price": 120000, "lots": lots}).json()
    item, = card["items"]
    assert [(lot["source"], lot["quote"]) for lot in item["lots"]] == [
        ("annonce", "T2 loué 300 € HC"), ("utilisateur", None), ("utilisateur", None)]
    assert item["changes"] == [
        "loyers par lot T2 300 €/mois, T3 480 €/mois, garage 60 €/mois (au lieu de T2 "
        "300 €/mois, T3 450 €/mois, garage 50 €/mois)"]
    assert item["monthly"]["rent"] == 840 and item["inputs"]["lots"] == LOTS
    assert "Loyers estimés" not in " ".join(card["warnings"] + item["warnings"])
    with db.session() as s:
        msgs, _ = compact.compact(service.history(s, s.get(Chat, chat_id)))
    assert ("loyers par lot : T2 300.0 € (annonce), T3 480.0 € (utilisateur), garage "
            "60.0 € (utilisateur)") in msgs[-1].content


def test_only_a_card_of_the_assistant_and_said_so():
    block = _card()
    c, chat_id, message_id = _chat_with([block])
    body = {"price": 44500, "rent_monthly": 460}
    with db.session() as s:
        # A question whose meta holds a card (it never does): not one of the answer's.
        asked = ChatMessage(chat_id=chat_id, role="user", content="?",
                            meta=json.dumps({"blocks": [block]}))
        bare = ChatMessage(chat_id=chat_id, role="assistant", content="Bonjour.", meta=None)
        s.add_all([asked, bare])
        s.commit()
        asked_id, bare_id = asked.id, bare.id
    for url in (_url(chat_id, asked_id), _url(chat_id, bare_id), _url(chat_id, message_id + 99),
                _url(chat_id, message_id, index=1)):
        r = c.put(url, json=body)
        assert (r.status_code, r.json()["detail"]) == (404, "carte introuvable")
    r = c.put(_url(chat_id, message_id, item=2), json=body)
    assert (r.status_code, r.json()["detail"]) == (404, "bien introuvable sur cette carte")


def test_the_card_is_stored_readable():
    c, chat_id, message_id = _chat_with([_card()])
    c.put(_url(chat_id, message_id), json={"price": 44500, "rent_monthly": 460,
                                           "property_tax_annual": 1200})
    with db.session() as s:
        assert "taxe foncière" in s.get(ChatMessage, message_id).meta
