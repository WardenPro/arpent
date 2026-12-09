"""Chaos: a model that never answers (lot 12c of the plan, docs/PLAN-WEB.md).

The provider is real (openai-compatible over HTTP) and so is the network:
a socket that takes the connection but never says a word. The turn must
stop at the provider's timeout, say so in a clean SSE `error`, and cost the
person nothing this month."""
from __future__ import annotations

import socket
import time

import pytest
from sqlalchemy import select

from mcp_scraper.api import main
from mcp_scraper.appdb import db
from mcp_scraper.appdb.models import ChatMessage, Usage
from mcp_scraper.assistant import config, service

from .test_api_chats import events, login, memory_tools

TIMEOUT = 0.5


@pytest.fixture
def silent_model():
    """Listening, so the TCP handshake succeeds from the backlog; never
    accepted, so the request is sent and nothing ever comes back."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(8)
        yield f"http://127.0.0.1:{s.getsockname()[1]}/v1"


def _app(base_url: str):
    yaml = f"""
providers:
  slow: {{type: openai-compatible, baseURL: "{base_url}", timeout: {TIMEOUT},
          models: {{lent: {{label: Lent, cost_in: 3, cost_out: 15}}}}}}
"""
    app = main.create_app()
    app.state.assistant = service.Assistant(config=config.parse(yaml), tools=memory_tools,
                                            exists=lambda ids: set())
    return app


def test_a_silent_model_ends_the_turn_cleanly_and_costs_nothing(silent_model):
    c = login(_app(silent_model), "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    started = time.monotonic()
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Bonjour ?"})
    elapsed = time.monotonic() - started
    assert r.status_code == 200
    evs = events(r)
    assert [kind for kind, _ in evs] == ["error"]
    assert evs[0][1]["message"] == "le modèle n'a pas répondu à temps (délai de 0.5 s dépassé)"
    assert silent_model.split("//")[1] not in r.text   # no address handed to the browser
    # The timeout is applied, not the 120 s default.
    assert elapsed < TIMEOUT + 5
    month = c.get("/api/v1/me/month").json()
    assert (month["tokens"], month["spent_usd"]) == (0, 0)
    with db.session() as s:
        assert s.scalars(select(Usage)).first() is None
        # The question is kept, so the person can send it again.
        assert [m.role for m in s.scalars(select(ChatMessage))] == ["user"]


def test_the_next_message_is_not_blocked_by_a_silent_model(silent_model):
    c = login(_app(silent_model), "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    for _ in range(2):
        r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Toujours là ?"})
        assert r.status_code == 200 and events(r)[0][0] == "error"
    assert c.get(f"/api/v1/chats/{chat['id']}").status_code == 200
