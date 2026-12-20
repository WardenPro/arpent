"""`GET /api/v1/admin/usage` : ce que l'assistant a coûté, par agent et par run."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from arpent.appdb import db, spend
from arpent.appdb.models import Agent, AgentRun, Chat, Usage, User, now

from .test_api_chats import app_with, login


def test_the_admin_sees_spend_per_agent_and_per_run_with_the_cache_rate():
    app, _ = app_with([{"text": "ok"}])
    admin = login(app, "admin@x.fr", admin=True)
    admin.get("/api/v1/agents")  # synchronise les agents fournis
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "admin@x.fr"))
        chasseur = s.scalar(select(Agent).where(Agent.slug == "chasseur-affaires"))
        chat = Chat(user_id=user.id, agent_id=chasseur.id, title="Dossier")
        s.add(chat)
        s.flush()
        run = AgentRun(user_id=user.id, agent_id=chasseur.id, chat_id=chat.id, question="q",
                       status="done", created_at=now(), finished_at=now() + 60)
        s.add(run)
        s.flush()
        s.add_all([
            Usage(user_id=user.id, chat_id=chat.id, model="m", input_tokens=1_000,
                  output_tokens=100, cache_read_tokens=600, cache_write_tokens=200,
                  cost_usd=0.010, agent_id=chasseur.id, at=now()),
            Usage(user_id=user.id, model="m", input_tokens=500, output_tokens=50,
                  cost_usd=0.002),  # sans agent : un chat sans agent, hors de tout run
        ])
        s.commit()
        run_id = run.id

    r = admin.get("/api/v1/admin/usage?days=30")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"]["calls"] == 2
    assert body["total"]["cache_rate"] == 600 / 1_500
    assert abs(body["total"]["cost_usd"] - 0.012) < 1e-9
    by_label = {line["label"]: line for line in body["agents"]}
    assert by_label["Le Chasseur d'affaires"]["cache_rate"] == 0.6
    assert by_label["Sans agent"]["calls"] == 1
    assert body["agents"][0]["label"] == "Le Chasseur d'affaires"  # le plus cher d'abord
    [shown] = body["runs"]
    assert shown["id"] == run_id and shown["status"] == "done"
    assert shown["label"] == "Le Chasseur d'affaires"
    assert shown["calls"] == 1 and shown["cache_rate"] == 0.6
    assert shown["cost_usd"] == pytest.approx(0.010)
    assert "question" not in shown  # aucune question de personne dans le rapport


def test_total_and_agent_spend_include_the_first_second_of_the_window():
    with db.session() as s:
        s.add_all(Usage(user_id="u", model="m", at=at, cost_usd=0.25)
                  for at in (999, 1000, 1001))
        s.flush()
        report = spend.report(s, since=1000)
    assert report.total.label == "Total"
    [unassigned] = report.agents
    for row in (report.total, unassigned):
        assert (row.calls, row.cost_usd) == (2, 0.50)


def test_members_are_refused_and_the_window_is_checked():
    app, _ = app_with([{"text": "ok"}])
    member = login(app, "membre@x.fr")
    assert member.get("/api/v1/admin/usage").status_code == 403
    admin = login(app, "admin2@x.fr", admin=True)
    assert admin.get("/api/v1/admin/usage?days=0").status_code == 422
    assert admin.get("/api/v1/admin/usage?days=367").status_code == 422
