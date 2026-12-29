"""An answer written by one API process is followed from another, through Redis
(assistant/relay.py). Without Redis nothing is copied and the other process
answers 204, as before: tests/test_chat_rejoin.py."""
from __future__ import annotations

import asyncio
import logging
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from arpent import redis_store
from arpent.api.routers import chats
from arpent.appdb import db
from arpent.appdb.models import AgentRun, Chat
from arpent.assistant import relay, runs, turns
from arpent.assistant.loop import LoopEvent

from .test_chat_rejoin import Gated, app_for, ask_and_drop, new_chat, parse, served, wait_for

RUN = "r" * 32


def token(text: str) -> LoopEvent:
    return LoopEvent("token", {"text": text})


def _types(evs):
    return [(e.type, e.data.get("text")) for e in evs]


async def written(shared_store, n: int) -> list[tuple[str, dict]]:
    """The stream once the writer has pushed `n` entries."""
    async with asyncio.timeout(5):
        while len(rows := shared_store.direct.xrange(relay.key(RUN))) < n:
            await asyncio.sleep(0.01)
    return rows


def no_alive() -> bool:
    raise AssertionError("the run is not looked at here")


# --- Without Redis ---------------------------------------------------------------------------

def test_without_redis_nothing_is_copied_and_nothing_is_read():
    assert relay.writer(RUN, 0, 60) is None
    assert relay.open(RUN, no_alive) is None
    live = turns.Live(baseline=0)
    assert live.copy is None
    live.say(token("a"))
    live.end()


# --- The copy --------------------------------------------------------------------------------

async def test_a_turn_is_copied_to_redis_from_its_first_event_to_its_end(shared_store):
    live = turns.Live(baseline=3, copy=relay.writer(RUN, 3, 720.9))
    (head,) = await written(shared_store, 1)  # there before the turn says anything
    assert head[1] == {"head": '{"baseline": 3}'}
    assert 715 < shared_store.direct.ttl(relay.key(RUN)) <= 720
    live.say(token("Né"))
    live.say(LoopEvent("ui_block", {"type": "listings", "listing_ids": ["a1"]}))
    rows = await written(shared_store, 3)
    assert [fields for _, fields in rows[1:]] == [
        {"event": '{"type": "token", "data": {"text": "Né"}}'},  # not escaped: half the size
        {"event": '{"type": "ui_block", "data": {"type": "listings", "listing_ids": ["a1"]}}'}]
    live.say(LoopEvent("done", {}))
    live.end()
    live.end()  # the turn's task and its callback both end it: one end is written
    rows = await written(shared_store, 5)
    await asyncio.sleep(0.05)
    assert [list(fields) for _, fields in shared_store.direct.xrange(relay.key(RUN))] == [
        ["head"], ["event"], ["event"], ["event"], ["end"]]
    assert rows[-1][1] == {"end": "1"}
    # Ended: kept for the readers already there, then gone by itself.
    assert 25 < shared_store.direct.ttl(relay.key(RUN)) <= 30 == relay.ENDED_KEEP_S
    assert relay._writing == set()


async def test_words_said_at_once_are_copied_as_one(shared_store):
    copy = relay.Writer(RUN, 0, 60)
    for word in ("Deux", " biens", " à Nancy"):
        copy.say(token(word))
    copy.say(LoopEvent("done", {}))
    copy.say(token("…"))
    copy.end()
    copy.say(token("too late"))  # nothing is taken after the end
    copy.start()
    rows = await written(shared_store, 5)
    assert [fields for _, fields in rows] == [
        {"head": '{"baseline": 0}'},
        {"event": '{"type": "token", "data": {"text": "Deux biens à Nancy"}}'},
        {"event": '{"type": "done", "data": {}}'},
        {"event": '{"type": "token", "data": {"text": "…"}}'},
        {"end": "1"}]


