"""A turn outlives the page: leave mid-answer, come back to « réfléchit
depuis … » and then to the answer (assistant/turns.py)."""
from __future__ import annotations

import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event as db_event, select, update
from sqlalchemy.exc import IntegrityError

from arpent.api import main
from arpent.appdb import db
from arpent.appdb.models import AgentRun, Chat, ChatMessage
from arpent.assistant import config, loop, runs, service, turns
from arpent.assistant.providers.base import Done, Message, TextDelta, ToolCall, Usage

from .test_api_chats import ALONE, PROVIDERS, login, memory_tools
from .test_appdb import GUARD_S, _hold_until_all_write, _start_and_join


class Slow:
    """Says a word, waits `delay` (and for `until`, if given), then finishes its answer."""

    def __init__(self, delay: float, until: threading.Event | None = None) -> None:
        self.delay = delay
        self.until = until

    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        yield TextDelta("Je regarde")
        await asyncio.sleep(self.delay)
        if self.until is not None and not await asyncio.to_thread(self.until.wait, GUARD_S):
            raise AssertionError("nobody let the answer finish")  # an `error` in the stream
        yield TextDelta(" : voici le dossier.")
        yield Usage(10, 5)
        yield Done("end")


# Longer than any guard: an answer or a look that never comes by itself in a test.
NEVER_S = 3600.0


def app_with(delay: float, timeout: float | None = None,
             until: threading.Event | None = None):
    app = main.create_app()
    app.state.assistant = service.Assistant(
        config=config.parse(PROVIDERS), provider_for=lambda spec, model: Slow(delay, until),
        tools=memory_tools, exists=lambda ids: set())
    if timeout is not None:
        app.state.turns = turns.Turns(timeout=timeout)
    return app


def _wait(c: TestClient, chat_id: str, until=lambda d: d["pending"] is None, seconds=GUARD_S):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        detail = c.get(f"/api/v1/chats/{chat_id}").json()
        if until(detail):
            return detail
        time.sleep(0.05)
    raise AssertionError("the turn never ended")


def test_leaving_mid_answer_does_not_stop_it():
    app = app_with(delay=0.3)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    async def leave_after_the_first_word():
        pool = turns.Turns()
        with db.session() as s:
            run = turns.begin(s, s.get(Chat, chat_id), "Dossier complet ?", None)
        follower = pool.start(app.state.assistant, run.id, run.user_id, chat_id,
                              "Dossier complet ?", None, [])
        reading = follower.events()
        first = await reading.__anext__()
        await reading.aclose()          # the browser went away
        assert first.data["text"] == "Je regarde" and pool.tasks
        with db.session() as s:
            assert turns.pending(s, chat_id).status == "running"
        await asyncio.gather(*pool.tasks)

    asyncio.run(asyncio.wait_for(leave_after_the_first_word(), GUARD_S))
    done = c.get(f"/api/v1/chats/{chat_id}").json()
    assert done["pending"] is None and done["chat"]["pending"] is False
    assert [m["role"] for m in done["messages"]] == ["user", "assistant"]
    assert done["messages"][-1]["content"] == "Je regarde : voici le dossier."
    assert c.get("/api/v1/runs").json()[0]["status"] == "done"


def test_coming_back_shows_the_answer_being_written():
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    with db.session() as s:
        turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None)
    back = c.get(f"/api/v1/chats/{chat_id}").json()
    assert back["pending"]["status"] == "running" and back["pending"]["started_at"]
    assert back["chat"]["pending"] is True
    assert [x["pending"] for x in c.get("/api/v1/chats").json()] == [True]
    # One answer at a time per conversation.
    busy = c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Et Metz ?"})
    assert busy.status_code == 409 and "en cours" in busy.json()["detail"]
    # A turn left running by a stopped API is ended once past its timeout.
    with db.session() as s:
        s.execute(update(AgentRun).values(started_at=AgentRun.started_at - 10_000))
        s.commit()
    assert c.get(f"/api/v1/chats/{chat_id}").json()["pending"] is None
    assert c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Et Metz ?"}).status_code == 200


