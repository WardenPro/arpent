"""Agent runs: queued by the API, answered by the worker into a conversation."""
from __future__ import annotations

import argparse
import asyncio

import pytest
from sqlalchemy import select

from arpent.api import ratelimit
from arpent.appdb import db
from arpent.appdb.models import AgentRun, Chat, ChatMessage, Usage, User
from arpent.assistant import loop, runs
from arpent.worker import __main__ as worker_main

from .test_api_chats import app_with, login
from .test_appdb import GUARD_S

SCRIPT = [{"text": "Voici le dossier."}]


def _agent_id(c):
    return c.get("/api/v1/agents").json()[0]["id"]


def _queue(c, question="Dossier complet sur Nancy ?"):
    r = c.post(f"/api/v1/agents/{_agent_id(c)}/runs", json={"question": question})
    assert r.status_code == 202, r.text
    return r.json()


def test_a_run_is_queued_then_answered_in_its_own_conversation():
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    run = _queue(c)
    assert run["status"] == "queued" and run["chat_id"]
    assert c.get(f"/api/v1/chats/{run['chat_id']}").json()["chat"]["agent_id"] == run["agent_id"]

    with db.session() as s:
        run_id = runs.claim(s)
        assert run_id == run["id"] and runs.claim(s) is None  # taken once
    status = _await(runs.execute(app.state.assistant, run_id))
    assert status == "done"

    got = c.get(f"/api/v1/runs/{run['id']}").json()
    assert got["status"] == "done" and got["started_at"] and got["finished_at"]
    msgs = c.get(f"/api/v1/chats/{run['chat_id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[-1]["content"] == "Voici le dossier."
    assert [r["id"] for r in c.get("/api/v1/runs").json()] == [run["id"]]


def test_a_queued_question_keeps_the_model_it_was_asked_of():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    chosen = app.state.assistant.config.model_ids()[-1]
    r = c.post(f"/api/v1/agents/{_agent_id(c)}/runs",
               json={"question": "Et à Nancy ?", "model": chosen})
    assert r.status_code == 202, r.text
    with db.session() as s:
        run = s.get(AgentRun, r.json()["id"])
        # What the worker answers with, and what the conversation goes on with.
        assert (run.model, s.get(Chat, run.chat_id).model) == (chosen, chosen)


def test_runs_are_private_and_bounded():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    run = _queue(alice)
    assert bob.get(f"/api/v1/runs/{run['id']}").status_code == 404
    assert bob.get("/api/v1/runs").json() == []
    assert alice.post(f"/api/v1/agents/{'0' * 32}/runs", json={"question": "x"}).status_code == 404
    bad = alice.post(f"/api/v1/agents/{_agent_id(alice)}/runs",
                     json={"question": "x", "model": "nope/nope"})
    assert bad.status_code == 400
    for _ in range(runs.MAX_PENDING_PER_USER - 1):
        _queue(alice)
    r = alice.post(f"/api/v1/agents/{_agent_id(alice)}/runs", json={"question": "encore"})
    assert r.status_code == 429 and "attente" in r.json()["detail"]


def test_a_question_refused_before_it_is_queued_takes_no_place_in_the_message_limit(monkeypatch):
    monkeypatch.setattr(ratelimit.CHAT, "limit", 2)
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    url = f"/api/v1/agents/{_agent_id(c)}/runs"
    for _ in range(3):
        assert c.post(url, json={"question": "x", "model": "nope/nope"}).status_code == 400
    monkeypatch.setattr(runs, "MAX_PENDING_PER_USER", 1)
    assert c.post(url, json={"question": "une"}).status_code == 202
    queue_full = c.post(url, json={"question": "deux"})
    assert queue_full.status_code == 429 and "attente" in queue_full.json()["detail"]
    # That one was a message all the same: the limit is reached.
    over = c.post(url, json={"question": "trois"})
    assert over.status_code == 429 and over.json()["detail"].startswith("trop de messages")


def test_a_failing_model_ends_the_run_in_error():
    app, _ = app_with([{"error": "boom"}])
    c = login(app, "a@x.fr")
    run = _queue(c)
    with db.session() as s:
        run_id = runs.claim(s)
    assert _await(runs.execute(app.state.assistant, run_id)) == "error"
    assert c.get(f"/api/v1/runs/{run['id']}").json()["error"]


@pytest.fixture(params=["disabled", "deleted_chat", "quota"])
def blocked_run(request):
    reason = request.param
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    queued = _queue(c)
    if reason == "deleted_chat":
        assert c.delete(f"/api/v1/chats/{queued['chat_id']}").status_code == 204
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == "a@x.fr"))
        if reason == "disabled":
            user.disabled = True
        elif reason == "quota":
            user.quota_usd = 1
            s.add(Usage(user_id=user.id, model="m", cost_usd=1))
        s.commit()
        assert runs.claim(s) == queued["id"]
    return app.state.assistant, fake, queued["id"], reason


