"""The search form (`ui_tools.present_search_form`): a card the person fills in
when a search request is too vague, rather than questions in text or a blind
search. Its answer comes back as their next message, with the criteria."""
from __future__ import annotations

import json
import typing

import pytest

from arpent.api import schemas
from arpent.appdb.models import ChatMessage
from arpent.assistant import council, loop, service, ui_tools
from arpent.assistant.providers import Message
from arpent.assistant.providers.fake import FakeProvider

from .test_api_chats import app_with, events, login


def show(args):
    return ui_tools.handle("present_search_form", args, lambda ids: set())


def error(text):
    return json.loads(text)["error"]


def test_the_card_asks_what_is_missing_with_what_was_said_prefilled():
    text, block = show({"title": "Votre appartement", "subtitle": "Quelques précisions",
                        "fields": ["budget_max", "place", "rooms_min"],
                        "values": {"property_type": "apartment", "transaction": "buy"}})
    # In the card's own order, what was said first, whatever order the model gave.
    assert block == {"type": "search_form", "title": "Votre appartement",
                     "subtitle": "Quelques précisions",
                     "fields": ["transaction", "property_type", "place", "budget_max",
                                "rooms_min"],
                     "values": {"transaction": "buy", "property_type": "apartment"}}
    assert json.loads(text) == {"shown": "Votre appartement", "champs": block["fields"],
                                "consigne": ui_tools.FORM_SHOWN}
    assert "sans autre outil" in text and "affichée" in text  # written as is, not as \u escapes


def test_a_card_without_title_or_values_gets_the_default_title():
    _, block = show({"fields": ["place"], "title": "  ", "subtitle": "S" * 130})
    assert block["title"] == ui_tools.FORM_TITLE and block["values"] == {}
    assert block["subtitle"] == "S" * 120
    _, block = show({"fields": ["place"], "title": "T" * 90})
    assert block["title"] == "T" * 80
    _, block = show({"fields": ["place"]})
    assert (block["title"], block["subtitle"]) == (ui_tools.FORM_TITLE, "")


def test_a_place_without_a_budget_gets_the_card_prefilled():
    """« appart à Mulhouse » : the type and the town are known, the budget is not."""
    _, block = show({"fields": ["budget_max", "surface_min", "rooms_min"],
                     "values": {"property_type": "apartment", "place": "Mulhouse"}})
    assert block["fields"] == ["transaction", "property_type", "place", "budget_max", "surface_min",
                               "rooms_min"]
    assert block["values"] == {"property_type": "apartment", "place": "Mulhouse"}
    # A budget without a place: the place is asked.
    _, block = show({"fields": ["place"], "values": {"budget_max": 150000}})
    assert block["fields"] == ["place", "budget_max"]


@pytest.mark.parametrize("kind", ["apartment", "house", "land", "parking"])
def test_homes_offer_a_minimum_room_count_even_when_the_model_omits_it(kind):
    text, block = show({"fields": ["place", "budget_max"], "values": {"property_type": kind}})
    assert ("rooms_min" in block["fields"]) == (kind in {"apartment", "house"})
    assert json.loads(text)["champs"] == block["fields"]
    assert "rayon" in json.loads(text)["consigne"]


def test_a_type_only_prompt_also_asks_for_location_and_budget():
    _, block = show({"fields": ["property_type"]})
    assert block["fields"] == ["transaction", "property_type", "place", "budget_max"]


@pytest.mark.parametrize("kind", ["land", "parking"])
def test_the_card_drops_inapplicable_room_counts(kind):
    _, block = show({"fields": ["place", "rooms_min"],
                     "values": {"property_type": kind, "rooms_min": 3}})
    assert "rooms_min" not in block["fields"] and "rooms_min" not in block["values"]


@pytest.mark.parametrize("furnished", [True, False, None])
def test_a_rental_asks_whether_it_is_furnished(furnished):
    _, block = show({"fields": ["place"], "values": {"transaction": "rent", "furnished": furnished}})
    assert block["fields"] == ["transaction", "place", "furnished"]
    assert block["values"] == {"transaction": "rent",
                               **({} if furnished is None else {"furnished": furnished})}


