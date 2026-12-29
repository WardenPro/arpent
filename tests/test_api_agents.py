"""/api/v1/agents and chats started with an agent: provided agents are
read-only, personal ones private, and an agent's tool list is enforced by the
server whatever the model asks for (THREAT_MODEL T1)."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from arpent import playbook
from arpent.appdb import db
from arpent.appdb.models import Agent, Chat, ToolCallLog, Usage
from arpent.assistant import actions, agents, mcp_bridge, profile, ui_tools

from .test_api_chats import app_with, events, login

SITE_TOOLS = ui_tools.UI_NAMES | profile.NAMES | actions.NAMES

SCRIPT = [{"text": "Bonjour."}]


def _provided(c):
    return [a for a in c.get("/api/v1/agents").json() if a["system"]]


def test_provided_agents_are_listed_in_order_and_read_only():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    provided = _provided(c)
    assert [a["name"] for a in provided][:3] == [
        "L'Agent général", "L'Analyste foncier", "L'Assistant compromis"]
    assert len(provided) == len(agents.offered()) + 1 == 8
    foncier = provided[1]
    assert foncier["initials"] == "AF" and "georisques" in foncier["tools"]
    assert playbook.PLAYBOOKS["terrain"].strip() in foncier["instructions"]
    assert c.patch(f"/api/v1/agents/{foncier['id']}", json={"name": "x"}).status_code == 403
    assert c.delete(f"/api/v1/agents/{foncier['id']}").status_code == 403
    assert c.get(f"/api/v1/agents/{foncier['id']}").json()["name"] == "L'Analyste foncier"


@pytest.mark.usefixtures("cars_on")
def test_provided_agents_offer_questions_to_try_and_personal_ones_none():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    by_name = {a["name"]: a["examples"] for a in _provided(c)}
    assert by_name == {s.name: list(s.examples) for s in agents.PROVIDED}
    assert all(1 <= len(e) <= 3 and all(q.strip() for q in e) for e in by_name.values())
    mine = c.post("/api/v1/agents", json={"name": "Le mien"}).json()
    assert mine["examples"] == []


@pytest.mark.usefixtures("cars_on")
def test_every_provided_tool_exists_and_none_is_paid_or_dangerous():
    import asyncio

    offered = {name for name, _ in asyncio.run(agents.available_tools())}
    assert offered.isdisjoint(mcp_bridge.NEVER | mcp_bridge.PAID)
    for seed in agents.SEED:
        assert set(seed.tools) <= offered, seed.slug
        assert seed.sheet is None or seed.sheet in playbook.PLAYBOOKS


def test_a_reseed_updates_in_place():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    first = {a["name"]: a["id"] for a in _provided(c)}
    with db.session() as s:
        agent = s.scalar(select(Agent).where(Agent.slug == "expert-auto"))
        agent.name = "ancien nom"
        s.add(Agent(slug="retire", owner_id=None, name="Retiré", initials="R", color="#000000"))
        s.commit()
    agents._synced.clear()
    again = {a["name"]: a["id"] for a in _provided(c)}
    assert again == first  # same ids, old name restored, retired agent gone


def test_two_processes_meeting_an_empty_table_do_not_break_each_other(monkeypatch):
    """Two machines started on a fresh database: the second insert of the same
    agents is refused by the database, and that is not an error."""
    real, raced = agents.instructions, []

    def while_another_process_inserts(seed):
        if not raced:
            raced.append(seed.slug)
            with db.session() as other:  # between this process's read and its write
                agents.sync_system(other)
            agents._synced.clear()
        return real(seed)

    with db.session() as s:
        monkeypatch.setattr(agents, "instructions", while_another_process_inserts)
        agents.sync_system(s)  # loses the race, quietly
        assert agents._synced == set()  # and does not take the table for checked
        slugs = sorted(s.scalars(select(Agent.slug)))
        assert slugs == sorted(seed.slug for seed in agents.PROVIDED)
        agents.sync_system(s)  # the next call finds the rows and brings them in line
        assert agents._synced == {str(s.get_bind().engine.url)}
        assert sorted(s.scalars(select(Agent.slug))) == slugs


def test_the_api_has_its_agents_before_its_workers_start(monkeypatch):
    from arpent.api import __main__ as cli

    seen = []

    def serving(app, **kw):
        with db.session() as s:
            seen.append(sorted(s.scalars(select(Agent.slug))))

    monkeypatch.setattr(cli.uvicorn, "run", serving)
    cli.main(["--port", "8099"])
    assert seen == [sorted(seed.slug for seed in agents.PROVIDED)]


def test_personal_agents_crud_and_isolation():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    r = alice.post("/api/v1/agents", json={
        "name": "Mon chasseur de T2", "description": "T2 à Nancy",
        "instructions": "Cherche des T2.", "tools": ["search_cache", "dossier"],
        "model": "local/rapide"})
    assert r.status_code == 201
    mine = r.json()
    assert mine["initials"] == "MC" and mine["tools"] == ["dossier", "search_cache"]
    assert not mine["system"] and mine["color"].startswith("#")
    assert bob.get(f"/api/v1/agents/{mine['id']}").status_code == 404
    assert bob.patch(f"/api/v1/agents/{mine['id']}", json={"name": "x"}).status_code == 404
    assert mine["id"] not in {a["id"] for a in bob.get("/api/v1/agents").json()}

    upd = alice.patch(f"/api/v1/agents/{mine['id']}",
                      json={"name": "Chasseur", "all_tools": True, "model": ""}).json()
    assert upd["name"] == "Chasseur" and upd["tools"] is None and upd["model"] is None
    assert alice.patch(f"/api/v1/agents/{mine['id']}",
                       json={"tools": ["search_cache"], "color": "#123456"}).json()["tools"] == [
        "search_cache"]
    assert alice.delete(f"/api/v1/agents/{mine['id']}").status_code == 204
    assert alice.get(f"/api/v1/agents/{mine['id']}").status_code == 404


def test_tools_and_models_are_checked():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    tools = c.get("/api/v1/assistant/tools").json()
    names = {t["name"] for t in tools}
    assert "search_cache" in names and "proxy_fetch" not in names and "search" not in names
    for bad in (["proxy_fetch"], ["search"], ["nope"]):
        r = c.post("/api/v1/agents", json={"name": "x", "tools": bad})
        assert r.status_code == 400 and bad[0] in r.json()["detail"]
    assert c.post("/api/v1/agents", json={"name": "x", "model": "autre/modele"}).status_code == 400
    assert c.post("/api/v1/agents", json={"name": "x", "tools": ["Bad-Name"]}).status_code == 422


def test_personal_agent_limit(monkeypatch):
    monkeypatch.setattr(agents, "MAX_PERSONAL_AGENTS", 2)
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    for _ in range(2):
        assert c.post("/api/v1/agents", json={"name": "x"}).status_code == 201
    assert c.post("/api/v1/agents", json={"name": "x"}).status_code == 400


def test_a_chat_with_an_agent_gets_its_role_tools_and_model():
    injected = [
        {"tool_calls": [{"name": "dossier", "arguments": {"place": "Nancy"}}]},
        {"text": "Je ne peux pas."},
    ]
    app, fake = app_with(injected)
    c = login(app, "a@x.fr")
    agent = c.post("/api/v1/agents", json={
        "name": "Budget seul", "instructions": "Tu ne fais que des calculs de budget.",
        "tools": ["borrowing_capacity"], "model": "local/rapide"}).json()
    chat = c.post("/api/v1/chats", json={"agent_id": agent["id"]}).json()
    assert chat["agent_id"] == agent["id"]
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Un dossier ?"}))
    system = fake.seen[0][0]
    assert system.role == "system" and "Tu ne fais que des calculs de budget." in system.content
    assert system.content.index("Règles") < system.content.index("Budget seul")
    # Offered: its one MCP tool plus the page's UI tools — nothing else.
    # The site's own tools (cards, the profile, favourites and alerts) are every agent's; the rest is its list.
    assert [n for n in fake.offered[0] if n not in SITE_TOOLS] == ["borrowing_capacity"]
    end = next(d for e, d in evs if e == "tool_end")
    assert end["name"] == "dossier" and not end["ok"]
    with db.session() as s:
        # The agent's model answered, and stays the agent's: the conversation keeps
        # none of its own, so a later change of the agent's settings reaches it.
        assert {u.model for u in s.scalars(select(Usage).where(Usage.chat_id == chat["id"]))} \
            == {"local/rapide"}
        assert s.scalar(select(Chat).where(Chat.id == chat["id"])).model is None
        assert not s.scalar(select(ToolCallLog).where(ToolCallLog.chat_id == chat["id"])).ok


def test_a_chat_outlives_its_agent_and_others_agents_are_refused():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    agent = alice.post("/api/v1/agents", json={"name": "Éphémère"}).json()
    assert bob.post("/api/v1/chats", json={"agent_id": agent["id"]}).status_code == 404
    chat = alice.post("/api/v1/chats", json={"agent_id": agent["id"]}).json()
    alice.delete(f"/api/v1/agents/{agent['id']}")
    assert alice.get(f"/api/v1/chats/{chat['id']}").json()["chat"]["agent_id"] is None
    evs = events(alice.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Toujours là ?"}))
    assert evs[-1][0] == "done"


def test_a_provided_agent_whose_model_left_the_config_falls_back():
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    foncier = _provided(c)[1]
    with db.session() as s:
        s.get(Agent, foncier["id"]).model = "parti/modele"
        s.commit()
    chat = c.post("/api/v1/chats", json={"agent_id": foncier["id"]}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Un terrain ?"}))
    assert evs[-1][0] == "done"
    assert "L'Analyste foncier" in fake.seen[0][0].content
    assert "dossier" in fake.offered[0] and "dpe" not in fake.offered[0]


GENERAL_SCRIPT = {
    "default": [{"text": "hors rôle"}],
    "roles": {
        "L'Agent général": [
            {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                {"agent": "conseiller-budget", "question": "Budget avec 3000 € net ?"},
                {"agent": "analyste-zone", "question": "Nancy ou Metz ?"}]}}]},
            {"text": "Synthèse : Le Conseiller budget et L'Analyste de zone."},
        ],
        "Le Conseiller budget": [
            {"tool_calls": [{"name": "borrowing_capacity",
                             "arguments": {"income_monthly": 3000, "rate_pct": 3}}]},
            {"text": "Environ 250 000 €."},
        ],
        # Injected: the specialist tries a paid search; its policy refuses it.
        "L'Analyste de zone": [
            {"tool_calls": [{"name": "search", "arguments": {"query": "Nancy"}}]},
            {"text": "Nancy est moins chère."},
        ],
    },
}


def _general_chat(c, script=GENERAL_SCRIPT):
    general = next(a for a in _provided(c) if a["name"] == "L'Agent général")
    assert general["tools"] == ["consult_agents"]
    return c.post("/api/v1/chats", json={"agent_id": general["id"]}).json()


def test_the_general_agent_consults_specialists_and_synthesises(monkeypatch):
    from arpent.assistant import service
    monkeypatch.setattr(service, "paid_allowed", lambda db, chat: True)  # even for an admin
    app, fake = app_with(GENERAL_SCRIPT)
    c = login(app, "a@x.fr", admin=True)
    chat = _general_chat(c)
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Où acheter ?"}))
    assert evs[-1] == ("done", {"text": "Synthèse : Le Conseiller budget et L'Analyste de zone."})
    # The general agent itself is offered no MCP tool, only the consultation.
    assert [n for n in fake.offered[0] if n not in SITE_TOOLS] == ["consult_agents"]
    end = next(d for e, d in evs if e == "tool_end")
    assert end["name"] == "consult_agents" and end["ok"]
    result = next(m for m in fake.seen[-1] if m.role == "tool").content
    answers = {a["agent"]: a for a in json.loads(result)["answers"]}
    assert answers["Le Conseiller budget"] == {
        "agent": "Le Conseiller budget", "ok": True, "answer": "Environ 250 000 €.", "tools": ["borrowing_capacity"]}
    assert answers["L'Analyste de zone"]["tools"] == ["search"]
    # Each specialist had its own role and tools — never a paid one.
    by_role = {m[0].content.split("# Ton rôle : ")[1].split("\n")[0]: offered
               for m, offered in zip(fake.seen, fake.offered, strict=True)}
    assert "borrowing_capacity" in by_role["Le Conseiller budget"]
    assert "dpe" not in by_role["Le Conseiller budget"]
    assert not {"search", "get_listing", "consult_agents"} & set(by_role["L'Analyste de zone"])
    zone_tool = next(m for ms in fake.seen for m in ms
                     if m.role == "tool" and "search" in m.content and "payant" in m.content)
    assert "non autorisé" in zone_tool.content
    # The sub-agents' tokens are counted on the chat (1 + 2×2 model calls).
    with db.session() as s:
        from arpent.appdb.models import Usage
        assert len(s.scalars(select(Usage).where(Usage.chat_id == chat["id"])).all()) == 6


def test_the_general_agent_is_capped():
    import asyncio

    from arpent.assistant import council
    from arpent.assistant.providers.fake import FakeProvider

    box = council.Council(FakeProvider([]), tools=None, exists=lambda ids: set())  # type: ignore[arg-type]
    too_many = {"consultations": [{"agent": s.slug, "question": "?"} for s in agents.SEED[:4]]}
    for args, why in ((too_many, "au plus 3"), ({"consultations": []}, "au moins"),
                      ({"consultations": [{"agent": "agent-general", "question": "?"}]}, "inconnu"),
                      ({"consultations": [{"agent": "analyste-zone", "question": " "}]}, "vide"),
                      ({"consultations": [{"agent": "analyste-zone", "question": "a"}] * 2},
                       "deux fois")):
        text, evs = asyncio.run(box.consult(args))
        assert why in text and evs == []


def test_the_consultation_is_described_to_the_model_word_for_word():
    from arpent.assistant import council

    tool = council.consult_agents()
    assert tool.name == "consult_agents"
    assert tool.description.startswith(
        "Pose une question à 1 à 3 agents spécialisés du site, en parallèle, et renvoie leurs "
        "réponses. Eux seuls ont les données et les calculateurs : tout chiffre (crédit, budget, "
        f"prix, rendement) passe par eux. {council.MAX_ROUNDS} appels au plus par question. "
        "Agents :\n- ")
    assert tool.input_schema == {
        "type": "object",
        "properties": {"consultations": {
            "type": "array", "minItems": 1, "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "agent": {"type": "string", "enum": [s.slug for s in agents.offered()]},
                    "question": {"type": "string", "maxLength": 2000,
                                 "description": "question autonome, avec le lieu, le budget, etc."}},
                "required": ["agent", "question"]}}},
        "required": ["consultations"]}


def test_the_general_agent_delegates_every_sum():
    """It holds no calculator: its prompt sends a loan to the budget adviser instead of
    describing `borrowing_capacity`, which it could not call and would do by hand."""
    from arpent.assistant import council, service

    general = next(a for a in agents.PROVIDED if a.slug == "agent-general")
    budget = agents.specialist("conseiller-budget")
    assert budget is not None and "borrowing_capacity" in budget.tools
    row = Agent(slug=general.slug, owner_id=None, name=general.name,
                instructions=agents.instructions(general))
    prompt = service.system_prompt(row)
    assert "consulte conseiller-budget" in prompt and "DÉLÉGUER" in prompt
    assert "borrowing_capacity" not in prompt and "dossier" not in prompt
    assert "pure conversation" not in prompt  # no more « answer it yourself » loophole
    # A specialist keeps the tool guide, and the rule that names its calculator.
    assert ("de cash-flow de tête : borrowing_capacity / rent_capacity / rental_cashflow "
            "(sans loyer dans l'annonce : rent_estimate d'abord).\n"
            in council.system_prompt(budget))
    # The consultation says who holds which calculator.
    line = next(x for x in council.consult_agents().description.splitlines()
                if x.startswith("- conseiller-budget"))
    assert "borrowing_capacity" in line and "rent_capacity" in line


ROUNDS_SCRIPT = {
    "default": [{"text": "hors rôle"}],
    "roles": {
        "L'Agent général": [
            {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                {"agent": "chasseur-affaires", "question": "Une maison sous le marché à Metz ?"}]}}]},
            {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                {"agent": "conseiller-budget", "question": "250 000 € avec 3000 € net ?"}]}}]},
            {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                {"agent": "analyste-zone", "question": "Et Nancy ?"}]}}]},
            {"text": "Synthèse."},
        ],
        "Le Chasseur d'affaires": [{"text": "Une à 250 000 €."}],
        "Le Conseiller budget": [{"text": "Finançable sur 25 ans."}],
        "L'Analyste de zone": [{"text": "jamais consulté"}],
    },
}


def test_the_general_agent_may_consult_a_second_round_not_a_third():
    app, fake = app_with(ROUNDS_SCRIPT)
    c = login(app, "a@x.fr")
    chat = _general_chat(c)
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Metz ?"}))
    assert evs[-1] == ("done", {"text": "Synthèse."})
    ends = [d for e, d in evs if e == "tool_end"]
    assert [d["ok"] for d in ends] == [True, True, False]
    assert "déjà 2 consultations" in ends[2]["preview"]
    roles = {m[0].content.split("# Ton rôle : ")[1].split("\n")[0] for m in fake.seen}
    assert "L'Analyste de zone" not in roles  # the third round ran nobody


def test_the_ads_a_specialist_presented_reach_the_general_agents_card():
    script = {
        "default": [{"text": "hors rôle"}],
        "roles": {
            "L'Agent général": [
                {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                    {"agent": "chasseur-affaires", "question": "Une affaire à Nancy ?"}]}}]},
                {"text": "Synthèse : une affaire."},  # and no present_listings
            ],
            "Le Chasseur d'affaires": [
                # A chart stays inside the consultation: only ads and a cash-flow go out.
                {"tool_calls": [{"name": "present_chart", "arguments": {
                    "title": "Prix", "kind": "bar", "labels": ["a1"],
                    "series": [{"name": "Prix", "values": [1]}], "source": "cache"}}]},
                {"tool_calls": [{"name": "present_listings", "arguments": {
                    "title": "Affaires", "listing_ids": ["a1"]}}]},
                {"text": "a1, décote de 20 %."},
            ],
        },
    }
    app, fake = app_with(script)
    c = login(app, "a@x.fr")
    chat = _general_chat(c)
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Nancy ?"}))
    result = json.loads(next(m for m in fake.seen[-1] if m.role == "tool").content)
    assert result["answers"][0]["presented"] == ["a1"]
    assert "cashflow_shown" not in result["answers"][0]
    # The specialist's own card stays inside the consultation; the general agent's goes out.
    blocks = [d for t, d in evs if t == "ui_block"]
    assert [b["listing_ids"] for b in blocks] == [["a1"]]
    assert [t for t, _ in evs][-2:] == ["ui_block", "done"]


def test_the_cashflow_a_specialist_computed_reaches_the_person():
    script = {
        "default": [{"text": "hors rôle"}],
        "roles": {
            "L'Agent général": [
                {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
                    {"agent": "conseiller-budget", "question": "Cash-flow du F2 ?"}]}}]},
                {"text": "Avis : à écarter."},
            ],
            "Le Conseiller budget": [
                {"tool_calls": [{"name": "present_cashflow", "arguments": {
                    "title": "Cash-flow du F2",
                    "rentals": [{"label": "F2", "price": 44500, "rent_monthly": 460}]}}]},
                {"text": "−29 € par mois après impôt."},
            ],
        },
    }
    app, fake = app_with(script)
    c = login(app, "a@x.fr")
    chat = _general_chat(c)
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Cash-flow ?"}))
    result = json.loads(next(m for m in fake.seen[-1] if m.role == "tool").content)
    assert result["answers"][0]["cashflow_shown"] == "carte de cash-flow affichée à l'utilisateur"
    blocks = [d for t, d in evs if t == "ui_block"]
    assert [(b["type"], b["title"]) for b in blocks] == [("cashflow", "Cash-flow du F2")]
    stored = c.get(f"/api/v1/chats/{chat['id']}").json()
    assert any(b.get("type") == "cashflow" for m in stored["messages"] for b in m["blocks"])
