"""The cards shown under an earlier answer stay in the model's context.

A two-property cash-flow card's result (1 528 characters) was masked at the
next turn (`compact.STUB_OVER`), and the answer's text leaves the figures to
the card: asked a question about those ads, the model answered « aucun
cash-flow des annonces n'a été calculé » under its own card."""
from __future__ import annotations

import json

from arpent.appdb import db
from arpent.appdb.models import Chat, ChatMessage
from arpent.assistant import compact, loop, service, ui_tools

from .test_assistant_history_window import _chat

F2 = {"label": "F2 n°3278445016", "listing_id": "3278445016", "price": 44500,
      "rent_monthly": 460}
F2_BIS = {"label": "F2 n°3278445018", "listing_id": "3278445018", "price": 44500,
          "rent_monthly": 440}


def _store(chat_id: str, result: str, blocks: list, stopped: bool = False) -> None:
    call = [{"id": "c1", "name": "present_cashflow", "arguments": {}}]
    meta = {"tools": [], "blocks": blocks, **({"stopped": True} if stopped else {})}
    with db.session() as s:
        s.add_all([
            ChatMessage(chat_id=chat_id, role="user", content="cash-flow des deux F2 ?"),
            ChatMessage(chat_id=chat_id, role="assistant", content="", tool_calls=json.dumps(call)),
            ChatMessage(chat_id=chat_id, role="tool", content=result, tool_call_id="c1"),
            ChatMessage(chat_id=chat_id, role="assistant", content="Le premier est meilleur.",
                        meta=json.dumps(meta, ensure_ascii=False)),
            ChatMessage(chat_id=chat_id, role="user", content="ça vaut le coup, vu la décote ?"),
        ])
        s.commit()


def _replayed(chat_id: str) -> list:
    with db.session() as s:
        msgs, _ = compact.compact(service.history(s, s.get(Chat, chat_id)))
    return msgs


def test_a_card_of_an_earlier_turn_keeps_its_figures_once_its_result_is_masked():
    result, block = ui_tools.present_cashflow({"title": "Cash-flow des deux F2",
                                               "rentals": [F2, F2_BIS]},
                                              lambda ids: set(ids))
    assert len(result) > compact.STUB_OVER  # the very case: the result is masked
    chat_id = _chat()
    _store(chat_id, result, [block])
    msgs = _replayed(chat_id)
    assert json.loads(msgs[3].content)["masque"]  # masked indeed
    answer = msgs[4].content
    assert answer.startswith("Le premier est meilleur.\n\n" + ui_tools.RECAP_HEAD)
    assert answer.endswith("]")
    first, second = block["items"]
    for item in (first, second):
        m, y = item["monthly"], item["yields"]
        assert (f"  - {item['label']} (annonce {item['listing_id']}) : prix 44500 €, "
                f"loyer {m['rent']} €/mois ; cash-flow {m['cashflow_after_tax']} €/mois après "
                f"impôt ({m['cashflow_before_tax']} € avant impôt, impôt {m['income_tax']} €, "
                f"crédit {m['loan_payment']} €) ; rendement brut {y['gross_pct']} %, net "
                f"{y['net_pct']} %, après impôt {y['net_after_tax_pct']} %") in answer
    assert f"- Cash-flow « Cash-flow des deux F2 » ({block['regime']}), calculé par le site :" \
        in answer
    assert first["monthly"]["cashflow_after_tax"] == -29  # the figure of the report


def test_a_stopped_answer_keeps_its_cards_then_says_it_was_cut():
    chat_id = _chat()
    _store(chat_id, '{"shown": 1}', [{"type": "listings", "title": "Annonces", "listing_ids":
                                      ["a1", "a2"]}], stopped=True)
    answer = _replayed(chat_id)[4].content
    assert answer == (f"Le premier est meilleur.\n\n{ui_tools.RECAP_HEAD}\n"
                      f"- Annonces « Annonces » : a1, a2]\n\n{service.STOPPED_NOTE}")