def test_furnished_before_the_transaction_is_known_asks_for_both():
    """« un studio meublé » : kept, and the card lets the person say it is a rental."""
    _, block = show({"fields": ["budget_max"], "values": {"furnished": True}})
    assert block["fields"] == ["transaction", "budget_max", "furnished"]
    assert block["values"] == {"furnished": True}
    _, block = show({"fields": ["furnished"]})
    assert block["fields"] == ["transaction", "furnished"]


@pytest.mark.parametrize("values", [{"transaction": "buy"},
                                    {"transaction": "rent", "property_type": "land"},
                                    {"transaction": "rent", "property_type": "parking"}])
def test_furnished_is_never_asked_nor_kept_outside_a_rented_home(values):
    _, block = show({"fields": ["place", "furnished"], "values": {**values, "furnished": True}})
    assert "furnished" not in block["fields"] and block["values"] == values
    assert ui_tools.criteria({**values, "furnished": False}) == values


def test_the_radius_is_asked_with_its_place():
    _, block = show({"fields": ["radius_km", "budget_max"], "values": {"radius_km": 10}})
    assert block["fields"] == ["transaction", "property_type", "place", "budget_max"]
    assert block["values"] == {"radius_km": 10}
    # A radius already said shows its place, even when the place is not asked.
    _, block = show({"fields": ["budget_max"], "values": {"radius_km": 10}})
    assert block["fields"] == ["place", "budget_max"]


def test_every_known_value_is_kept_tidied():
    values = {"transaction": "rent", "property_type": "house", "radius_km": 15.0,
              "surface_min": 80.0, "rooms_min": 4, "goal": "main_residence",
              "notes": "  jardin,\n  proche   gare ", "budget_max": 1200.5}
    _, block = show({"fields": ["place"], "values": values})
    assert list(block["values"].items()) == [
        ("transaction", "rent"), ("property_type", "house"), ("radius_km", 15),
        ("budget_max", 1200.5), ("surface_min", 80), ("rooms_min", 4),
        ("goal", "main_residence"), ("notes", "jardin, proche gare")]
    assert isinstance(block["values"]["radius_km"], int)
    assert isinstance(block["values"]["surface_min"], int)


def test_texts_are_cut_and_blanks_dropped():
    out = ui_tools.criteria({"place": "x" * 100, "notes": "n" * 400, "goal": None,
                             "transaction": "", "budget_max": None})
    assert out == {"place": "x" * 80, "notes": "n" * 300}
    assert ui_tools.criteria({"place": "   "}) == {}