async def test_a_redis_that_is_down_stops_the_copy_not_the_answer(shared_store, monkeypatch, caplog):
    shared_store.down()
    monkeypatch.setenv(redis_store.ENV, "redis://:s3cret-pass@127.0.0.1:1/0")
    with caplog.at_level(logging.WARNING):
        live = turns.Live(baseline=0, copy=relay.writer(RUN, 0, 60))
        follower = live.follow()
        live.say(token("a"))
        async with asyncio.timeout(5):
            while not live.copy.closed:
                await asyncio.sleep(0.01)
        live.say(token("b"))
        live.end()
    assert _types([e async for e in follower.events()]) == [("token", "a"), ("token", "b")]
    assert [r.getMessage() for r in caplog.records] == [
        f"turn {RUN}: no longer copied to Redis (ConnectionError), other processes "
        "cannot follow it live"]
    assert "s3cret-pass" not in caplog.text
    assert live.copy.queue.qsize() == 1  # what was said before it gave up; nothing since
    await asyncio.sleep(0)
    assert relay._writing == set()


# --- Reading it from another process ---------------------------------------------------------

async def test_another_process_reads_the_turn_from_its_first_word(shared_store):
    live = turns.Live(baseline=2, copy=relay.writer(RUN, 2, 60))
    live.say(token("a"))
    await written(shared_store, 2)
    live.say(token("b"))
    live.say(LoopEvent("tool_start", {"name": "dvf"}))
    await written(shared_store, 4)

    remote = relay.open(RUN, no_alive)
    assert (remote.baseline, remote.ended) == (2, False)
    assert _types(remote.said()) == [("token", "ab"), ("tool_start", None)]
    following = remote.events()
    live.say(token("c"))
    live.say(LoopEvent("done", {"text": "abc"}))
    live.end()
    async with asyncio.timeout(5):
        assert _types([e async for e in following]) == [("token", "c"), ("done", "abc")]
    assert remote.ended

    late = relay.open(RUN, no_alive)  # came back as the turn ended
    assert late.ended
    assert _types(late.said()) == [("token", "ab"), ("tool_start", None), ("token", "c"),
                                   ("done", "abc")]
    assert [e async for e in late.events()] == []


async def test_a_reader_looks_again_every_quarter_of_a_second(shared_store, monkeypatch):
    assert relay.POLL_S == 0.25
    monkeypatch.setattr(relay, "POLL_S", 0.01)
    live = turns.Live(baseline=0, copy=relay.writer(RUN, 0, 60))
    await written(shared_store, 1)
    following = relay.open(RUN, no_alive).events()
    reading = asyncio.ensure_future(anext(following))
    await asyncio.sleep(0.05)
    assert not reading.done()  # without a period, silence is just waited through
    live.say(token("a"))
    async with asyncio.timeout(5):
        assert (await reading).data == {"text": "a"}
    await following.aclose()


async def test_a_reader_waits_between_two_looks_until_the_end(shared_store, monkeypatch):
    stream = relay.key(RUN)
    shared_store.direct.xadd(stream, {"head": '{"baseline": 0}'})
    remote = relay.open(RUN, no_alive)
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            shared_store.direct.xadd(stream, {"end": "1"})

    monkeypatch.setattr(relay, "asyncio", SimpleNamespace(to_thread=asyncio.to_thread, sleep=sleep))
    async with asyncio.timeout(5):  # a reader that never waits would never get there
        assert [e async for e in remote.events()] == []
    assert slept == [relay.POLL_S] * 2  # after each look that found no end, and no other


async def test_nothing_to_read_where_nothing_was_copied(shared_store, caplog):
    assert relay.open(RUN, no_alive) is None
    # A stream whose first entry is not a head is not a turn's copy.
    shared_store.direct.xadd(relay.key(RUN), {"event": '{"type": "done", "data": {}}'})
    assert relay.open(RUN, no_alive) is None
    shared_store.down()
    with caplog.at_level(logging.WARNING):
        assert relay.open(RUN, no_alive) is None
    assert [r.getMessage() for r in caplog.records] == [
        f"turn {RUN}: Redis did not answer (ConnectionError), not followed live"]


async def test_a_silent_turn_pings_and_is_checked_against_its_run(shared_store, monkeypatch):
    monkeypatch.setattr(relay, "POLL_S", 0.01)
    live = turns.Live(baseline=0, copy=relay.writer(RUN, 0, 60))
    await written(shared_store, 1)
    alive = [True, True, False]
    looked = []

    def is_alive() -> bool:
        looked.append(threading.current_thread() is threading.main_thread())
        return alive.pop(0)

    following = relay.open(RUN, is_alive).events(0.03)
    async with asyncio.timeout(5):
        assert [(await anext(following)).type, (await anext(following)).type] == ["ping", "ping"]
        live.say(token("a"))
        await written(shared_store, 2)  # there before the reader looks again, however slow
        assert _types([await anext(following)]) == [("token", "a")]
        # Silence again, and this time the run is over (its process died, or it lost
        # Redis): the stream ends, without a ping, and the page comes back by itself.
        assert [e async for e in following] == []
    assert looked == [False, False, False]  # the database is read in a thread
    assert not live.ended


