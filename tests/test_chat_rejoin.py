"""An answer is followed again after a cut, from its first word, and one whose
process died is said to be over (assistant/turns.py, `GET /chats/{id}/stream`)."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager, contextmanager

import httpx
import pytest
import uvicorn
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from arpent.api import __main__ as cli, main
from arpent.api.routers import chats
from arpent.appdb import accounts, db
from arpent.appdb.models import AgentRun, Chat, ChatMessage
from arpent.assistant import config, runs, service, turns
from arpent.assistant.loop import LoopEvent
from arpent.assistant.providers.base import Done, ProviderError, TextDelta, ToolCall, Usage

from .test_api_chats import ALONE, PASSWORD, PROVIDERS, login
from .test_appdb import GUARD_S

CARD = ToolCall("t1", "present_listings", {"title": "À Nancy", "listing_ids": ["a1"]})


@asynccontextmanager
async def no_tools(policy):
    yield None


class Gated:
    """Shows a card, says two words, waits for `gate`, then finishes its answer."""

    def __init__(self, gate: threading.Event) -> None:
        self.gate = gate
        self.calls = 0

    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        self.calls += 1
        if self.calls == 1:
            yield TextDelta("Je cherche.")
            yield CARD
            yield Done("tool_use")
            return
        yield TextDelta("Deux biens")
        yield TextDelta(" à Nancy")
        while not self.gate.is_set():
            await asyncio.sleep(0.01)
        yield TextDelta(", le premier est le mieux.")
        yield Usage(10, 5)
        yield Done("end")


class Refused:
    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        raise ProviderError("le fournisseur a répondu 401 : bad key")
        yield  # an async generator all the same


def app_for(provider):
    app = main.create_app()
    app.state.assistant = service.Assistant(
        config=config.parse(PROVIDERS), provider_for=lambda spec, model: provider,
        tools=no_tools, exists=lambda ids: set(ids))
    return app


def new_chat(c) -> str:
    return c.post("/api/v1/chats", json=ALONE).json()["id"]


def parse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n") if not line.startswith(":"))
        if fields:
            out.append((fields["event"], json.loads(fields["data"])))
    return out


def wait_for(check, seconds: float = GUARD_S):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.02)
    raise AssertionError("never happened")


@contextmanager
def served(app, monkeypatch, **options):
    """`app` behind a real uvicorn: the only place where a connection can drop."""
    monkeypatch.setenv("ARPENT_COOKIE_SECURE", "0")
    with db.session() as s:
        accounts.create_user(s, "a@x.fr", "X", PASSWORD)
        s.commit()
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_config=None, **options))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        wait_for(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=GUARD_S) as c:
            r = c.post("/api/v1/auth/login", json={"email": "a@x.fr", "password": PASSWORD})
            c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
            yield c, server
    finally:
        server.should_exit = True
        thread.join(GUARD_S)
        assert not thread.is_alive(), "le serveur ne s'est pas arrêté"


def ask_and_drop(c, chat_id: str, seen: str) -> None:
    """Sends a question, reads until `seen`, then loses the connection."""
    with c.stream("POST", f"/api/v1/chats/{chat_id}/messages", json={"text": "Nancy ?"}) as r:
        got = ""
        for chunk in r.iter_text():
            got += chunk
            if seen in got:
                return
    raise AssertionError(f"{seen!r} never came: {got}")


def test_a_dropped_connection_picks_the_answer_up_where_it_is(monkeypatch):
    gate = threading.Event()
    app = app_for(Gated(gate))
    with served(app, monkeypatch) as (c, _):
        chat_id = new_chat(c)
        ask_and_drop(c, chat_id, "à Nancy")
        # Stored: whole replies only. The words being written and the card are not there yet.
        back = c.get(f"/api/v1/chats/{chat_id}").json()
        assert back["pending"]["status"] == "running" and back["failure"] is None
        assert [m["content"] for m in back["messages"]] == ["Nancy ?", "Je cherche."]
        assert all(m["blocks"] == [] for m in back["messages"])
        with c.stream("GET", f"/api/v1/chats/{chat_id}/stream") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["x-accel-buffering"] == "no"
            text = ""
            for chunk in r.iter_text():
                text += chunk
                if "turn" in text and "\n\n" in text:
                    # The stream lasts as long as the answer, its database connection does not:
                    # only the turn keeps one, whoever watches it.
                    assert db.engine().pool.checkedout() <= 1
                    gate.set()
        (first, turn), *rest = parse(text)
        assert first == "turn"
        assert (turn["question"], turn["baseline"]) == ("Nancy ?", 0)
        assert turn["started_at"] == back["pending"]["started_at"]
        said = [(e["event"], e["data"].get("text")) for e in turn["events"] if e["event"] == "token"]
        # Each run of words in one piece, with all that was said before and after the card.
        assert said == [("token", "Je cherche."), ("token", "Deux biens à Nancy")]
        assert [e["event"] for e in turn["events"]] == [
            "token", "tool_start", "tool_end", "ui_block", "token"]
        assert [e["data"]["listing_ids"] for e in turn["events"] if e["event"] == "ui_block"] == [["a1"]]
        assert [e for e, _ in rest] == ["token", "usage", "usage", "done"]
        assert rest[0][1]["text"] == ", le premier est le mieux."
        done = c.get(f"/api/v1/chats/{chat_id}").json()
        assert done["pending"] is None and done["failure"] is None
        assert done["messages"][-1]["content"] == "Deux biens à Nancy, le premier est le mieux."
        assert done["messages"][-1]["blocks"][0]["listing_ids"] == ["a1"]
        # Over: nothing left to follow, and nothing kept of it.
        assert c.get(f"/api/v1/chats/{chat_id}/stream").status_code == 204
        assert app.state.turns.live == {}


def test_the_question_counts_from_the_messages_the_page_shows(monkeypatch):
    """The tool results stored between two answers are not messages of the page."""
    gate = threading.Event()
    gate.set()
    provider = Gated(gate)
    app = app_for(provider)
    with served(app, monkeypatch) as (c, _):
        chat_id = new_chat(c)
        c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Nancy ?"})
        shown = c.get(f"/api/v1/chats/{chat_id}").json()["messages"]
        with db.session() as s:
            assert len(s.scalars(select(ChatMessage)).all()) == len(shown) + 1
            # Another conversation's do not count.
            s.add(ChatMessage(chat_id=new_chat(c), role="user", content="Metz ?"))
            s.commit()
        gate.clear()
        provider.calls = 0
        ask_and_drop(c, chat_id, "à Nancy")
        with c.stream("GET", f"/api/v1/chats/{chat_id}/stream") as r:
            gate.set()
            turn = parse("".join(r.iter_text()))[0][1]
        assert turn["baseline"] == len(shown) == 3


def test_only_the_owner_follows_and_only_a_turn_of_this_process():
    app = app_for(Gated(threading.Event()))
    c = login(app, "a@x.fr")
    chat_id = new_chat(c)
    assert c.get(f"/api/v1/chats/{chat_id}/stream").status_code == 204  # nothing asked yet
    with db.session() as s:  # answered by the worker, or by an API that died
        run = turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None)
    r = c.get(f"/api/v1/chats/{chat_id}/stream")
    assert (r.status_code, r.content) == (204, b"")
    app.state.turns.live[run.id] = live = turns.Live(baseline=0)
    live.end()
    assert parse(c.get(f"/api/v1/chats/{chat_id}/stream").text)[0][1]["question"] == "Dossier ?"
    assert login(app, "b@x.fr").get(f"/api/v1/chats/{chat_id}/stream").status_code == 404


def test_the_turn_starts_even_when_nobody_reads_its_stream(monkeypatch):
    """The phone lost its network between the question and the first byte."""
    gate = threading.Event()
    gate.set()
    app = app_for(Gated(gate))
    monkeypatch.setattr(chats, "StreamingResponse", lambda *a, **k: Response(status_code=200))
    with TestClient(app, base_url="https://testserver") as c:
        c.cookies = login(app, "a@x.fr").cookies
        token = c.post("/api/v1/auth/login", json={"email": "a@x.fr", "password": PASSWORD})
        c.headers["X-CSRF-Token"] = token.json()["csrf_token"]
        chat_id = new_chat(c)
        assert c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Nancy ?"}).text == ""
        done = wait_for(lambda: (d := c.get(f"/api/v1/chats/{chat_id}").json())["pending"] is None and d)
        assert done["messages"][-1]["content"].endswith("le premier est le mieux.")


# --- what a turn said, and who follows it --------------------------------------

def _types(evs):
    return [(e.type, e.data.get("text")) for e in evs]


async def test_a_follower_misses_nothing_and_repeats_nothing():
    live = turns.Live(baseline=2)
    early = live.follow()
    live.say(LoopEvent("token", {"text": "a"}))
    live.say(LoopEvent("token", {"text": "b"}))
    late, said = live.follow(), live.said()
    live.say(LoopEvent("token", {"text": "c"}))
    live.say(LoopEvent("done", {"text": "abc"}))
    live.end()
    after = live.follow()  # the turn ended while the page was coming back
    assert _types(said) == [("token", "ab")]
    assert _types([e async for e in late.events()]) == [("token", "c"), ("done", "abc")]
    assert len([e async for e in early.events()]) == 4
    assert [e async for e in after.events()] == []
    assert _types(live.said()) == [("token", "abc"), ("done", "abc")]


async def test_a_follower_that_left_is_forgotten():
    live = turns.Live(baseline=0)
    gone, here = live.follow(), live.follow()
    gone.closed = True
    live.say(LoopEvent("token", {"text": "a"}))
    assert live.followers == [here] and gone.queue.empty()


async def test_a_silent_answer_says_the_connection_holds(monkeypatch):
    monkeypatch.setattr(chats, "PING_S", 0.02)
    live = turns.Live(baseline=0)
    stream = chats._events(live.follow())
    async with asyncio.timeout(GUARD_S):
        assert [await anext(stream), await anext(stream)] == [": ping\n\n", ": ping\n\n"]
    live.say(LoopEvent("token", {"text": "é"}))
    assert await anext(stream) == 'event: token\ndata: {"text": "é"}\n\n'
    live.end()
    assert [c async for c in stream] == []


async def test_without_a_period_a_follower_never_pings():
    live = turns.Live(baseline=0)
    reading = asyncio.ensure_future(anext(live.follow().events()))
    await asyncio.sleep(0.05)
    assert not reading.done()
    live.say(LoopEvent("done", {}))
    assert (await reading).type == "done"


async def test_a_conversation_deleted_before_its_answer_starts_says_so():
    app = app_for(Gated(threading.Event()))
    c = login(app, "a@x.fr")
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, new_chat(c)), "Nancy ?", None)
    pool = turns.Turns()
    follower = pool.start(app.state.assistant, run.id, run.user_id, "0" * 32, "Nancy ?", None, [])
    async with asyncio.timeout(GUARD_S):
        said = [e async for e in follower.events()]
    assert [(e.type, e.data) for e in said] == [("error", {"message": "conversation introuvable"})]
    await asyncio.gather(*pool.tasks)
    await asyncio.sleep(0)
    assert pool.live == {} and pool.by_run == {}
    with db.session() as s:
        ended = s.get(AgentRun, run.id)
        assert (ended.status, ended.error) == ("error", "conversation introuvable")


def test_a_turn_records_who_was_asked_what():
    c = login(app_for(Refused()), "a@x.fr")
    agent = c.get("/api/v1/agents").json()[0]["id"]
    chat_id = c.post("/api/v1/chats", json={"agent_id": agent}).json()["id"]
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, chat_id), "Nancy ?", "demo:m")
        assert (run.agent_id, run.model, run.question) == (agent, "demo:m", "Nancy ?")
        assert run.alive_at == run.started_at > 0


class Broken:
    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        raise RuntimeError("bug")
        yield


@pytest.mark.parametrize("why, last", [
    ("late", ("error", {"message": "délai dépassé (0 s)"})),
    ("broken", ("error", {"message": "échec : RuntimeError"})),
    ("stopped", ("stopped", {})),
])
async def test_an_answer_cut_short_tells_its_followers_why(why, last):
    app = app_for(Broken() if why == "broken" else Gated(threading.Event()))
    c = login(app, "a@x.fr")
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, new_chat(c)), "Nancy ?", None)
    pool = turns.Turns(timeout=0.2 if why == "late" else 60, poll=0.01)
    follower = pool.start(app.state.assistant, run.id, run.user_id, run.chat_id, "Nancy ?", None, [])
    said = []
    async with asyncio.timeout(GUARD_S):
        async for e in follower.events():
            said.append((e.type, e.data))
            if why == "stopped" and e.type == "token":
                with db.session() as s:
                    runs.stop(s, run.id)
        await asyncio.gather(*pool.tasks)
    assert said[-1] == last


# --- a process that dies ---------------------------------------------------------

def test_a_restart_closes_the_answer_being_written(monkeypatch):
    app = app_for(Gated(threading.Event()))
    with served(app, monkeypatch, timeout_graceful_shutdown=1) as (c, server):
        chat_id = new_chat(c)
        ask_and_drop(c, chat_id, "à Nancy")
        server.should_exit = True
        wait_for(lambda: not app.state.turns.tasks)
    with db.session() as s:
        run = s.scalar(select(AgentRun))
        assert (run.status, run.error) == ("error", runs.INTERRUPTED)
        assert run.finished_at is not None
        assert turns.failure(s, chat_id) == runs.INTERRUPTED  # under what was written, why it stops
        last = s.scalars(select(ChatMessage).order_by(ChatMessage.id.desc())).first()
        assert last.content == "Deux biens à Nancy" and json.loads(last.meta)["stopped"] is True


def test_the_api_closes_its_turns_when_it_stops():
    app = app_for(Refused())
    closed = []

    class Pool:
        async def close(self):
            closed.append(True)

    with TestClient(app):  # stopped before any message: nothing to close
        pass
    app.state.turns = Pool()
    with TestClient(app):
        assert closed == []
    assert closed == [True]


async def test_closing_does_not_wait_for_ever_nor_for_nothing():
    pool = turns.Turns()
    await pool.close()  # no turn: `asyncio.wait` refuses an empty set
    held = asyncio.Event()

    async def stubborn():
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            await held.wait()

    task = asyncio.create_task(stubborn())
    pool.tasks.add(task)
    await asyncio.sleep(0)
    closing = asyncio.create_task(pool.close(timeout=0.05))
    # Shorter than `CLOSE_S`, and started after `close` armed its own timer: the loop
    # ends the two in the order of their deadlines, however slow the machine.
    later = asyncio.create_task(asyncio.sleep(2))
    ended: list[asyncio.Task] = []
    closing.add_done_callback(ended.append)
    later.add_done_callback(ended.append)
    await asyncio.wait({closing}, timeout=GUARD_S)
    assert ended[:1] == [closing]  # it gave up after the time it was given
    later.cancel()
    assert not task.done()
    held.set()
    await task


def test_the_api_stops_within_dockers_ten_seconds(monkeypatch):
    got = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: got.update(kw))
    cli.main(["--port", "8003"])
    assert 0 < got["timeout_graceful_shutdown"] + turns.CLOSE_S < 10


def test_a_killed_process_is_found_out_and_the_page_told():
    app = app_for(Gated(threading.Event()))
    c = login(app, "a@x.fr")
    chat_id = new_chat(c)
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None)
        s.add(ChatMessage(chat_id=chat_id, role="user", content="Dossier ?"))
        s.commit()
        alive = run.alive_at
        assert alive == run.started_at
        assert runs.sweep(s, at=alive + runs.DEAD_S) == 0  # a late beat is not a death
        runs.beat(run.id, at=alive + 30)
        assert runs.sweep(s, at=alive + 30 + runs.DEAD_S) == 0
        s.refresh(run)
        assert run.alive_at == alive + 30
        s.execute(update(AgentRun).values(alive_at=alive - runs.DEAD_S - 1))
        s.commit()
    back = c.get(f"/api/v1/chats/{chat_id}").json()
    assert back["pending"] is None and back["chat"]["pending"] is False
    assert back["failure"] == runs.INTERRUPTED
    # Killed after a first step: that step does not say it was the last.
    with db.session() as s:
        s.add(ChatMessage(chat_id=chat_id, role="assistant", content="Je cherche.",
                          tool_calls='[{"id": "t1", "name": "dvf"}]'))
        s.commit()
    assert c.get(f"/api/v1/chats/{chat_id}").json()["failure"] == runs.INTERRUPTED
    # The next question frees the conversation of it, whichever was claimed last.
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, chat_id), "Encore ?", None)
        s.execute(update(AgentRun).where(AgentRun.id == run.id)
                  .values(created_at=AgentRun.created_at + 5, started_at=AgentRun.started_at - 5))
        s.commit()
        assert turns.failure(s, chat_id) is None
        runs.finish(s, run.id, None)
        assert turns.failure(s, chat_id) is None
        # An answer that ended is not declared dead later on.
        s.execute(update(AgentRun).values(alive_at=1))
        s.commit()
        assert runs.sweep(s) == 0
        assert s.get(AgentRun, run.id).status == "done"
        # Queued together, the last one answered is the last word.
        s.execute(update(AgentRun).values(created_at=1, started_at=2))
        s.execute(update(AgentRun).where(AgentRun.id == run.id).values(started_at=1))
        s.commit()
        assert turns.failure(s, chat_id) == runs.INTERRUPTED
        s.execute(update(AgentRun).where(AgentRun.id == run.id).values(started_at=3))
        s.commit()
        assert turns.failure(s, chat_id) is None


def test_a_question_the_model_refused_says_why_after_a_reload():
    app = app_for(Refused())
    c = login(app, "a@x.fr")
    chat_id = new_chat(c)
    assert c.get(f"/api/v1/chats/{chat_id}").json()["failure"] is None
    r = c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Nancy ?"})
    assert parse(r.text)[-1][0] == "error"
    back = c.get(f"/api/v1/chats/{chat_id}").json()
    assert [m["role"] for m in back["messages"]] == ["user"]
    assert back["failure"] == "le fournisseur a répondu 401 : bad key"


def test_an_answer_that_tells_its_own_failure_is_not_explained_twice():
    class FailsLater(Gated):
        async def stream(self, *args, **kwargs):
            if self.calls:
                raise ProviderError("le fournisseur a répondu 500")
            async for ev in super().stream(*args, **kwargs):
                yield ev

    app = app_for(FailsLater(threading.Event()))
    c = login(app, "a@x.fr")
    chat_id = new_chat(c)
    c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Nancy ?"})
    back = c.get(f"/api/v1/chats/{chat_id}").json()
    assert "le fournisseur a répondu 500" in back["messages"][-1]["content"]
    assert back["failure"] is None and c.get("/api/v1/runs").json()[0]["status"] == "error"


async def test_a_run_being_answered_says_so_and_only_while_it_is(monkeypatch, caplog):
    app = app_for(Gated(threading.Event()))
    c = login(app, "a@x.fr")
    chat_id = new_chat(c)
    with db.session() as s:
        run_id = turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None).id
        other = turns.begin(s, s.get(Chat, new_chat(c)), "Metz ?", None).id
        s.execute(update(AgentRun).values(alive_at=1))
        s.commit()
    clock = iter(range(5000, 6000))
    monkeypatch.setattr(runs, "now", lambda: next(clock))

    def alive_at(rid=run_id):
        with db.session() as s:
            return s.get(AgentRun, rid).alive_at

    task = asyncio.create_task(asyncio.sleep(30))
    slow = asyncio.create_task(runs.watch(run_id, task, every=0.01))
    await asyncio.sleep(0.1)
    assert alive_at() == 1  # not at every look: each beat is a write
    slow.cancel()

    monkeypatch.setattr(runs, "BEAT_S", 0.0)
    looks = []
    stopped = runs.stopped

    def flaky(rid):
        looks.append(rid)
        if len(looks) == 1:
            raise RuntimeError("database is locked")
        return stopped(rid)

    monkeypatch.setattr(runs, "stopped", flaky)
    watcher = asyncio.create_task(runs.watch(run_id, task, every=0.01))
    end = time.monotonic() + GUARD_S
    while alive_at() <= 5001 and time.monotonic() < end:
        await asyncio.sleep(0.01)
    assert alive_at() > 5001  # beating, and again, after a look that failed
    assert alive_at(other) == 1  # and for itself alone
    assert [r.getMessage() for r in caplog.records if r.name == runs.log.name] == [
        f"run {run_id}: not watched for a moment: RuntimeError"]
    with db.session() as s:
        assert runs.stop(s, run_id, at=1)
        kept = s.get(AgentRun, run_id).alive_at
    runs.beat(run_id, at=9999)
    assert alive_at() == kept  # a run that ended does not come back to life
    await asyncio.wait_for(watcher, GUARD_S)
    with pytest.raises(asyncio.CancelledError):
        await task