@pytest.mark.parametrize(("args", "why"), [
    ({}, "fields : au moins un critère à demander"),
    ({"fields": []}, "fields : au moins un critère à demander"),
    ({"fields": "place"}, "fields : au moins un critère à demander"),
    ({"fields": ["place", "parking_spots"]},
     "critères inconnus : parking_spots — critères possibles : transaction, property_type, "
     "place, budget_max, surface_min, rooms_min, furnished, goal, notes"),
    # Five unknown names at most, one comma apart.
    ({"fields": ["place", "a", "b", "c", "d", "e", "f"]},
     "critères inconnus : a, b, c, d, e — critères possibles : transaction, property_type, "
     "place, budget_max, surface_min, rooms_min, furnished, goal, notes"),
    ({"fields": ["place"], "values": {"a": 1, "b": 1, "c": 1, "d": 1, "e": 1, "f": 1}},
     "valeurs inconnues : a, b, c, d, e — valeurs possibles : transaction, property_type, "
     "place, radius_km, budget_max, surface_min, rooms_min, furnished, goal, notes"),
    ({"fields": ["place"], "values": ["Lyon"]}, "values doit être un objet"),
    ({"fields": ["place"], "values": {"city": "Lyon"}},
     "valeurs inconnues : city — valeurs possibles : transaction, property_type, place, "
     "radius_km, budget_max, surface_min, rooms_min, furnished, goal, notes"),
    ({"fields": ["place"], "values": {"property_type": "castle"}},
     "property_type : 'castle' n'est pas une valeur possible "
     "(apartment, house, land, building, parking)"),
    ({"fields": ["place"], "values": {"transaction": "lease"}},
     "transaction : 'lease' n'est pas une valeur possible (buy, rent)"),
    ({"fields": ["place"], "values": {"goal": "flip"}},
     "goal : 'flip' n'est pas une valeur possible (main_residence, rental_investment)"),
    ({"fields": ["place"], "values": {"budget_max": 0}},
     "budget_max : un nombre de 1 à 5e+07 attendu"),
    ({"fields": ["place"], "values": {"budget_max": 50_000_001}},
     "budget_max : un nombre de 1 à 5e+07 attendu"),
    ({"fields": ["place"], "values": {"budget_max": "150k"}},
     "budget_max : un nombre de 1 à 5e+07 attendu"),
    ({"fields": ["place"], "values": {"rooms_min": 2.5}},
     "rooms_min : un entier de 1 à 20 attendu"),
    ({"fields": ["place"], "values": {"rooms_min": 21}},
     "rooms_min : un entier de 1 à 20 attendu"),
    ({"fields": ["place"], "values": {"rooms_min": True}},
     "rooms_min : un entier de 1 à 20 attendu"),
    ({"fields": ["place"], "values": {"furnished": "non"}},
     "furnished : true (meublé), false (non meublé) ou absent"),
    ({"fields": ["place"], "values": {"furnished": 0}},
     "furnished : true (meublé), false (non meublé) ou absent"),
    ({"fields": ["furnished"], "values": {"transaction": "buy", "furnished": True}},
     "furnished : seulement pour la location d'un logement"),
    ({"fields": ["furnished"], "values": {"transaction": "rent", "property_type": "parking"}},
     "furnished : seulement pour la location d'un logement"),
    ({"fields": ["furnished"], "values": {"transaction": "rent", "furnished": False}},
     "tout ce que tu demandes est déjà connu : cherche directement"),
    ({"fields": ["place"], "values": {"radius_km": -1}},
     "radius_km : un entier de 0 à 100 attendu"),
    ({"fields": ["place"], "values": {"surface_min": 100_001}},
     "surface_min : un nombre de 1 à 100000 attendu"),
    # A request that can already be searched (a place and a budget) is never held up.
    ({"fields": ["rooms_min"], "values": {"place": "Mulhouse", "budget_max": 150000}},
     "la demande a déjà une zone et un budget : cherche directement (search_cache), "
     "sans formulaire"),
    ({"fields": ["property_type"], "values": {"place": "Mulhouse", "budget_max": 900,
                                              "transaction": "rent"}},
     "la demande a déjà une zone et un budget : cherche directement (search_cache), "
     "sans formulaire"),
    ({"fields": ["transaction"], "values": {"transaction": "buy"}},
     "tout ce que tu demandes est déjà connu : cherche directement"),
])
def test_refusals_say_why(args, why):
    text, block = show(args)
    assert block is None and error(text) == why


def test_bounds_are_inclusive():
    out = ui_tools.criteria({"budget_max": 1, "rooms_min": 20, "radius_km": 0,
                             "surface_min": 100_000})
    assert out == {"budget_max": 1, "rooms_min": 20, "radius_km": 0, "surface_min": 100_000}
    assert ui_tools.criteria({"budget_max": 50_000_000, "rooms_min": 1,
                              "radius_km": 100}) == {"budget_max": 50_000_000, "rooms_min": 1,
                                                     "radius_km": 100}


