"""Agent schedules (assistant/schedules.py): the rhythm, one run per occurrence,
no catch-up after an outage, the quota and the queue applied as to a question
asked by hand, the API, and the worker answering a due schedule end to end."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from arpent.appdb import db
from arpent.appdb.models import Agent, AgentRun, AgentSchedule, Usage, User
from arpent.assistant import agents, runs, schedules
from arpent.worker import __main__ as worker_main

from .test_api_chats import app_with, login

SCRIPT = [{"text": "Voici le point."}]
PARIS = ZoneInfo("Europe/Paris")
ALL_DAYS = "1,2,3,4,5,6,7"
WEEK = 7 * 86400
T_CREATE = int(datetime(2026, 7, 5, 12, tzinfo=PARIS).timestamp())  # dimanche midi
MON = int(datetime(2026, 7, 6, 8, tzinfo=PARIS).timestamp())  # lundi 08:00, heure d'été
NEXT_MON = MON + WEEK


def utc(*args: int) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


def _schedule(s, email, *, days=(1,), clock="08:00", tz="Europe/Paris", at=T_CREATE):
    user = s.scalar(select(User).where(User.email == email))
    agent = agents.visible(s, user.id)[0]  # the provided agents are seeded on first read
    return schedules.create(s, user, agent, "Refais le point sur Nancy", None, days, clock, tz,
                            at=at)


def _await(coro):
    return asyncio.run(coro)


def no_models() -> list[str]:
    """No model configured: all a schedule that names none ever reads."""
    return []


def never() -> list[str]:
    raise AssertionError("the model configuration must not be read for this schedule")


# ----------------------------------------------------------------- the rhythm


def test_the_next_occurrence_is_the_next_local_time_in_its_zone():
    # Summer: 08:00 in Paris is 06:00 UTC; winter, 07:00 UTC.
    assert schedules.next_occurrence("1", "08:00", "Europe/Paris", T_CREATE) == MON
    assert schedules.next_occurrence("1", "08:00", "Europe/Paris", MON) == NEXT_MON
    winter = int(datetime(2026, 12, 6, 12, tzinfo=PARIS).timestamp())
    assert schedules.next_occurrence("1", "08:00", "Europe/Paris", winter) == utc(2026, 12, 7, 7)
    # In UTC the same Monday's 08:00 is still ahead of 06:00 UTC: it is the one.
    assert schedules.next_occurrence("1", "08:00", "UTC", MON) == utc(2026, 7, 6, 8)
    assert schedules.next_occurrence("1", "08:00", "UTC", utc(2026, 7, 6, 8)) == utc(2026, 7, 13, 8)


def test_the_next_occurrence_takes_the_nearest_of_several_weekdays():
    monday_nine = int(datetime(2026, 7, 6, 9, tzinfo=PARIS).timestamp())
    assert schedules.next_occurrence("1,3", "08:00", "Europe/Paris", monday_nine) == int(
        datetime(2026, 7, 8, 8, tzinfo=PARIS).timestamp())


def test_a_time_the_clocks_skip_comes_out_an_hour_later():
    # 29 March 2026: 02:00 becomes 03:00 in Paris, so 02:30 does not exist.
    after = int(datetime(2026, 3, 28, 12, tzinfo=PARIS).timestamp())
    skipped = schedules.next_occurrence(ALL_DAYS, "02:30", "Europe/Paris", after)
    assert skipped == utc(2026, 3, 29, 1, 30)  # 03:30 CEST, once, never 02:30
    assert schedules.next_occurrence(ALL_DAYS, "02:30", "Europe/Paris", skipped) == utc(
        2026, 3, 30, 0, 30)


def test_a_time_the_clocks_repeat_fires_once_a_day():
    # 25 October 2026: 02:30 happens twice in Paris. The first instance is the
    # occurrence; the second one must not be fired as well.
    before = int(datetime(2026, 10, 24, 12, tzinfo=PARIS).timestamp())
    first = schedules.next_occurrence(ALL_DAYS, "02:30", "Europe/Paris", before)
    assert first == utc(2026, 10, 25, 0, 30)
    assert schedules.next_occurrence(ALL_DAYS, "02:30", "Europe/Paris", first) == utc(
        2026, 10, 26, 1, 30)


def test_days_times_and_zones_are_checked_before_they_are_stored():
    assert schedules.parse_days([5, 1, 1, 3]) == "1,3,5"
    for bad in ([], [0], [8]):
        with pytest.raises(schedules.ScheduleError, match="lundi"):
            schedules.parse_days(bad)
    assert schedules.parse_clock("08:00") == "08:00"
    for bad in ("8:00", "24:00", "08:60", "8h"):
        with pytest.raises(schedules.ScheduleError, match="HH:MM"):
            schedules.parse_clock(bad)
    for bad in ("Mars/Olympus", "../etc/passwd", "", "Europe/" + "x" * 80):
        with pytest.raises(schedules.ScheduleError, match="Fuseau"):
            schedules.zone(bad)


# ---------------------------------------------------- one occurrence, one run


def test_an_occurrence_makes_one_queued_run_in_its_conversation():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
    with db.session() as s:
        assert schedules.fire_due(s, at=MON - 1, offered_models=no_models) == []  # not due yet
    with db.session() as s:
        made = schedules.fire_due(s, at=MON, offered_models=no_models)
    assert len(made) == 1
    with db.session() as s:  # a second poll, or a restarted worker, makes nothing
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
    with db.session() as s:
        run = s.get(AgentRun, made[0])
        assert run.status == "queued" and run.schedule_id == sid and run.scheduled_for == MON
        sched = s.get(AgentSchedule, sid)
        assert sched.next_run_at == NEXT_MON and sched.last_run_id == made[0]
        assert sched.last_fired_at == MON and sched.skipped is None

    run_id = made[0]
    with db.session() as s:
        assert runs.claim(s) == run_id
    assert _await(runs.execute(app.state.assistant, run_id)) == "done"
    got = c.get(f"/api/v1/runs/{run_id}").json()
    assert got["schedule_id"] == sid and got["scheduled_for"] == MON and got["status"] == "done"
    msgs = c.get(f"/api/v1/chats/{got['chat_id']}").json()["messages"]
    assert msgs[-1]["content"] == "Voici le point."


def test_after_an_outage_one_run_is_made_then_the_rhythm_resumes():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        _schedule(s, "a@x.fr")
    three_weeks_late = MON + 3 * WEEK + 3600  # Monday 09:00, three Mondays after the due one
    with db.session() as s:
        assert len(schedules.fire_due(s, at=three_weeks_late, offered_models=no_models)) == 1
    with db.session() as s:
        assert schedules.fire_due(s, at=three_weeks_late, offered_models=no_models) == []
    with db.session() as s:
        sched = s.scalars(select(AgentSchedule)).one()
        assert sched.next_run_at == MON + 4 * WEEK  # the next Monday, not the three missed ones
        assert s.scalar(select(func.count()).select_from(AgentRun)) == 1


def test_two_workers_racing_for_one_occurrence_make_one_run():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        sched = _schedule(s, "a@x.fr")
        stale = schedules.Due(id=sched.id, user_id=sched.user_id, agent_id=sched.agent_id,
                              question=sched.question, model=None, days=sched.days,
                              clock=sched.at_time, tz=sched.tz, occurrence=MON)
    with db.session() as s:  # the first worker fires it…
        assert len(schedules.fire_due(s, at=MON, offered_models=no_models)) == 1
    with db.session() as s:  # …and the second, which read the row before, finds it moved on
        assert schedules._fire(s, stale, MON, no_models) is None
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(AgentRun)) == 1


def test_the_unique_occurrence_is_the_last_line_of_defence():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        sched = _schedule(s, "a@x.fr")
        # A run for this occurrence that the schedule does not know of yet.
        s.add(AgentRun(user_id=sched.user_id, agent_id=sched.agent_id, question="déjà faite",
                       status="done", schedule_id=sched.id, scheduled_for=MON))
        s.commit()
    with db.session() as s:  # a run for this occurrence exists: the insert is refused, nothing doubles
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(AgentRun)) == 1


def test_a_database_busy_during_a_fire_leaves_the_occurrence_for_the_next_pass(monkeypatch):
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        _schedule(s, "a@x.fr")
    real = schedules._fire
    calls = []

    def busy_once(session, due, at, offered):
        calls.append(due.id)
        if len(calls) == 1:
            raise OperationalError("UPDATE", {}, Exception("database is locked"))
        return real(session, due, at, offered)

    monkeypatch.setattr(schedules, "_fire", busy_once)
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
    with db.session() as s:
        assert len(schedules.fire_due(s, at=MON, offered_models=no_models)) == 1  # the next pass makes it
    assert len(calls) == 2


def test_a_paused_schedule_fires_nothing_and_resumes_from_now():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
    assert c.patch(f"/api/v1/schedules/{sid}", json={"active": False}).json()["next_run_at"] is None
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
        sched = s.get(AgentSchedule, sid)
        schedules.resume(s, sched, at=MON + 3 * WEEK + 3600)  # back on, after three missed Mondays
        assert sched.active and sched.next_run_at == MON + 4 * WEEK
    with db.session() as s:
        schedules.resume(s, s.get(AgentSchedule, sid), at=MON)  # already active: unchanged
        assert s.get(AgentSchedule, sid).next_run_at == MON + 4 * WEEK


# ------------------------------------------------- quota, queue and account


def test_an_occurrence_over_the_monthly_quota_makes_no_run_and_says_why():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        user.quota_usd = 0.01
        s.add(Usage(user_id=user.id, model="m", input_tokens=1, output_tokens=1, cost_usd=0.02,
                    at=MON - 3600))
        s.commit()
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
    with db.session() as s:
        sched = s.get(AgentSchedule, sid)
        assert sched.skipped == schedules.SKIP_QUOTA and sched.next_run_at == NEXT_MON
        assert s.scalar(select(func.count()).select_from(AgentRun)) == 0
    [skipped] = c.get("/api/v1/schedules").json()
    assert skipped["skipped"] == schedules.SKIP_QUOTA and skipped["last_fired_at"] == MON
    with db.session() as s:  # the quota is raised: the next occurrence runs, and the note goes
        s.get(User, user.id).quota_usd = 5
        s.commit()
    with db.session() as s:
        assert len(schedules.fire_due(s, at=NEXT_MON, offered_models=no_models)) == 1
    with db.session() as s:
        sched = s.get(AgentSchedule, sid)
        assert sched.skipped is None and sched.last_run_id is not None
    [resumed] = c.get("/api/v1/schedules").json()
    assert resumed["skipped"] is None and resumed["last_fired_at"] == NEXT_MON


def test_an_occurrence_waits_when_five_questions_are_already_queued():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        agent = agents.visible(s, user.id)[0]
        for i in range(runs.MAX_PENDING_PER_USER):
            runs.enqueue(s, user, agent, f"question {i}")
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
        assert s.get(AgentSchedule, sid).skipped == schedules.SKIP_QUEUE


def test_a_disabled_account_makes_no_run():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
        s.scalar(select(User).where(User.email == "a@x.fr")).disabled = True
        s.commit()
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=no_models) == []
        assert s.get(AgentSchedule, sid).skipped == schedules.SKIP_DISABLED


def test_a_run_costs_its_own_model_calls_not_the_follow_ups_in_its_conversation():
    app, _ = app_with(SCRIPT)
    login(app, "c@x.fr")
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "c@x.fr"))
        done = runs.open_run(s, user, None, "Question")
        done.finished_at = 1000
        s.add_all([Usage(user_id=user.id, chat_id=done.chat_id, model="m", input_tokens=1,
                         output_tokens=1, cost_usd=0.5, at=900),
                   Usage(user_id=user.id, chat_id=done.chat_id, model="m", input_tokens=1,
                         output_tokens=1, cost_usd=0.25, at=2000)])  # a follow-up, later
        running = runs.open_run(s, user, None, "En cours")
        running.started_at = 1
        s.add(Usage(user_id=user.id, chat_id=running.chat_id, model="m", input_tokens=1,
                    output_tokens=1, cost_usd=0.1, at=2000))
        silent = runs.open_run(s, user, None, "Sans appel")
        s.commit()
        assert runs.costs(s, [done, running, silent]) == {done.id: 0.5, running.id: 0.1}
        assert runs.costs(s, []) == {}


# ---------------------------------------------------------------- the API


def test_the_api_creates_lists_pauses_and_deletes_a_schedule():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    agent = c.get("/api/v1/agents").json()[0]
    body = {"agent_id": agent["id"], "question": "Refais le point sur Nancy",
            "days": [3, 1], "time": "08:00"}
    r = c.post("/api/v1/schedules", json=body)
    assert r.status_code == 201, r.text
    sched = r.json()
    assert sched["days"] == [1, 3] and sched["time"] == "08:00" and sched["tz"] == "Europe/Paris"
    assert sched["active"] and sched["last_run"] is None
    assert sched["agent_name"] == agent["name"] and sched["agent_name"]
    assert datetime.fromtimestamp(sched["next_run_at"], PARIS).isoweekday() in (1, 3)
    assert datetime.fromtimestamp(sched["next_run_at"], PARIS).hour == 8
    sid = sched["id"]

    assert [s["id"] for s in c.get("/api/v1/schedules").json()] == [sid]
    paused = c.patch(f"/api/v1/schedules/{sid}", json={"active": False}).json()
    assert paused["active"] is False and paused["next_run_at"] is None
    resumed = c.patch(f"/api/v1/schedules/{sid}", json={"active": True}).json()
    assert resumed["active"] and resumed["next_run_at"] is not None

    assert c.get(f"/api/v1/schedules/{sid}/runs").json() == []
    assert c.delete(f"/api/v1/schedules/{sid}").status_code == 204
    assert c.get("/api/v1/schedules").json() == []


def test_schedules_keep_their_own_last_run_and_cost_in_display_order():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        first, second = agents.visible(s, user.id)[:2]
        a, b = [schedules.create(s, user, agent, "Point", None, [1], "08:00", "Europe/Paris", at=T_CREATE)
                for agent in (first, second)]
        latest = _schedule(s, "a@x.fr", days=(2,), at=T_CREATE + 1)
        latest.last_run_id = "0" * 32  # the previous run no longer exists
        s.commit()
        schedules.fire_due(s, at=MON, offered_models=no_models)
        s.refresh(a)
        run = s.get(AgentRun, a.last_run_id)
        s.add(Usage(user_id=user.id, chat_id=run.chat_id, model="m", cost_usd=0.25))
        s.commit()

    rows = c.get("/api/v1/schedules").json()
    assert [r["id"] for r in rows] == [latest.id, *sorted([a.id, b.id])]
    assert rows[0]["last_run"] is None
    by_id = {r["id"]: r for r in rows}
    for sched, agent, cost in [(a, first, 0.25), (b, second, None)]:
        assert by_id[sched.id]["agent_name"] == agent.name
        last = by_id[sched.id]["last_run"]
        assert last["schedule_id"] == sched.id and last["cost_usd"] == cost
        assert c.patch(f"/api/v1/schedules/{sched.id}", json={"active": False}).json()["last_run"] == last


def test_a_schedule_is_private_and_its_input_is_checked():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    agent_id = alice.get("/api/v1/agents").json()[0]["id"]
    good = {"agent_id": agent_id, "question": "Point", "days": [1], "time": "08:00"}
    sid = alice.post("/api/v1/schedules", json=good).json()["id"]

    assert bob.get("/api/v1/schedules").json() == []
    assert bob.patch(f"/api/v1/schedules/{sid}", json={"active": False}).status_code == 404
    assert bob.delete(f"/api/v1/schedules/{sid}").status_code == 404
    assert bob.get(f"/api/v1/schedules/{sid}/runs").status_code == 404
    assert alice.post("/api/v1/schedules", json={**good, "agent_id": "0" * 32}).status_code == 404

    cases = [
        ({**good, "days": []}, 422),
        ({**good, "days": [8]}, 400),
        ({**good, "time": "25:00"}, 422),
        ({**good, "tz": "Mars/Olympus"}, 400),
        ({**good, "question": "   "}, 400),
        ({**good, "question": "x" * 4001}, 422),
        ({**good, "model": "nope/nope"}, 400),
    ]
    for payload, status in cases:
        r = alice.post("/api/v1/schedules", json=payload)
        assert r.status_code == status, (payload, r.text)


def test_the_caps_bound_the_active_schedules_and_the_table():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    agent_id = c.get("/api/v1/agents").json()[0]["id"]
    body = {"agent_id": agent_id, "question": "Point", "days": [1], "time": "08:00"}
    ids = [c.post("/api/v1/schedules", json=body).json()["id"]
           for _ in range(schedules.MAX_ACTIVE)]
    refused = c.post("/api/v1/schedules", json=body)
    assert refused.status_code == 400 and "actives" in refused.json()["detail"]
    assert c.patch(f"/api/v1/schedules/{ids[0]}", json={"active": False}).status_code == 200
    extra = c.post("/api/v1/schedules", json=body)  # a pause frees a slot
    assert extra.status_code == 201
    assert c.patch(f"/api/v1/schedules/{ids[0]}", json={"active": True}).status_code == 400

    # Up to the total: paused ones count too, so the table has a ceiling.
    for sid in [*ids, extra.json()["id"]]:
        c.patch(f"/api/v1/schedules/{sid}", json={"active": False})
    while len(c.get("/api/v1/schedules").json()) < schedules.MAX_SCHEDULES:
        sid = c.post("/api/v1/schedules", json=body).json()["id"]
        c.patch(f"/api/v1/schedules/{sid}", json={"active": False})
    over = c.post("/api/v1/schedules", json=body)
    assert over.status_code == 400 and str(schedules.MAX_SCHEDULES) in over.json()["detail"]


def test_deleting_a_schedule_keeps_the_answers_it_made():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        sid = _schedule(s, "a@x.fr").id
    with db.session() as s:
        run_id = schedules.fire_due(s, at=MON, offered_models=no_models)[0]
    assert len(c.get(f"/api/v1/schedules/{sid}/runs").json()) == 1
    assert c.delete(f"/api/v1/schedules/{sid}").status_code == 204
    got = c.get(f"/api/v1/runs/{run_id}").json()
    assert got["schedule_id"] is None and got["scheduled_for"] == MON


def test_a_due_schedule_is_answered_by_the_worker_end_to_end(monkeypatch):
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    with db.session() as s:
        _schedule(s, "a@x.fr")  # due since 2026: the worker, running now, finds it due
    monkeypatch.setattr(worker_main, "tick", lambda: None)
    monkeypatch.setattr(worker_main.service, "Assistant", lambda: app.state.assistant)
    assert _await(worker_main.serve(argparse.Namespace(once=True, interval=900.0))) == 0
    with db.session() as s:
        run = s.scalars(select(AgentRun).where(AgentRun.schedule_id.is_not(None))).one()
        assert run.status == "done"
        chat_id = run.chat_id
    listed = c.get("/api/v1/schedules").json()[0]
    assert listed["last_run"]["id"] == run.id and listed["last_run"]["status"] == "done"
    assert c.get(f"/api/v1/chats/{chat_id}").json()["messages"][-1]["content"] == "Voici le point."


def test_a_schedule_runs_with_the_persons_own_agent():
    app, _ = app_with(SCRIPT)
    alice = login(app, "a@x.fr")
    mine = alice.post("/api/v1/agents", json={"name": "Chasseur"}).json()["id"]
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        schedules.create(s, user, agents.get_visible(s, user.id, mine), "Point", None,
                         [1], "08:00", "Europe/Paris", at=T_CREATE)
    with db.session() as s:
        assert len(schedules.fire_due(s, at=MON, offered_models=never)) == 1
    with db.session() as s:
        assert s.scalar(select(AgentRun.agent_id)) == mine


def test_an_occurrence_is_skipped_when_its_agent_is_no_longer_the_persons_to_use():
    app, _ = app_with(SCRIPT)
    alice = login(app, "a@x.fr")
    login(app, "b@x.fr")
    mine = alice.post("/api/v1/agents", json={"name": "Chasseur"}).json()["id"]
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        sid = schedules.create(s, user, agents.get_visible(s, user.id, mine), "Point", None,
                               [1], "08:00", "Europe/Paris", at=T_CREATE).id
        # The agent changes hands: Alice's schedule must not go on using it.
        s.get(Agent, mine).owner_id = s.scalar(select(User.id).where(User.email == "b@x.fr"))
        s.commit()
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=never) == []
    with db.session() as s:
        sched = s.get(AgentSchedule, sid)
        assert sched.skipped == schedules.SKIP_AGENT and sched.next_run_at == NEXT_MON
        assert s.scalar(select(func.count()).select_from(AgentRun)) == 0


def test_an_occurrence_is_skipped_when_its_model_is_no_longer_configured():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        sid = schedules.create(s, user, agents.visible(s, user.id)[0], "Point", "gone/model",
                               [1], "08:00", "Europe/Paris", at=T_CREATE).id
    with db.session() as s:
        assert schedules.fire_due(s, at=MON, offered_models=lambda: ["local/rapide"]) == []
    with db.session() as s:
        sched = s.get(AgentSchedule, sid)
        assert sched.skipped == schedules.SKIP_MODEL and sched.next_run_at == NEXT_MON
    with db.session() as s:  # back in the configuration: the next occurrence runs on it
        made = schedules.fire_due(s, at=NEXT_MON, offered_models=lambda: ["gone/model"])
        assert len(made) == 1 and s.get(AgentRun, made[0]).model == "gone/model"


def test_a_schedule_naming_no_model_reads_no_configuration():
    app, _ = app_with(SCRIPT)
    login(app, "a@x.fr")
    with db.session() as s:
        _schedule(s, "a@x.fr")
    with db.session() as s:
        assert len(schedules.fire_due(s, at=MON, offered_models=never)) == 1

