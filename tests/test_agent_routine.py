"""A scheduled agent run looks for what is NEW since its previous occurrence:
live on leboncoin when its owner may pay for it (the agent then also gets
`search`, even the general agent), in the cache's recent ads otherwise. The
ads it shows that appeared since become « Sélection IA » notifications."""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from arpent.appdb import db
from arpent.appdb.models import AgentRun, Notification, User
from arpent.assistant import agents, config, runs, schedules, service
from arpent.assistant.providers.fake import FakeProvider

from .test_api_chats import PROVIDERS, app_with, login, memory_tools
from .test_web import world  # noqa: F401 — fixture re-export
from .test_worker_alerts import HOUR, T0, listings  # noqa: F401 — fixture re-export

SHOW = [
    {"tool_calls": [{"name": "present_listings", "arguments": {
        "title": "Nouveautés à Nancy", "listing_ids": ["fresh", "old", "cut"]}}]},
    {"text": "Trois biens repérés, le premier est le plus intéressant."},
]


def _assistant(script):
    fake = FakeProvider(script)
    return service.Assistant(config=config.parse(PROVIDERS), provider_for=lambda s, m: fake,
                             tools=memory_tools, exists=lambda ids: set(ids)), fake


def _run(email, *, scheduled=True, general=True):
    """A queued run of the schedule, its previous occurrence due at T0."""
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == email))
        visible = agents.visible(s, user.id)
        agent = next(a for a in visible if agents.is_general(a) == general)
        if not scheduled:
            run = runs.open_run(s, user, agent, "Nouveaux biens à Nancy ?")
            s.commit()
            return run.id
        sched = schedules.create(s, user, agent, "Nouveaux biens à Nancy ?", None, (1,), "08:00",
                                 "Europe/Paris", at=T0 - 86400)
        runs.open_run(s, user, agent, "Nouveaux biens à Nancy ?", schedule_id=sched.id,
                      scheduled_for=T0)
        run = runs.open_run(s, user, agent, "Nouveaux biens à Nancy ?", schedule_id=sched.id,
                            scheduled_for=T0 + 3 * HOUR)
        s.commit()
        return run.id


def _execute(assistant, run_id):
    return asyncio.run(runs.execute(assistant, run_id))


def _picks():
    with db.session() as s:
        return [(n.kind, n.listing_id, n.search_name, n.search_id)
                for n in s.scalars(select(Notification).order_by(Notification.id))]


def test_an_admins_routine_searches_live_and_notifies_only_new_ads(listings, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service.brd_secrets, "search_ready", lambda: True)
    assistant, fake = _assistant(SHOW)
    app, _ = app_with(SHOW)
    login(app, "a@x.fr", admin=True)
    run_id = _run("a@x.fr")
    assert _execute(assistant, run_id) == "done"
    assert "search" in fake.offered[0]  # the general agent, given `search` for this run
    assert "search_cache" not in fake.offered[0]  # and nothing more than its own list
    system = fake.seen[0][0].content
    assert "# Tâche répétée" in system and "EN DIRECT" in system
    assert "Pour cette tâche tu disposes aussi de `search`" in system
    # Only « fresh » appeared after the previous occurrence (T0); « old » and
    # « cut » were already there.
    assert _picks() == [("ai_pick", "fresh", "Nouveaux biens à Nancy ?", None)]
    # The same occurrence answered again notifies nothing twice.
    with db.session() as s:
        run = s.get(AgentRun, run_id)
        assert runs.notify_picks(s, run, "x", ["fresh"], T0) == 0


def test_a_stop_accepted_just_before_finish_prevents_the_pick(listings, monkeypatch):  # noqa: F811
    assistant, _ = _assistant(SHOW)
    app, _ = app_with(SHOW)
    client = login(app, "a@x.fr")
    run_id = _run("a@x.fr")
    with db.session() as s:
        run = s.get(AgentRun, run_id)
        run.status = "running"
        chat_id = run.chat_id
        s.commit()
    finish = runs.finish

    def stop_then_finish(*args):
        assert client.post(f"/api/v1/chats/{chat_id}/stop").status_code == 204
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "stopped"
        return finish(*args)

    monkeypatch.setattr(runs, "finish", stop_then_finish)
    assert _execute(assistant, run_id) == "stopped"
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "stopped"
    assert _picks() == []


def test_a_failed_routine_never_notifies_a_partial_selection(listings):  # noqa: F811
    script = [SHOW[0], {"error": "interruption"}]
    assistant, fake = _assistant(script)
    app, _ = app_with(script)
    login(app, "a@x.fr")
    assert _execute(assistant, _run("a@x.fr")) == "error"
    assert len(fake.seen) == 2  # the model already presented the listings
    assert _picks() == []


def test_a_members_routine_reads_the_recent_ads_of_the_cache(listings, monkeypatch):  # noqa: F811
    # The clock of the later occurrence: the rule counts the days from T0 to now.
    monkeypatch.setattr(service, "now", lambda: T0 + 3 * HOUR)
    assistant, fake = _assistant(SHOW)
    app, _ = app_with(SHOW)
    login(app, "b@x.fr")
    run_id = _run("b@x.fr", general=False)
    assert _execute(assistant, run_id) == "done"
    assert "search" not in fake.offered[0]
    system = fake.seen[0][0].content
    assert "seen_days=1 :" in system and "EN DIRECT" not in system
    # Nobody asked it to remember anything: no tool writes the profile or keeps a file.
    assert not {"update_profile", "keep_document"} & set(fake.offered[0])
    assert [p[1] for p in _picks()] == ["fresh"]


def test_a_question_asked_by_hand_is_no_routine(listings, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service.brd_secrets, "search_ready", lambda: True)
    assistant, fake = _assistant(SHOW)
    app, _ = app_with(SHOW)
    login(app, "a@x.fr", admin=True)
    run_id = _run("a@x.fr", scheduled=False)
    assert _execute(assistant, run_id) == "done"
    assert "search" not in fake.offered[0]  # the general agent keeps its single tool
    assert {"update_profile", "keep_document"} <= set(fake.offered[0])  # a person asked
    assert "Tâche répétée" not in fake.seen[0][0].content
    assert _picks() == []


def test_a_first_occurrence_looks_back_a_week():
    run = AgentRun(id="r", schedule_id="s", scheduled_for=T0, created_at=T0)
    with db.session() as s:
        assert runs.routine_since(s, run) == T0 - runs.ROUTINE_FIRST_S


def test_the_rule_says_since_when_and_how_many_days():
    rule = service.routine_rule(service.Routine(T0 - 2 * 86400 - 60), live=False, delegate=True,
                                at=T0)
    assert "seen_days=3" in rule and "(demande-le aux agents que tu consultes)" in rule
    assert "search_cache (seen_days=2)" in service.routine_rule(
        service.Routine(T0 - 2 * 86400), live=True, delegate=False, at=T0)