def test_the_api_schema_has_the_tools_keys_and_bounds():
    fields = schemas.SearchCriteria.model_fields
    assert tuple(fields) == ui_tools.FORM_VALUES
    assert set(ui_tools.FORM_VALUES) == {*ui_tools.FORM_FIELDS, "radius_km"}
    for key, values in (("transaction", ui_tools.TRANSACTIONS),
                        ("property_type", ui_tools.SEARCH_PROPERTY_TYPES), ("goal", ui_tools.GOALS)):
        literal = typing.get_args(fields[key].annotation)[0]
        assert typing.get_args(literal) == values, key
    schema = schemas.SearchCriteria.model_json_schema()["properties"]
    for key, (low, high, _) in ui_tools._BOUNDS.items():
        bound = schema[key]["anyOf"][0]
        assert (bound["minimum"], bound["maximum"]) == (low, high), key
    assert schema["place"]["anyOf"][0]["maxLength"] == ui_tools.MAX_PLACE
    assert schema["notes"]["anyOf"][0]["maxLength"] == ui_tools.MAX_NOTES
    assert schema["furnished"]["anyOf"][0] == {"type": "boolean"}
    # The tool's own schema says the same to the model.
    tool = ui_tools.PRESENT_SEARCH_FORM.input_schema["properties"]
    assert tool["fields"]["items"]["enum"] == list(ui_tools.FORM_FIELDS)
    assert set(tool["values"]["properties"]) == set(ui_tools.FORM_VALUES)
    assert tool["values"]["properties"]["furnished"]["type"] == "boolean"
    # And to which filter of the search it goes.
    assert "furnished → furnished" in ui_tools.PRESENT_SEARCH_FORM.description


def test_the_recap_names_the_form_and_its_fields():
    block = show({"title": "Votre recherche", "fields": ["place", "budget_max"]})[1]
    assert ui_tools.recap([block]) == (
        f"{ui_tools.RECAP_HEAD}\n"
        "- Formulaire de recherche « Votre recherche » à remplir (critères : transaction, property_type, place, budget_max)]")


# --- In the loop -------------------------------------------------------------

FORM = {"name": "present_search_form",
        "arguments": {"fields": ["place", "budget_max"], "values": {"property_type": "apartment"}}}


async def play(script, **kw):
    fake = FakeProvider(script)
    history = [Message("system", loop.system_prompt()), Message("user", "cherche-moi un appart")]
    turn = loop.Turn(fake, None, lambda ids: set(), **kw)
    evs = [e async for e in loop.run(turn, history)]
    return evs, history, fake


def tool_results(history):
    return [json.loads(m.content) for m in history if m.role == "tool"]


async def test_the_form_is_offered_only_where_a_person_answers():
    _, _, fake = await play([{"text": "Bonjour."}], form=True)
    assert "present_search_form" in fake.offered[0]
    _, _, fake = await play([{"text": "Bonjour."}])
    assert "present_search_form" not in fake.offered[0]


def tool_ends(evs):
    return [e.data["ok"] for e in evs if e.type == "tool_end"]


async def test_a_form_where_nobody_answers_is_refused():
    evs, history, _ = await play([{"tool_calls": [FORM]}, {"text": "Je cherche sans."}])
    assert tool_results(history) == [{"error": loop.NO_FORM}]
    assert not [e for e in evs if e.type == "ui_block"]
    assert tool_ends(evs) == [False]
    # Written as is for the model, not as \u escapes.
    assert "préciser" in next(m.content for m in history if m.role == "tool")


async def test_the_form_ends_the_turn_on_one_line():
    line = "Je lance la recherche dès que vous aurez rempli la carte."
    assert loop.announces(line)  # read as a promise anywhere else
    evs, history, fake = await play([{"tool_calls": [FORM]}, {"text": line}],
                                    form=True, check=True)
    blocks = [e.data for e in evs if e.type == "ui_block"]
    assert [b["type"] for b in blocks] == ["search_form"]
    assert blocks[0]["fields"] == ["transaction", "property_type", "place", "budget_max", "rooms_min"]
    # The next call only writes its line: no tool, no nudge, nothing marked unfinished.
    assert fake.answer_only == [False, True]
    assert evs[-1].type == "done" and evs[-1].data["text"] == line
    assert loop.UNFINISHED not in history[-1].content
    assert tool_ends(evs) == [True]