async def test_worker_rechecks_access_and_quota_after_waiting_in_the_queue(blocked_run):
    assistant, fake, run_id, reason = blocked_run
    assert await runs.execute(assistant, run_id) == "error"
    assert not fake.seen
    with db.session() as s:
        run = s.get(AgentRun, run_id)
        assert run.status == "error" and run.finished_at
        if reason == "quota":
            assert "quota du mois" in run.error
        else:
            assert run.error == "conversation ou compte supprimé"


async def test_a_stop_wins_over_a_concurrent_worker_refusal(blocked_run, monkeypatch):
    assistant, fake, run_id, _ = blocked_run
    finish = runs.finish

    def stop_then_finish(*args):
        with db.session() as other:
            assert runs.stop(other, run_id, at=12345)
        return finish(*args)

    monkeypatch.setattr(runs, "finish", stop_then_finish)
    assert await runs.execute(assistant, run_id) == "stopped"
    assert not fake.seen
    with db.session() as s:
        run = s.get(AgentRun, run_id)
        assert (run.status, run.finished_at, run.error) == ("stopped", 12345, None)


def test_stopping_one_run_preserves_other_runs_and_their_owners_quota():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    first = _queue(alice)["id"]
    with db.session() as s:
        assert runs.claim(s) == first
    second, other = _queue(alice)["id"], _queue(bob)["id"]
    with db.session() as s:
        a = s.get(AgentRun, first).user_id
        b = s.get(AgentRun, other).user_id
        assert (runs.pending(s, a), runs.pending(s, b)) == (2, 1)
        assert runs.stop(s, second, at=100)
        assert not runs.stop(s, second, at=101)
        assert (runs.pending(s, a), runs.pending(s, b)) == (1, 1)
        assert runs.stop(s, first)
        assert (runs.pending(s, a), runs.pending(s, b)) == (0, 1)
    with db.session() as s:
        assert s.get(AgentRun, second).finished_at == 100
        assert runs.claim(s) == other


async def test_worker_shutdown_propagates_cancellation_without_finishing_the_run(monkeypatch):
    app, _ = app_with(SCRIPT)
    run_id = _queue(login(app, "a@x.fr"))["id"]
    with db.session() as s:
        assert runs.claim(s) == run_id
    started = asyncio.Event()

    async def answering(*args, **kwargs):
        yield loop.LoopEvent("token", {"text": "Je regarde"})
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(runs.service, "answer", answering)
    task = asyncio.create_task(runs.execute(app.state.assistant, run_id))
    await asyncio.wait_for(started.wait(), GUARD_S)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with db.session() as s:
        assert s.get(AgentRun, run_id).status == "running"  # recovered by sweep


def test_a_failure_is_limited_to_its_run_and_the_first_300_characters():
    app, _ = app_with(SCRIPT)
    client = login(app, "a@x.fr")
    first = _queue(client)["id"]
    with db.session() as s:
        assert runs.claim(s) == first
    second = _queue(client)["id"]
    with db.session() as s:
        assert runs.finish(s, first, "é" * 300 + "!") == "error"
    with db.session() as s:
        assert s.get(AgentRun, first).error == "é" * 300
        assert s.get(AgentRun, second).status == "queued"