def test_every_kind_of_card_is_named():
    assert ui_tools.recap([
        {"type": "listings", "title": "À Rouen", "listing_ids": ["1", "2"]},
        {"type": "chart", "title": "Prix au m²"},
        {"type": "cashflow", "title": "C", "regime": "R", "items": [
            {"label": "B", "price": 1, "monthly": {"rent": 2, "cashflow_after_tax": 3,
                                                   "cashflow_before_tax": 4,
                                                   "income_tax": 5, "loan_payment": 6},
             "yields": {"gross_pct": 7, "net_pct": 8, "net_after_tax_pct": 9}}, "pas un bien"]},
    ]) == (f"{ui_tools.RECAP_HEAD}\n- Annonces « À Rouen » : 1, 2\n- Graphique « Prix au m² »\n"
           "- Cash-flow « C » (R), calculé par le site :\n"
           "  - B : prix 1 €, loyer 2 €/mois ; cash-flow 3 €/mois après impôt (4 € avant "
           "impôt, impôt 5 €, crédit 6 €) ; rendement brut 7 %, net 8 %, après impôt 9 %]")


def test_the_recap_keeps_every_regime_of_a_card():
    """The model must know the furnished let beats the regime chosen, turns later."""
    line = ui_tools.recap([{"type": "cashflow", "title": "C", "regime": "R", "items": [
        {"label": "B", "price": 1, "monthly": {}, "yields": {}, "regimes": [
            {"short": "nu micro", "cashflow_after_tax": -120, "available": False},
            {"short": "LMNP réel", "cashflow_after_tax": 45, "available": True},
            {"short": "nu réel", "cashflow_after_tax": 12},  # stored without the flag
            "pas un régime"]}]}])
    assert line.endswith("après impôt None % ; après impôt selon le régime : nu micro "
                         "-120 € (impossible ici), LMNP réel 45 €, nu réel 12 €]")


def test_the_recap_says_the_works_of_a_card_and_how_they_were_paid():
    def line(works):
        return ui_tools.recap([{"type": "cashflow", "title": "C", "regime": "R", "items": [
            {"label": "B", "price": 1, "monthly": {}, "yields": {}, "works": works}]}])
    assert line({"cost": 20000, "financed": True, "tax": "deducted"}).endswith(
        "après impôt None % ; travaux 20000 € financés par le prêt]")
    assert line({"cost": 5000, "financed": False}).endswith(
        "après impôt None % ; travaux 5000 € payés comptant]")
    # Stored without the flag: the default, works paid by the loan.
    assert line({"cost": 8000}).endswith(
        "après impôt None % ; travaux 8000 € financés par le prêt]")
    # Stored without works (or malformed): nothing said.
    assert line(None).endswith("après impôt None %]")
    assert line("x").endswith("après impôt None %]")


def test_the_recap_keeps_the_lots_and_their_origin():
    """A later turn must not add the rents of the lots again (Mulhouse)."""
    line = ui_tools.recap([{"type": "cashflow", "title": "C", "regime": "R", "items": [
        {"label": "B", "price": 1, "monthly": {}, "yields": {}, "lots": [
            {"label": "T2", "rent_monthly": 300, "source": "annonce"},
            {"label": "T3", "rent_monthly": 585, "source": "estime"}, "pas un lot"]}]}])
    assert line.endswith("après impôt None % ; loyers par lot : T2 300 € (annonce), "
                         "T3 585 € (estime)]")


def test_a_card_stored_without_title_or_regime_says_nothing_in_their_place():
    assert ui_tools.recap([{"type": "listings", "listing_ids": ["1"]},
                           {"type": "cashflow", "items": []}]) == (
        f"{ui_tools.RECAP_HEAD}\n- Annonces «  » : 1\n"
        "- Cash-flow «  » (), calculé par le site :]")


def test_no_card_no_recap():
    assert ui_tools.recap([]) == ui_tools.recap(None) == ui_tools.recap("x") == ""
    # An unknown or malformed card says nothing rather than a wrong line.
    assert ui_tools.recap([{"type": "autre", "title": "T"}, "x"]) == ""
    chat_id = _chat()
    _store(chat_id, '{"shown": 1}', [])
    assert _replayed(chat_id)[4].content == "Le premier est meilleur."


def test_the_rules_say_the_recap_is_the_sites():
    assert "[Cartes affichées par le site" in loop.system_prompt()
    assert ui_tools.RECAP_HEAD.startswith("[Cartes affichées par le site")