async def test_a_town_without_a_budget_gets_the_card_not_a_search():
    """« appart à Mulhouse » : the card asks the budget, the search waits for it."""
    mulhouse = {"name": "present_search_form", "arguments": {
        "title": "Votre appartement à Mulhouse", "fields": ["budget_max", "rooms_min"],
        "values": {"property_type": "apartment", "place": "Mulhouse", "radius_km": 10}}}
    evs, history, fake = await play([{"tool_calls": [mulhouse]}, {"text": "Votre budget ?"}],
                                    form=True, check=True)
    block = next(e.data for e in evs if e.type == "ui_block")
    assert block["fields"] == ["transaction", "property_type", "place", "budget_max", "rooms_min"]
    assert block["values"] == {"property_type": "apartment", "place": "Mulhouse",
                               "radius_km": 10}
    assert fake.answer_only == [False, True] and evs[-1].type == "done"


async def test_one_form_per_answer():
    second = {**FORM, "id": "f2"}
    evs, history, _ = await play([{"tool_calls": [FORM, second]}, {"text": "Remplissez-la."}],
                                 form=True)
    assert [e.data["type"] for e in evs if e.type == "ui_block"] == ["search_form"]
    assert tool_results(history)[1] == {"error": loop.SECOND_FORM}
    assert tool_ends(evs) == [True, False]


async def test_a_refused_form_leaves_the_model_free_to_search():
    bad = {"name": "present_search_form", "arguments": {"fields": ["colour"]}}
    evs, _, fake = await play([{"tool_calls": [bad]}, {"text": "Voici."}], form=True)
    assert fake.answer_only == [False, False]
    assert tool_ends(evs) == [False]


def test_the_prompts_say_when_to_show_the_form_and_when_not():
    text = loop.system_prompt()
    assert "present_search_form" in text and "« appart à Mulhouse »" in text
    assert "Une zone\n  et un budget suffisent : cherche directement" in text
    assert "Jamais de formulaire" in text
    assert "present_search_form" in loop.system_prompt(delegate=True)
    assert "present_search_form" not in loop.system_prompt(form=False)
    # Without it, nothing in its place.
    assert ("ce qu'il faut encore obtenir.\n- Une réponse précédente"
            in loop.system_prompt(form=False))
    assert loop.PAID_RULE.strip() not in loop.system_prompt()
    # A consulted specialist answers another agent, never a person.
    assert "present_search_form" not in council.system_prompt(council.agents.SEED[0])
    # Nor does it pay for a live search.
    assert loop.PAID_RULE.strip() not in council.system_prompt(council.agents.SEED[0])
    assert loop.PAID_RULE.strip() in loop.system_prompt(paid=True)


# --- The person's answer -----------------------------------------------------

SCRIPT = [{"tool_calls": [FORM]}, {"text": "Remplissez la carte ci-dessus."}]
SENT = {"transaction": "buy", "property_type": "apartment", "place": " Mulhouse ",
        "radius_km": 10, "budget_max": 150000, "rooms_min": 3, "goal": None}
LINE = "Achat · appartement · Mulhouse (10 km) · 150 000 € max · 3 pièces min"