async def test_a_run_deleted_during_the_answer_stays_gone(monkeypatch):
    app, _ = app_with(SCRIPT)
    run_id = _queue(login(app, "a@x.fr"))["id"]
    with db.session() as s:
        assert runs.claim(s) == run_id

    async def answer(*args, **kwargs):
        with db.session() as other:
            other.delete(other.get(AgentRun, run_id))
            other.commit()
        yield loop.LoopEvent("done", {})

    monkeypatch.setattr(runs.service, "answer", answer)
    assert await runs.execute(app.state.assistant, run_id) == "gone"
    with db.session() as s:
        assert s.get(AgentRun, run_id) is None


def test_a_run_left_running_by_a_dead_worker_is_ended_not_replayed():
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    run = _queue(c)
    with db.session() as s:
        runs.claim(s, at=1000)
        assert s.get(AgentRun, run["id"]).alive_at == 1000
        assert runs.sweep(s, at=1000 + runs.DEAD_S) == 0
        # Alive, but past its time: ended all the same.
        runs.beat(run["id"], at=1000 + runs.RUN_TIMEOUT_S)
        assert runs.sweep(s, at=1000 + runs.RUN_TIMEOUT_S + 60) == 0
        runs.beat(run["id"], at=1000 + runs.RUN_TIMEOUT_S + 60)
        assert runs.sweep(s, at=1000 + runs.RUN_TIMEOUT_S + 61) == 1
        assert s.get(AgentRun, run["id"]).finished_at == 1000 + runs.RUN_TIMEOUT_S + 61
        assert runs.claim(s) is None
        assert runs.finish(s, run["id"], None) is None
    assert _await(runs.execute(app.state.assistant, run["id"])) == "error"
    assert not fake.seen
    got = c.get(f"/api/v1/runs/{run['id']}").json()
    assert got["status"] == "error" and got["error"] == runs.INTERRUPTED


def test_the_worker_drains_the_queue(monkeypatch):
    app, _ = app_with(SCRIPT * 3)
    c = login(app, "a@x.fr")
    ids = {_queue(c, f"Question {i}")["id"] for i in range(2)}
    monkeypatch.setattr(worker_main, "tick", lambda: None)
    monkeypatch.setattr(worker_main.service, "Assistant", lambda: app.state.assistant)
    args = argparse.Namespace(once=True, interval=900.0)
    assert _await(worker_main.serve(args)) == 0
    with db.session() as s:
        done = s.scalars(select(AgentRun.status).where(AgentRun.id.in_(ids))).all()
        assert done == ["done", "done"]
        assert s.scalar(select(ChatMessage.content).where(ChatMessage.role == "assistant"))


def test_runs_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("ARPENT_RUNS_CONCURRENCY", "0")
    assert worker_main.Runs(0).start_due() == 0


def _await(coro):
    return asyncio.run(coro)


def test_the_worker_reads_providers_again_once_the_file_changed(tmp_path, monkeypatch):
    import os

    path = tmp_path / "providers.yaml"
    monkeypatch.setenv("ARPENT_PROVIDERS", str(path))
    path.write_text("providers:\n  p:\n    type: fake\n    models:\n      a: {}\n", encoding="utf-8")
    pool = worker_main.Runs(1)
    first = pool.assistant
    assert first.config.model_ids() == ["p/a"]
    first.config.problems.append("kept while the file is unchanged")
    assert pool.assistant.config.problems == ["kept while the file is unchanged"]

    path.write_text("providers:\n  p:\n    type: fake\n    models:\n      b: {}\n", encoding="utf-8")
    os.utime(path, (1, 1))
    assert pool.assistant is first  # the same helper, its config read again
    assert first.config.model_ids() == ["p/b"]
    path.unlink()
    assert pool.assistant.config.model_ids() == []  # gone: no model, and a reason