def test_two_messages_sent_at_once_get_one_answer_and_one_refusal():
    """A double click: the second request is told what a later one is told."""
    # The answer does not end before one request has had its response, which can only
    # be the refusal: the other one, however late, finds the conversation busy.
    refused = threading.Event()
    app = app_with(delay=0, until=refused)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    got: dict[str, tuple[int, str]] = {}

    def send(text: str) -> None:
        r = c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": text})
        got[text] = (r.status_code, r.text)
        refused.set()

    threads = [threading.Thread(target=send, args=(text,)) for text in ("Nancy ?", "Metz ?")]
    with _hold_until_all_write(db.engine(), writers=2):
        _start_and_join(threads)
    assert len(got) == 2, got
    (answered, (_, stream)), (_, refusal) = sorted(got.items(), key=lambda kv: kv[1][0])
    assert sorted(status for status, _ in got.values()) == [200, 409], got
    assert "voici le dossier" in stream
    assert refusal == (409, '{"detail":"une réponse est déjà en cours dans cette conversation"}')
    done = _wait(c, chat_id)
    assert [(m["role"], m["content"]) for m in done["messages"]] == [
        ("user", answered), ("assistant", "Je regarde : voici le dossier.")]
    assert [r["question"] for r in c.get("/api/v1/runs").json()] == [answered]


def test_a_write_refused_for_another_reason_is_not_called_a_second_answer():
    """Only a turn already pending makes « déjà en cours »: a conversation deleted
    while its message arrived is refused by the database too, and is not that."""
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    tried: list[str] = []

    @db_event.listens_for(db.engine(), "before_cursor_execute")
    def count(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO agent_runs"):
            tried.append(statement)

    with db.session() as s, db.session() as other:
        chat = s.get(Chat, chat_id)
        other.execute(delete(Chat).where(Chat.id == chat_id))
        other.commit()
        with pytest.raises(IntegrityError):
            turns.begin(s, chat, "Dossier ?", None)
        assert s.scalar(select(AgentRun)) is None  # and the session is left usable
    assert len(tried) == 2  # looked at again once, in case it was a second answer: no more


def test_a_turn_past_its_timeout_ends_in_error_and_frees_the_chat():
    app = app_with(delay=5.0, timeout=0.2)
    with TestClient(app):
        c = login(app, "a@x.fr")
        chat = c.post("/api/v1/chats", json=ALONE).json()
        r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Long ?"})
        assert "délai dépassé" in r.text
        _wait(c, chat["id"])
        runs = c.get("/api/v1/runs").json()
        assert runs[0]["status"] == "error" and "délai" in runs[0]["error"]


def test_the_stream_ends_with_its_turn_even_a_broken_one(monkeypatch):
    """A turn that breaks before its last word (its run cannot be closed) still
    ends the page's stream, rather than leaving it waiting for ever."""
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    def lost(*args, **kwargs):
        raise RuntimeError("base perdue")

    monkeypatch.setattr(turns.runs, "finish", lost)

    async def follow():
        pool = turns.Turns()
        _, reading = _start(app, chat_id, pool)
        (task,) = pool.tasks
        said = [ev.type async for ev in reading]
        with pytest.raises(RuntimeError, match="base perdue"):
            await task
        return said

    said = asyncio.run(asyncio.wait_for(follow(), GUARD_S))
    assert said == ["token", "token", "usage", "usage", "done"]


def test_a_turn_passes_on_what_it_was_given(monkeypatch):
    """The question, the model, the tools' time budget and the search form's
    criteria reach the answer as the page sent them."""
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    got = []

    async def answer(helper, db, chat, text, model, **kw):
        got.append((helper, chat.id, text, model, kw))
        yield loop.LoopEvent("done", {"text": ""})

    monkeypatch.setattr(turns.service, "answer", answer)
    form = {"place": "Lyon"}

    async def follow():
        pool = turns.Turns(budget=12.5)
        with db.session() as s:
            run = turns.begin(s, s.get(Chat, chat_id), "Lyon ?", "local/rapide")
        follower = pool.start(app.state.assistant, run.id, run.user_id, chat_id, "Lyon ?",
                              "local/rapide", [], form)
        return [ev.type async for ev in follower.events()]

    assert asyncio.run(asyncio.wait_for(follow(), GUARD_S)) == ["done"]
    assert got == [(app.state.assistant, chat_id, "Lyon ?", "local/rapide",
                    {"documents": (), "budget": 12.5, "form": form, "interactive": True})]


def _start(app, chat_id: str, pool: turns.Turns, text: str = "Dossier complet ?"):
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, chat_id), text, None)
    follower = pool.start(app.state.assistant, run.id, run.user_id, chat_id, text, None, [])
    return run.id, follower.events()