def test_the_answer_is_words_for_people_and_criteria_for_the_model():
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    url = f"/api/v1/chats/{chat['id']}/messages"
    evs = events(c.post(url, json={"text": "Cherche-moi un appart"}))
    assert [d["type"] for t, d in evs if t == "ui_block"] == ["search_form"]
    r = c.post(url, json={"text": LINE, "search_form": SENT})
    assert r.status_code == 200
    stored = {"transaction": "buy", "property_type": "apartment", "place": "Mulhouse",
              "radius_km": 10, "budget_max": 150000, "rooms_min": 3}
    # The model reads the line, then the criteria under it.
    asked = fake.seen[-1][-1]
    assert asked.role == "user" and asked.content == f"{LINE}\n\n{ui_tools.criteria_note(stored)}"
    assert ui_tools.criteria_note(stored).startswith(
        '[Critères saisis dans la carte de recherche : {"transaction": "buy", ')
    # Written as is, not as \u escapes.
    assert ui_tools.criteria_note({"place": "Sélestat"}) == (
        '[Critères saisis dans la carte de recherche : {"place": "Sélestat"}]')
    # Its answer before it still shows the form, recalled for the model.
    assert "- Formulaire de recherche" in fake.seen[-1][-2].content
    # The page reads back the words and the criteria: the card shows what was sent.
    messages = c.get(f"/api/v1/chats/{chat['id']}").json()["messages"]
    users = [m for m in messages if m["role"] == "user"]
    assert users[0]["search_form"] is None
    assert users[1]["content"] == LINE
    assert {k: v for k, v in users[1]["search_form"].items() if v is not None} == stored
    assert messages[1]["blocks"][0]["type"] == "search_form"


def test_the_criteria_are_stored_as_written():
    from arpent.appdb import db
    app, _ = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    sent = {"place": "Sélestat", "budget_max": 200000}
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x", "search_form": sent})
    assert r.status_code == 200
    with db.session() as s:
        (meta,) = [m.meta for m in s.query(ChatMessage).filter_by(role="user")]
    assert meta == '{"search_form": {"place": "Sélestat", "budget_max": 200000}}'


@pytest.mark.parametrize("furnished", [True, False])
def test_furnished_reaches_the_model_and_the_page(furnished):
    app, fake = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    sent = {"transaction": "rent", "place": "Nancy", "budget_max": 900, "furnished": furnished}
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x", "search_form": sent})
    assert r.status_code == 200
    assert f'"furnished": {str(furnished).lower()}' in fake.seen[-1][-1].content
    (user, _) = c.get(f"/api/v1/chats/{chat['id']}").json()["messages"]
    assert user["search_form"]["furnished"] is furnished