async def test_a_ping_waits_for_a_whole_period_of_silence(shared_store, monkeypatch):
    monkeypatch.setattr(relay, "POLL_S", 0.01)
    # The reader's clock is the test's: a slow machine adds no silence of its own.
    now = [0.0]
    monkeypatch.setattr(relay, "time", SimpleNamespace(monotonic=lambda: now[0]))
    live = turns.Live(baseline=0, copy=relay.writer(RUN, 0, 60))
    await written(shared_store, 1)
    remote = relay.open(RUN, lambda: True)
    looks = []
    more = remote._more

    def counted_look():
        looks.append(None)
        return more()

    monkeypatch.setattr(remote, "_more", counted_look)
    following = remote.events(10)

    async def looked(times: int) -> None:
        until = len(looks) + times
        while len(looks) < until:
            await asyncio.sleep(0.01)

    async with asyncio.timeout(5):
        for _ in range(4):  # 24 s in all, never 10 s without a word
            reading = asyncio.ensure_future(anext(following))
            await looked(1)  # it is waiting: the last word has been counted
            now[0] += 6
            await looked(2)  # it has seen those 6 s, found nothing, and looked again
            assert not reading.done()
            live.say(token("a"))
            assert (await reading).type == "token"
        reading = asyncio.ensure_future(anext(following))
        await looked(1)
        now[0] += 10  # a whole period without a word
        assert (await reading).type == "ping"
    await following.aclose()
    live.end()


async def test_a_reader_that_loses_redis_ends_its_stream(shared_store, monkeypatch, caplog):
    monkeypatch.setattr(relay, "POLL_S", 0.01)
    live = turns.Live(baseline=0, copy=relay.writer(RUN, 0, 60))
    live.say(token("a"))
    await written(shared_store, 2)
    remote = relay.open(RUN, no_alive)
    shared_store.down()
    with caplog.at_level(logging.WARNING):
        async with asyncio.timeout(5):
            assert [e async for e in remote.events(15)] == []
    assert [r.getMessage() for r in caplog.records] == [
        f"turn {RUN}: Redis did not answer (ConnectionError), stream ended"]
    assert not remote.ended


async def test_a_followed_turn_that_is_silent_sends_the_stream_its_ping():
    asked = []

    async def events(every):
        asked.append(every)
        yield LoopEvent("ping")
        yield token("a")

    remote = SimpleNamespace(said=list, events=events)
    head = {"question": "q", "started_at": "t", "baseline": 0}
    assert [chunk async for chunk in chats._relayed(remote, head)] == [
        chats._turn(head, []), chats.PING, chats._sse("token", {"text": "a"})]
    assert asked == [chats.PING_S]
    assert chats.PING.startswith(":")  # a comment of the stream, no event for the page


# --- Two API processes -----------------------------------------------------------------------

def run_of(chat_id: str) -> str:
    with db.session() as s:
        return turns.pending(s, chat_id).id


def other_process(c, app) -> TestClient:
    """The same person, their session cookie sent to another API process."""
    other = TestClient(app_for(None))
    other.cookies.set("arpent_session", c.cookies["arpent_session"])
    assert other.app.state is not app.state
    return other