def test_stopping_mid_answer_keeps_what_was_written():
    app = app_with(delay=30)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    async def stop_after_the_first_word():
        pool = turns.Turns()
        _, reading = _start(app, chat_id, pool)
        assert (await reading.__anext__()).data["text"] == "Je regarde"
        with db.session() as s:
            assert turns.stop(s, pool, chat_id) is True
            assert turns.stop(s, pool, chat_id) is False  # already stopped
        assert [ev.type async for ev in reading] == ["stopped"]
        await asyncio.wait_for(asyncio.gather(*pool.tasks), GUARD_S)

    asyncio.run(asyncio.wait_for(stop_after_the_first_word(), GUARD_S))
    done = c.get(f"/api/v1/chats/{chat_id}").json()
    assert done["pending"] is None
    last = done["messages"][-1]
    assert last["role"] == "assistant" and last["content"] == "Je regarde" and last["stopped"]
    assert c.get("/api/v1/runs").json()[0]["status"] == "stopped"
    # The next turn reads a history the provider accepts, told the answer was cut.
    with db.session() as s:
        history = service.history(s, s.get(Chat, chat_id))
    assert history[-1].role == "assistant" and history[-1].content.endswith(service.STOPPED_NOTE)


async def test_a_late_stop_in_another_session_keeps_its_status_and_time(monkeypatch):
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    finish = runs.finish

    def stop_then_finish(*args):
        with db.session() as other:
            assert runs.stop(other, run_id, at=12345)
        return finish(*args)

    monkeypatch.setattr(runs, "finish", stop_then_finish)
    run_id, reading = _start(app, chat_id, turns.Turns())
    async for _ in reading:
        pass
    with db.session() as s:
        run = s.get(AgentRun, run_id)
        assert (run.status, run.finished_at, run.error) == ("stopped", 12345, None)


async def test_api_shutdown_propagates_cancellation_without_a_user_stop_event():
    app = app_with(delay=30)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    pool = turns.Turns()
    run_id, reading = _start(app, chat_id, pool)
    assert (await anext(reading)).data["text"] == "Je regarde"
    task = pool.by_run[run_id]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [ev.type async for ev in reading] == []


def test_a_stop_asked_of_another_process_is_seen_by_the_turn():
    """The run is marked stopped in the database only (another API process, or the
    page asking while a worker answers): the turn's watcher cancels it."""
    app = app_with(delay=30)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    async def stop_from_elsewhere():
        pool = turns.Turns(poll=0.02)
        run_id, reading = _start(app, chat_id, pool)
        await reading.__anext__()
        with db.session() as s:
            assert runs.stop(s, run_id)
        assert [ev.type async for ev in reading] == ["stopped"]

    asyncio.run(asyncio.wait_for(stop_from_elsewhere(), GUARD_S))
    assert c.get(f"/api/v1/chats/{chat_id}").json()["messages"][-1]["stopped"] is True


def test_the_stop_endpoint():
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]
    nothing = c.post(f"/api/v1/chats/{chat_id}/stop")
    assert nothing.status_code == 409 and "aucune" in nothing.json()["detail"]
    with db.session() as s:
        turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None)
    other = login(app, "b@x.fr")
    assert other.post(f"/api/v1/chats/{chat_id}/stop").status_code == 404  # not theirs
    assert c.post(f"/api/v1/chats/{chat_id}/stop").status_code == 204
    back = c.get(f"/api/v1/chats/{chat_id}").json()
    assert back["pending"] is None and back["chat"]["pending"] is False
    # The conversation is free again.
    assert c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Et Metz ?"}).status_code == 200


def test_deleting_a_conversation_stops_the_answer_being_written():
    # Only the deletion can end this turn: neither its answer nor its poll ever would.
    app = app_with(delay=NEVER_S)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    async def delete_after_the_first_word():
        pool = app.state.turns = turns.Turns(poll=NEVER_S)  # the endpoint's own pool
        _, reading = _start(app, chat_id, pool)
        assert (await reading.__anext__()).data["text"] == "Je regarde"
        assert c.delete(f"/api/v1/chats/{chat_id}").status_code == 204
        await asyncio.wait_for(asyncio.gather(*pool.tasks), GUARD_S)

    asyncio.run(asyncio.wait_for(delete_after_the_first_word(), GUARD_S))
    assert c.get("/api/v1/chats").json() == []
    assert c.get("/api/v1/runs").json()[0]["status"] == "stopped"
    with db.session() as s:
        assert s.scalars(select(ChatMessage).where(ChatMessage.chat_id == chat_id)).all() == []


