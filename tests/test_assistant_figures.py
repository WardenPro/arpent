"""The general agent answers by default, never with figures of its own: a reply that
gives one before any specialist answered goes back to the model, and the page is told
who was really consulted."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from arpent.appdb import db
from arpent.appdb.models import Agent, ChatMessage
from arpent.assistant import council, loop
from arpent.assistant.figures import unsourced

from .test_api_agents import GENERAL_SCRIPT
from .test_api_chats import ALONE, app_with, events, login


@pytest.mark.parametrize(("reply", "text", "found"), [
    # Made up: nothing in the conversation says it.
    ("Mensualité : **1 109 €** par mois.", "200 000 € sur 20 ans à 3 %", ["1 109 €"]),
    ("Soit **1\u202f109**\u00a0€.", "rien", ["1 109 €"]),  # told without its typography
    ("Il reste 160 000 € à emprunter.", "prix 200 000 €, apport 40 000 €", ["160 000 €"]),
    ("Comptez 20 000 € de frais.", "sur 20 ans", ["20 000 €"]),  # a number of another size
    ("Environ 5 % et 1,3 M€, puis 5 %.", "rien", ["5 %", "1,3 M€"]),  # each told once
    ("Soit 4 000 €/m².", "3 400 €/m²", ["4 000 €"]),
    ("Soit 1 000 €.", "987 €", ["1 000 €"]),  # one digit left is another figure
    ("Un taux de 3,625 %.", '{"rate": 3.6249}', ["3,625 %"]),  # and so is a third decimal
    ("Comptez 100 €.", "1 bien à Nancy", ["100 €"]),  # 1 is no share: only 0.045 is 4,5 %
    # Said by the person or a tool, as it is…
    ("Vos 3\u202f800 € par mois.", "je gagne 3 800 € net", []),
    ("**4 025** €/m²", '{"median": 4025.0}', []),
    ("Un T3 200 000 €.", '{"price":200000}', []),
    ("À 250 000 €.", "prix : 250.000 euros", []),
    ("À 253 412 €.", "prix : 253.412 euros", []),
    ("À 250 k€, soit 0,25 million d’euros.", "250 000", []),
    ("À 1 200 000 €.", "budget 1,2 M€", []),
    # … or rounded.
    ("Autour de 4 000 €/m².", '{"median": 4025}', []),
    ("Environ 1 110 € par mois.", '{"monthly": 1109.2}', []),
    ("Un rendement de 4 %, ou 3,6 %.", '{"gross": 3.62}', []),
    ("Un taux de 4,5 %.", '{"rate": 0.045}', []),
    ("Un rendement de 3,62 %.", '{"net": 0.0362}', []),
    ("Soit 0,1234567 %.", '{"share": 0.123457}', []),  # past the millionth, the same figure
    # Not an amount, or a way of speaking.
    ("60 m² en 2024, sur 20 ans, à 100 % d’accord et 0 % de risque.", "", []),
    ("Bonjour !", "", []),
])
def test_the_figures_nobody_gave(reply, text, found):
    assert unsourced(reply, [text]) == found


CONSULT = {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
    {"agent": "conseiller-budget", "question": "200 000 € sur 20 ans à 3 % ?"}]}}]}
ALONE_REPLY = {"text": "La mensualité est de 1 109 €."}
SYNTHESIS = {"text": "Le Conseiller budget donne 1 109 € par mois."}


def ask(general, *questions, budget=({"text": "1 109 € par mois."},)):
    """The questions put to a new conversation: the events of the last one, what the
    model saw, and the client."""
    app, fake = app_with({"default": [{"text": "hors rôle"}], "roles": {
        "L'Agent général": general, "Le Conseiller budget": list(budget)}})
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    for text in questions or ("Quelle mensualité pour 200 000 € sur 20 ans à 3 % ?",):
        evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": text}))
    return evs, fake, c, chat


def said(evs):
    return "".join(d["text"] for t, d in evs if t == "token")


def test_a_figure_of_its_own_sends_it_to_a_specialist():
    evs, fake, _, _ = ask([ALONE_REPLY, CONSULT, SYNTHESIS])
    assert evs[-1] == ("done", {"text": SYNTHESIS["text"]})
    assert said(evs) == SYNTHESIS["text"]  # the first reply was never shown
    reply, note = fake.seen[1][-2:]
    assert (reply.role, reply.content) == ("assistant", ALONE_REPLY["text"])
    assert note.role == "user" and "(1 109 €)" in note.content and "consult_agents" in note.content
    assert fake.seen[3][-1].role == "tool"  # once it obeyed, the note is not repeated
    # Neither is stored: the conversation holds the question, the call and the answer.
    with db.session() as s:
        rows = [(m.role, m.content) for m in s.scalars(select(ChatMessage).order_by(ChatMessage.id))]
    assert [r for r, _ in rows] == ["user", "assistant", "tool", "assistant"]
    assert ALONE_REPLY["text"] not in [text for _, text in rows]


def test_one_that_insists_is_marked_unverified(caplog):
    caplog.set_level("INFO", logger="arpent.assistant.trace")
    evs, fake, c, chat = ask([ALONE_REPLY])
    traced = [json.loads(r.getMessage()) for r in caplog.records]
    assert [{k: t[k] for k in ("call", "refusals", "figures")}
            for t in traced if t["event"] == "unsourced"] == [
        {"call": 1, "refusals": 1, "figures": ["1 109 €"]},
        {"call": 2, "refusals": 2, "figures": ["1 109 €"]}]
    assert len(fake.seen) == 1 + loop.MAX_UNSOURCED
    note = loop.UNVERIFIED.format(figures="1 109 €")
    assert evs[-1] == ("done", {"text": f"{ALONE_REPLY['text']}\n\n{note}"})
    assert said(evs) == evs[-1][1]["text"]
    assert c.get(f"/api/v1/chats/{chat['id']}").json()["messages"][-1]["content"].endswith(note)


@pytest.mark.parametrize(("reply", "told"), [
    ("11 €, 12 €, 13 €, 14 €, 15 €.", "11 €, 12 €, 13 €, 14 €, 15 €"),
    ("11 €, 12 €, 13 €, 14 €, 15 €, 16 €.", "11 €, 12 €, 13 €, 14 €, 15 €, …"),
])
def test_the_note_names_five_figures_at_most(reply, told):
    evs, *_ = ask([{"text": reply}], "Bonjour")
    assert evs[-1][1]["text"] == f"{reply}\n\n{loop.UNVERIFIED.format(figures=told)}"


def test_an_unverified_figure_is_no_source_for_the_next_question():
    evs, *_ = ask([ALONE_REPLY], "Quelle mensualité ?", "Redis-moi ?")
    assert "non vérifiés (1 109 €)" in evs[-1][1]["text"]


def test_an_answer_may_repeat_the_figures_already_given():
    script = {"questions": [[CONSULT, SYNTHESIS], [{"text": "Oui, environ 1 100 €."}]]}
    evs, fake, _, _ = ask(script, "Quelle mensualité ?", "Tu confirmes ?")
    assert evs[-1][1]["text"] == "Oui, environ 1 100 €."
    assert len(fake.seen) == 4  # two for each side of the consultation, one for the second


def test_an_answer_given_after_a_consultation_is_a_source_too():
    """« 66 160 € » was in no specialist's words, only in the answer built on them."""
    total = {"text": "À 1 109 € par mois, le crédit coûte 66 160 €."}
    script = {"questions": [[CONSULT, total], [{"text": "66 160 €, oui."}]]}
    evs, fake, _, _ = ask(script, "Quel coût ?", "Tu confirmes ?")
    assert evs[-1][1]["text"] == "66 160 €, oui."
    assert len(fake.seen) == 4


