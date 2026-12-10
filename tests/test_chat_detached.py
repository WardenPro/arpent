"""A turn outlives the page: leave mid-answer, come back to « réfléchit
depuis … » and then to the answer (assistant/turns.py)."""
from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient
from sqlalchemy import update

from mcp_scraper.api import main
from mcp_scraper.appdb import db
from mcp_scraper.appdb.models import AgentRun, Chat
from mcp_scraper.assistant import config, service, turns
from mcp_scraper.assistant.providers.base import Done, TextDelta, Usage

from .test_api_chats import PROVIDERS, login, memory_tools


class Slow:
    """Says a word, waits `delay`, then finishes its answer."""

    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def stream(self, messages, tools, max_tokens=4096):
        yield TextDelta("Je regarde")
        await asyncio.sleep(self.delay)
        yield TextDelta(" : voici le dossier.")
        yield Usage(10, 5)
        yield Done("end")


def app_with(delay: float, timeout: float | None = None):
    app = main.create_app()
    app.state.assistant = service.Assistant(
        config=config.parse(PROVIDERS), provider_for=lambda spec, model: Slow(delay),
        tools=memory_tools, exists=lambda ids: set())
    if timeout is not None:
        app.state.turns = turns.Turns(timeout=timeout)
    return app


def _wait(c: TestClient, chat_id: str, until=lambda d: d["pending"] is None, seconds=5.0):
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
    chat_id = c.post("/api/v1/chats", json={}).json()["id"]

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

    asyncio.run(leave_after_the_first_word())
    done = c.get(f"/api/v1/chats/{chat_id}").json()
    assert done["pending"] is None and done["chat"]["pending"] is False
    assert [m["role"] for m in done["messages"]] == ["user", "assistant"]
    assert done["messages"][-1]["content"] == "Je regarde : voici le dossier."
    assert c.get("/api/v1/runs").json()[0]["status"] == "done"


def test_coming_back_shows_the_answer_being_written():
    app = app_with(delay=0)
    c = login(app, "a@x.fr")
    chat_id = c.post("/api/v1/chats", json={}).json()["id"]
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


def test_a_turn_past_its_timeout_ends_in_error_and_frees_the_chat():
    app = app_with(delay=5.0, timeout=0.2)
    with TestClient(app):
        c = login(app, "a@x.fr")
        chat = c.post("/api/v1/chats", json={}).json()
        r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Long ?"})
        assert "délai dépassé" in r.text
        _wait(c, chat["id"])
        runs = c.get("/api/v1/runs").json()
        assert runs[0]["status"] == "error" and "délai" in runs[0]["error"]