def test_a_page_that_comes_back_on_another_process_follows_the_answer(shared_store, monkeypatch):
    gate = threading.Event()
    app = app_for(Gated(gate))
    real = chats._relayed

    def opened(remote, head):
        gate.set()  # only now that the stream has been read: a timer could fire before
        return real(remote, head)

    monkeypatch.setattr(chats, "_relayed", opened)
    with served(app, monkeypatch) as (c, _):
        chat_id = new_chat(c)
        ask_and_drop(c, chat_id, "à Nancy")
        back = c.get(f"/api/v1/chats/{chat_id}").json()
        other = other_process(c, app)
        stream = relay.key(run_of(chat_id))
        wait_for(lambda: any("à Nancy" in fields.get("event", "")
                             for _, fields in shared_store.direct.xrange(stream)))
        r = other.get(f"/api/v1/chats/{chat_id}/stream")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        (first, turn), *rest = parse(r.text)
        assert first == "turn"
        assert (turn["question"], turn["baseline"]) == ("Nancy ?", 0)
        assert turn["started_at"] == back["pending"]["started_at"]
        # What the writing process itself would have answered (test_chat_rejoin.py).
        assert [(e["event"], e["data"].get("text")) for e in turn["events"]] == [
            ("token", "Je cherche."), ("tool_start", None), ("tool_end", None),
            ("ui_block", None), ("token", "Deux biens à Nancy")]
        assert [e for e, _ in rest] == ["token", "usage", "usage", "done"]
        assert rest[0][1]["text"] == ", le premier est le mieux."
        assert other.app.state.turns.live == {}  # it wrote nothing itself
        wait_for(lambda: c.get(f"/api/v1/chats/{chat_id}").json()["pending"] is None)
        assert other.get(f"/api/v1/chats/{chat_id}/stream").status_code == 204


def test_another_process_holds_no_database_connection_while_it_follows(shared_store, monkeypatch):
    gate = threading.Event()
    app = app_for(Gated(gate))
    held = []
    real = chats._relayed

    def watched(remote, head):
        held.append(db.engine().pool.checkedout())
        gate.set()
        return real(remote, head)

    monkeypatch.setattr(chats, "_relayed", watched)
    with served(app, monkeypatch) as (c, _):
        chat_id = new_chat(c)
        ask_and_drop(c, chat_id, "à Nancy")
        stream = relay.key(run_of(chat_id))
        wait_for(lambda: shared_store.direct.exists(stream))
        assert other_process(c, app).get(f"/api/v1/chats/{chat_id}/stream").status_code == 200
    # The turn's own, at most: the stream lasts as long as the answer.
    assert held and held[0] <= 1


def test_another_process_answers_204_when_it_cannot_follow(shared_store, monkeypatch):
    app = app_for(Gated(threading.Event()))
    with served(app, monkeypatch) as (c, _):
        chat_id = new_chat(c)
        other = other_process(c, app)
        assert other.get(f"/api/v1/chats/{chat_id}/stream").status_code == 204  # nothing asked
        with db.session() as s:  # answered by the worker: a run, and no copy of it
            run = turns.begin(s, s.get(Chat, chat_id), "Dossier ?", None)
        r = other.get(f"/api/v1/chats/{chat_id}/stream")
        assert (r.status_code, r.content) == (204, b"")
        with db.session() as s:
            runs.finish(s, run.id, None)
        ask_and_drop(c, chat_id, "à Nancy")
        shared_store.down()  # Redis is lost: back to reading the conversation
        assert other.get(f"/api/v1/chats/{chat_id}/stream").status_code == 204
        c.post(f"/api/v1/chats/{chat_id}/stop")


def test_a_run_is_being_answered_until_it_ends():
    with db.session() as s:
        from arpent.appdb import accounts

        user = accounts.create_user(s, "a@x.fr", "X", "a long password 2026")
        s.flush()
        chat = Chat(user_id=user.id, title="t")
        s.add(chat)
        s.flush()
        queued = AgentRun(user_id=user.id, chat_id=chat.id, question="q")
        s.add(queued)
        s.commit()
        assert runs.answering(queued.id)  # queued
        assert runs.claim(s) == queued.id
        assert runs.answering(queued.id)  # running
        runs.finish(s, queued.id, None)
        assert not runs.answering(queued.id)
    assert not runs.answering("0" * 32)  # deleted with its conversation


@pytest.mark.parametrize("timeout", [turns.CHAT_TIMEOUT_S, 5.0])
async def test_the_copy_outlives_the_turn_by_the_time_a_dead_process_is_found(
        shared_store, monkeypatch, timeout):
    made = []
    monkeypatch.setattr(relay, "writer", lambda *a: made.append(a))
    monkeypatch.setattr(turns, "_shown", lambda chat_id: 4)

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(turns.Turns, "_run", nothing)
    pool = turns.Turns(timeout=timeout)
    pool.start(None, RUN, "u", "c", "q", None, [])
    await asyncio.gather(*pool.tasks)
    assert made == [(RUN, 4, timeout + 60)]
    assert runs.DEAD_S == 60