def test_without_figures_it_answers_by_itself():
    evs, fake, _, _ = ask([{"text": "Bonjour, que cherchez-vous ?"}], "Bonjour")
    assert evs[-1][1]["text"] == "Bonjour, que cherchez-vous ?" == said(evs)
    assert len(fake.seen) == 1


def test_a_specialist_that_failed_backs_no_figure():
    evs, *_ = ask([CONSULT, ALONE_REPLY], budget=({"error": "le fournisseur a répondu 500"},))
    end = next(d for t, d in evs if t == "tool_end")
    assert [(a["name"], a["ok"]) for a in end["consulted"]] == [("Le Conseiller budget", False)]
    assert "non vérifiés (1 109 €)" in evs[-1][1]["text"]


def test_a_figure_said_before_another_tool_is_marked_too():
    """The words before a call go out with it: the end of the answer says so."""
    chart = {"tool_calls": [{"name": "present_chart", "arguments": {
        "title": "Prix", "kind": "bar", "labels": ["a"], "source": "x",
        "series": [{"name": "Prix", "values": [1]}]}}]}
    evs, *_ = ask([{**ALONE_REPLY, **chart}, {"text": "Voilà."}])
    assert evs[-1][1]["text"] == f"Voilà.\n\n{loop.UNVERIFIED.format(figures='1 109 €')}"