def test_a_form_stored_before_furnished_still_reads():
    from arpent.appdb import db
    app, fake = app_with([{"text": "Bien."}, {"text": "Encore."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    url = f"/api/v1/chats/{chat['id']}"
    assert c.post(f"{url}/messages", json={"text": "x"}).status_code == 200
    old = '{"search_form": {"transaction": "rent", "place": "Nancy", "budget_max": 900}}'
    with db.session() as s:
        (row,) = s.query(ChatMessage).filter_by(role="user")
        row.meta = old
        s.commit()
    form = c.get(url).json()["messages"][0]["search_form"]
    assert (form["place"], form["furnished"]) == ("Nancy", None)
    assert c.post(f"{url}/messages", json={"text": "y"}).status_code == 200
    assert any("Critères saisis" in m.content and "furnished" not in m.content
               for m in fake.seen[-1])


def test_a_typed_message_and_an_empty_form_store_no_criteria():
    from arpent.appdb import db
    app, _ = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    url = f"/api/v1/chats/{chat['id']}/messages"
    assert c.post(url, json={"text": "Bonjour"}).status_code == 200
    assert c.post(url, json={"text": "Rien", "search_form": {"place": "  "}}).status_code == 200
    with db.session() as s:
        metas = [m.meta for m in s.query(ChatMessage).filter_by(role="user")]
    assert metas == [None, None]


@pytest.mark.parametrize("form", [
    {"city": "Lyon"}, {"budget_max": 0}, {"rooms_min": 2.5}, {"property_type": "castle"},
    {"place": "x" * 81}, {"radius_km": 101}, {"notes": "n" * 301},
])
def test_criteria_out_of_bounds_are_refused(form):
    app, _ = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x", "search_form": form})
    assert r.status_code == 422


def test_the_router_refuses_what_the_schema_let_through(monkeypatch):
    from arpent.api.routers import chats
    monkeypatch.setattr(chats.ui_tools, "criteria", lambda values: "budget_max : trop")
    app, _ = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    r = c.post(f"/api/v1/chats/{chat['id']}/messages",
               json={"text": "x", "search_form": {"budget_max": 5}})
    assert r.status_code == 400 and r.json()["detail"] == "budget_max : trop"


def test_a_chat_may_show_the_form_a_scheduled_run_may_not(monkeypatch):
    import asyncio

    from arpent.appdb import db
    from arpent.appdb.models import Chat

    seen = []
    real = loop.Turn

    def spy(*a, **kw):
        seen.append(kw.get("form"))
        return real(*a, **kw)

    monkeypatch.setattr(service.loop, "Turn", spy)
    app, _ = app_with([{"text": "Bien."}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"})

    async def scheduled():
        with db.session() as s:
            row = s.get(Chat, chat["id"])
            return [ev async for ev in service.answer(app.state.assistant, s, row, "y", None,
                                                      routine=service.Routine(0))]

    assert asyncio.run(scheduled())[-1].type == "done"
    assert seen == [True, False]


def test_a_chat_turn_gets_its_model_its_limits_and_its_name(monkeypatch):
    """The turn that answers a chat, the form allowed in it, is built with the
    rest of what the chat gives it."""
    import time

    from arpent.api import main
    from arpent.assistant import compact, config, turns

    from .test_api_chats import memory_tools

    seen = []
    real = loop.Turn

    def spy(*a, **kw):
        seen.append(kw)
        return real(*a, **kw)

    monkeypatch.setattr(service.loop, "Turn", spy)
    app = main.create_app()
    fake = FakeProvider([{"text": "Bien."}])
    app.state.assistant = service.Assistant(
        config=config.parse("""
providers:
  local: {type: fake, models: {rapide: {label: Rapide, max_output: 1000}}}
"""), provider_for=lambda spec, model: fake, tools=memory_tools, exists=lambda ids: set())
    app.state.turns = turns.Turns(budget=30)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    agents = {a["id"]: a["name"] for a in c.get("/api/v1/agents").json()}
    before = time.monotonic()
    assert c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}).status_code == 200
    (kw,) = seen
    assert (kw["max_tokens"], kw["model"], kw["form"]) == (1000, "local/rapide", True)
    assert isinstance(kw["shelf"], compact.Shelf)
    assert before + 30 <= kw["deadline"] <= time.monotonic() + 30
    assert kw["trace_id"] == f"chat={chat['id']} agent={agents.get(chat['agent_id'], '-')}"


def test_the_scripted_model_plays_one_script_per_question():
    fake = FakeProvider({"roles": {"Chasseur": {"questions": [
        [{"text": "un"}], [{"text": "deux"}, {"text": "trois"}]]}}})
    system = Message("system", "x\n# Ton rôle : Chasseur\n")
    first = [system, Message("user", "a")]
    later = [system, Message("user", "a"), Message("assistant", "un"), Message("user", "b")]
    assert fake._step(first) == {"text": "un"}
    fake.role_turns.clear()
    assert fake._step(later) == {"text": "deux"} and fake._step(later) == {"text": "trois"}
    fake.role_turns.clear()
    third = [*later, Message("assistant", "trois"), Message("user", "c")]
    assert fake._step(third) == {"text": "deux"}  # past the last, the last one again
    # Questions are counted, not the tool rounds of the answers between them.
    fake = FakeProvider({"roles": {"Chasseur": {"questions": [
        [{"text": "un"}], [{"text": "deux"}], [{"text": "trois"}]]}}})
    tools = [system, Message("user", "a"), Message("assistant", ""), Message("tool", "{}"),
             Message("assistant", "un"), Message("user", "b")]
    assert fake._step(tools) == {"text": "deux"}
    assert FakeProvider({"roles": {"R": {}}})._step(
        [Message("system", "# Ton rôle : R\n")]) == {"text": "Bonjour ! (réponse du modèle factice)"}