def test_a_tool_call_cut_short_is_answered_in_the_history():
    asked = [Message("assistant", "Je cherche.", [ToolCall("t1", "search_cache", {}),
                                                  ToolCall("t2", "dvf", {})]),
             Message("tool", "{}", tool_call_id="t1")]
    closed = service.interrupted([Message("user", "Nancy ?"), *asked], 1, "")
    assert [(m.role, m.tool_call_id) for m in closed[3:]] == [("tool", "t2"), ("assistant", None)]
    assert closed[3].content == service.STOPPED_TOOL and closed[-1].content == ""


@pytest.mark.parametrize(("position", "kept"), [
    (1, "Je regarde"),
    # The general agent's words wait until a specialist answered or their figures are
    # checked (`loop.UNSOURCED`): nobody saw them, none is kept.
    (0, ""),
])
def test_a_background_run_can_be_stopped(monkeypatch, position, kept):
    monkeypatch.setattr(runs, "STOP_POLL_S", 0.02)
    app = app_with(delay=30)
    c = login(app, "a@x.fr")
    agent = c.get("/api/v1/agents").json()[position]["id"]
    queued = c.post(f"/api/v1/agents/{agent}/runs", json={"question": "Dossier ?"}).json()

    async def answer_then_stop():
        first_word = asyncio.Event()
        stream = Slow.stream

        async def observed(self, *args, **kwargs):
            async for event in stream(self, *args, **kwargs):
                yield event
                first_word.set()  # the turn took it and asks for the next one

        monkeypatch.setattr(Slow, "stream", observed)
        with db.session() as s:
            run_id = runs.claim(s)
        task = asyncio.create_task(runs.execute(app.state.assistant, run_id))
        await asyncio.wait_for(first_word.wait(), GUARD_S)
        assert c.post(f"/api/v1/chats/{queued['chat_id']}/stop").status_code == 204
        return await asyncio.wait_for(task, GUARD_S)

    assert asyncio.run(answer_then_stop()) == "stopped"
    assert c.get(f"/api/v1/runs/{queued['id']}").json()["status"] == "stopped"
    msgs = c.get(f"/api/v1/chats/{queued['chat_id']}").json()["messages"]
    assert msgs[-1]["content"] == kept and msgs[-1]["stopped"]


def test_a_queued_run_stopped_is_never_claimed():
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    agent = c.get("/api/v1/agents").json()[0]["id"]
    queued = c.post(f"/api/v1/agents/{agent}/runs", json={"question": "Dossier ?"}).json()
    assert c.post(f"/api/v1/chats/{queued['chat_id']}/stop").status_code == 204
    with db.session() as s:
        assert runs.claim(s) is None


class CallsASlowTool:
    """Says what it is about to do, then calls a tool that never answers."""

    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        yield TextDelta("Je cherche les annonces.")
        yield ToolCall("t1", "search_cache", {"city": "Nancy"})
        yield Done("tool_use")


class Stuck:
    policy = None

    async def tools(self):
        return []

    async def call(self, name, args):
        await asyncio.sleep(30)
        return "{}", False


def test_the_words_before_a_long_tool_call_are_stored_at_once():
    """A process killed during a long tool call (an API redeployed) never stores
    what comes after: the words said before the call are kept all the same,
    and the next turn reads a history the provider accepts."""
    import contextlib

    @contextlib.asynccontextmanager
    async def stuck_tools(policy):
        box = Stuck()
        box.policy = policy
        yield box

    app = main.create_app()
    app.state.assistant = service.Assistant(
        config=config.parse(PROVIDERS), provider_for=lambda spec, model: CallsASlowTool(),
        tools=stuck_tools, exists=lambda ids: set())
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json=ALONE).json()["id"]

    async def until_the_tool_starts():
        pool = turns.Turns()
        _, reading = _start(app, chat_id, pool, "Annonces à Nancy ?")
        async for ev in reading:
            if ev.type == "tool_start":
                break
        stored = c.get(f"/api/v1/chats/{chat_id}").json()["messages"]
        for task in pool.tasks:
            task.cancel()
        await asyncio.gather(*pool.tasks, return_exceptions=True)
        return stored

    stored = asyncio.run(asyncio.wait_for(until_the_tool_starts(), GUARD_S))
    assert [(m["role"], m["content"]) for m in stored] == [
        ("user", "Annonces à Nancy ?"), ("assistant", "Je cherche les annonces.")]
    with db.session() as s:
        history = service.history(s, s.get(Chat, chat_id))
    assert [m.role for m in history[1:]] == ["user", "assistant", "tool", "assistant"]
