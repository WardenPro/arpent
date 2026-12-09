"""Chaque appel au modèle est imputé à son run, à l'agent qui l'a fait, et à un
spécialiste consulté plutôt qu'à l'agent général qui le consulte."""
from __future__ import annotations

from sqlalchemy import select

from mcp_scraper.appdb import db
from mcp_scraper.appdb.models import Agent, Usage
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


async def test_a_run_is_charged_to_its_run_and_to_the_agent_that_answered():
    app, _ = app_with([{"text": "Voici le dossier."}])
    c = login(app, "a@x.fr")
    agent_id = c.get("/api/v1/agents").json()[0]["id"]
    run = c.post(f"/api/v1/agents/{agent_id}/runs", json={"question": "Dossier sur Nancy ?"}).json()
    with db.session() as s:
        run_id = runs.claim(s)
    assert await runs.execute(app.state.assistant, run_id) == "done"

    with db.session() as s:
        rows = list(s.scalars(select(Usage).where(Usage.chat_id == run["chat_id"])))
    assert rows
    assert {(r.run_id, r.agent_id) for r in rows} == {(run["id"], agent_id)}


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