def test_the_words_under_a_search_form_are_not_held_to_it():
    """The form is the answer: no tool is left to consult with, and the words only say
    what to fill in."""
    form = {"tool_calls": [{"name": "present_search_form", "arguments": {
        "fields": ["place", "budget_max"], "values": {"property_type": "apartment"}}}]}
    words = "Indiquez votre budget, par exemple 200 000 €."
    evs, fake, _, _ = ask([form, {"text": words}], "Je cherche un appartement")
    assert [d["type"] for t, d in evs if t == "ui_block"] == ["search_form"]
    assert evs[-1] == ("done", {"text": words})
    assert len(fake.seen) == 2


def test_a_promise_then_a_figure_of_its_own():
    """A reply sent back for its figure keeps the announcement already shown before it."""
    promise = {"text": "Je vais consulter le Conseiller budget."}
    evs, fake, _, _ = ask([promise, ALONE_REPLY, CONSULT, SYNTHESIS])
    assert ALONE_REPLY["text"] not in said(evs)
    assert fake.seen[2][-2].content == f"{promise['text']}\n\n{ALONE_REPLY['text']}"
    assert evs[-1][1]["text"] == SYNTHESIS["text"]
    with db.session() as s:  # and in the stored conversation, as it was read
        rows = [m.content for m in s.scalars(select(ChatMessage).order_by(ChatMessage.id))]
    assert rows[1] == promise["text"]


def test_the_assistant_alone_is_not_held_to_it():
    app, fake = app_with([ALONE_REPLY])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json=ALONE).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Mensualité ?"}))
    assert evs[-1] == ("done", {"text": ALONE_REPLY["text"]}) and len(fake.seen) == 1
    assert "consult_agents" not in fake.offered[0] and "search_cache" in fake.offered[0]


def test_a_new_conversation_goes_to_the_general_agent():
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    with db.session() as s:
        assert s.scalar(select(Agent.id)) is None  # not even seeded yet
    chat = c.post("/api/v1/chats", json={}).json()
    general = next(a for a in c.get("/api/v1/agents").json() if a["consults"])
    assert chat["agent_id"] == general["id"]
    assert c.post("/api/v1/chats", json=ALONE).json()["agent_id"] is None


def test_the_page_is_told_who_was_consulted():
    app, _ = app_with(GENERAL_SCRIPT)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Où acheter ?"}))
    budget = {"agent": "conseiller-budget", "name": "Le Conseiller budget", "initials": "CB",
              "color": "#b4581c", "question": "Budget avec 3000 € net ?"}
    zone = {"agent": "analyste-zone", "name": "L'Analyste de zone", "initials": "AZ",
            "color": "#0f5c66", "question": "Nancy ou Metz ?"}
    # Whom it asks as soon as it does, then what each really ran.
    assert next(d for t, d in evs if t == "tool_start")["consulted"] == [budget, zone]
    done = [{**budget, "ok": True, "tools": ["borrowing_capacity"]},
            {**zone, "ok": True, "tools": ["search"]}]
    assert next(d for t, d in evs if t == "tool_end")["consulted"] == done
    # Kept with the answer: a page opened later says the same.
    tools = c.get(f"/api/v1/chats/{chat['id']}").json()["messages"][-1]["tools"]
    assert [(t["name"], t["consulted"]) for t in tools] == [("consult_agents", done)]


def test_another_tool_given_a_consultation_consults_nobody():
    wrong = {"tool_calls": [{**CONSULT["tool_calls"][0], "name": "present_chart"}]}
    evs, *_ = ask([wrong, {"text": "Je n'ai pas pu."}])
    assert next(d for t, d in evs if t == "tool_start")["name"] == "present_chart"
    assert all("consulted" not in d for t, d in evs if t in ("tool_start", "tool_end"))


def test_a_refused_consultation_names_nobody():
    call = json.loads(json.dumps(CONSULT))
    call["tool_calls"][0]["arguments"]["consultations"][0]["agent"] = "inconnu"
    evs, *_ = ask([call, {"text": "Je n'ai pas pu."}])
    assert all("consulted" not in d for t, d in evs if t in ("tool_start", "tool_end"))
    assert council.asked({}) == []
