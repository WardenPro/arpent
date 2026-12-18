"""Agent runs: queued by the API, answered by the worker into a conversation."""
from __future__ import annotations

import argparse

from sqlalchemy import select

from arpent.appdb import db
from arpent.appdb.models import AgentRun, ChatMessage
from arpent.assistant import runs
from arpent.worker import __main__ as worker_main

from .test_api_chats import app_with, login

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


def test_a_failing_model_ends_the_run_in_error():
    app, _ = app_with([{"error": "boom"}])
    c = login(app, "a@x.fr")
    run = _queue(c)
    with db.session() as s:
        run_id = runs.claim(s)
    assert _await(runs.execute(app.state.assistant, run_id)) == "error"
    assert c.get(f"/api/v1/runs/{run['id']}").json()["error"]


def test_a_run_left_running_by_a_dead_worker_is_ended_not_replayed():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    run = _queue(c)
    with db.session() as s:
        runs.claim(s, at=1000)
        assert runs.sweep(s, at=1000 + runs.RUN_TIMEOUT_S) == 0
        assert runs.sweep(s, at=1000 + runs.RUN_TIMEOUT_S + 61) == 1
        assert runs.claim(s) is None
    got = c.get(f"/api/v1/runs/{run['id']}").json()
    assert got["status"] == "error" and "interrompu" in got["error"]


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
    import asyncio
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
