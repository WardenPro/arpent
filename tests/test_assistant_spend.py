"""Chaque appel au modèle est imputé à l'agent qui l'a fait, et à un spécialiste consulté
plutôt qu'à l'agent général qui le consulte. Un run se mesure par ses appels : ceux de
sa conversation jusqu'à sa fin, pas une relance écrite après."""
from __future__ import annotations

from sqlalchemy import select

from mcp_scraper.appdb import accounts, db
from mcp_scraper.appdb.models import Agent, AgentRun, Chat, Usage
from mcp_scraper.assistant import runs

from .test_api_chats import app_with, login

CONSULTE = {
    "default": [
        {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
            {"agent": "analyste-foncier", "question": "Ce terrain à Fessy : risques ?"}]}}]},
        {"text": "Synthèse."},
    ],
    "roles": {"L'Analyste foncier": [{"text": "Risque faible."}]},
}


async def test_a_run_is_charged_to_the_agent_that_answered_in_its_conversation():
    app, _ = app_with([{"text": "Voici le dossier."}])
    c = login(app, "a@x.fr")
    agent_id = c.get("/api/v1/agents").json()[0]["id"]
    run = c.post(f"/api/v1/agents/{agent_id}/runs", json={"question": "Dossier sur Nancy ?"}).json()
    with db.session() as s:
        run_id = runs.claim(s)
    assert await runs.execute(app.state.assistant, run_id) == "done"

    with db.session() as s:
        rows = list(s.scalars(select(Usage).where(Usage.chat_id == run["chat_id"])))
    assert rows and {r.agent_id for r in rows} == {agent_id}


async def test_a_consulted_specialist_is_charged_for_its_own_calls():
    app, _ = app_with(CONSULTE)
    c = login(app, "b@x.fr")
    general = c.get("/api/v1/agents").json()[0]["id"]
    run = c.post(f"/api/v1/agents/{general}/runs", json={"question": "Ce terrain vaut-il ?"}).json()
    with db.session() as s:
        run_id = runs.claim(s)
    assert await runs.execute(app.state.assistant, run_id) == "done"

    with db.session() as s:
        foncier = s.scalar(select(Agent.id).where(Agent.slug == "analyste-foncier"))
        rows = list(s.scalars(select(Usage).where(Usage.chat_id == run["chat_id"])
                              .order_by(Usage.id)))
    # Dans l'ordre des appels : le général demande, le spécialiste répond, le général conclut.
    assert [r.agent_id for r in rows] == [general, foncier, general]


def test_a_run_spends_its_own_calls_not_a_later_follow_up():
    with db.session() as s:
        user = accounts.create_user(s, "suivi@x.fr", "Suivi", "Suivi-cache-2026!")
        chat = Chat(user_id=user.id, title="Dossier")
        s.add(chat)
        s.flush()
        run = AgentRun(user_id=user.id, chat_id=chat.id, question="q", status="done",
                       created_at=100, finished_at=1_000)
        s.add(run)
        s.flush()
        s.add_all([
            Usage(user_id=user.id, chat_id=chat.id, model="m", input_tokens=1_000,
                  output_tokens=10, cache_read_tokens=600, cache_write_tokens=200,
                  cost_usd=0.01, at=900),  # pendant le run
            Usage(user_id=user.id, chat_id=chat.id, model="m", input_tokens=5_000,
                  output_tokens=50, cost_usd=0.2, at=2_000),  # une relance, après la fin
        ])
        s.commit()
        spent = runs.spend(s, [run])
        costs = runs.costs(s, [run])
    assert spent[run.id] == runs.Spend(calls=1, input_tokens=1_000, cache_read_tokens=600,
                                       cache_write_tokens=200, output_tokens=10, cost_usd=0.01)
    assert costs == {run.id: 0.01}
