"""/api/v1/chats and /api/v1/assistant/models: SSE answers from the scripted
model, the real MCP server in memory, persistence, isolation between users."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session
from sqlalchemy import select

from arpent import server
from arpent.api import main, ratelimit
from arpent.appdb import accounts, db
from arpent.appdb.models import ChatMessage, ToolCallLog, Usage
from arpent.assistant import config, mcp_bridge, service
from arpent.assistant.providers.fake import FakeProvider

PASSWORD = "correct horse battery"
# The site's assistant by itself: every tool and no specialist, its words streamed as they
# come. Left out, `agent_id` is the general agent (tests/test_assistant_figures.py).
ALONE = {"agent_id": None}
PROVIDERS = """
providers:
  local: {type: fake, models: {rapide: {label: Rapide, cost_in: 1, cost_out: 2}}}
"""
SCRIPT = [
    {"text": "Je calcule.", "tool_calls": [{"name": "borrowing_capacity",
                                            "arguments": {"income_monthly": 3000, "rate_pct": 3}}]},
    {"tool_calls": [{"name": "present_listings",
                     "arguments": {"title": "Annonces à Nancy", "listing_ids": ["a1"]}}]},
    {"text": "Votre budget est calculé."},
]


@asynccontextmanager
async def memory_tools(policy):
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        yield mcp_bridge.ToolBox(session, policy)


def app_with(script, tools=memory_tools):
    app = main.create_app()
    fake = FakeProvider(script)
    app.state.assistant = service.Assistant(
        config=config.parse(PROVIDERS), provider_for=lambda spec, model: fake,
        tools=tools, exists=lambda ids: {i for i in ids if i == "a1"})
    return app, fake


def login(app, email, admin=False, subscribed=True):
    """A subscriber by default: what a free account is refused is in test_api_paywall.py."""
    with db.session() as s:
        accounts.create_user(s, email, "X", PASSWORD, is_admin=admin).subscribed = subscribed
        s.commit()
    c = TestClient(app, base_url="https://testserver")
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c


def events(resp):
    out = []
    for chunk in resp.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in chunk.split("\n"))
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_models_hide_everything_but_labels():
    app, _ = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    body = c.get("/api/v1/assistant/models").json()
    assert body == {"models": [{"id": "local/rapide", "label": "Rapide", "provider": "local",
                                "tools": True, "vision": False, "default": True,
                                "price_level": 3}],
                    "council_default": None, "problems": []}


def test_a_conversation_streams_and_is_stored():
    app, fake = app_with(SCRIPT)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json=ALONE).json()
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Mon budget avec 3000 net ?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "private, no-store"
    assert r.headers["x-accel-buffering"] == "no"
    evs = events(r)
    types = [t for t, _ in evs]
    assert types[0] == "token" and types[-1] == "done"
    assert [d["name"] for t, d in evs if t == "tool_end"] == ["borrowing_capacity", "present_listings"]
    assert next(d for t, d in evs if t == "ui_block")["listing_ids"] == ["a1"]

    detail = c.get(f"/api/v1/chats/{chat['id']}").json()
    assert detail["chat"]["title"] == "Mon budget avec 3000 net ?"
    # Nothing was picked: the conversation keeps no model of its own (the usage
    # below says which one answered).
    assert detail["chat"]["model"] is None
    msgs = detail["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "assistant"]
    final = msgs[-1]
    assert final["content"] == "Votre budget est calculé."
    assert [t["name"] for t in final["tools"]] == ["borrowing_capacity", "present_listings"]
    assert final["blocks"][0]["title"] == "Annonces à Nancy"
    with db.session() as s:
        assert s.scalar(select(ToolCallLog.name).order_by(ToolCallLog.id)) == "borrowing_capacity"
        usage = s.scalars(select(Usage)).all()
        assert len(usage) == 3 and all(u.model == "local/rapide" for u in usage)
        assert usage[0].cost_usd == pytest.approx((usage[0].input_tokens + 2 * usage[0].output_tokens) / 1e6)
        roles = [m.role for m in s.scalars(select(ChatMessage).order_by(ChatMessage.id))]
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "assistant"]

    # A second message replays the history to the model.
    fake.script, fake.turn = [{"text": "Oui."}], 0
    c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Et à Metz ?"})
    seen = fake.seen[-1]
    assert seen[0].role == "system" and [m.role for m in seen[1:]][-2:] == ["assistant", "user"]
    assert len(c.get("/api/v1/chats").json()) == 1


def test_mcp_down_still_answers():
    @asynccontextmanager
    async def no_tools(policy):
        yield None

    app, _ = app_with([{"tool_calls": [{"name": "search_cache", "arguments": {}}]},
                       {"text": "Recherche indisponible."}], tools=no_tools)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={"title": "Test"}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}))
    assert not next(d for t, d in evs if t == "tool_end")["ok"]
    assert evs[-1][0] == "done"


def test_provider_errors_are_streamed():
    app, _ = app_with([{"error": "le fournisseur a répondu 401 : invalid key"}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}))
    assert evs == [("error", {"message": "le fournisseur a répondu 401 : invalid key"})]


def test_users_only_see_their_own_chats():
    app, _ = app_with(SCRIPT)
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    chat = alice.post("/api/v1/chats", json={"title": "Secret"}).json()
    for method, extra in (("get", {}), ("patch", {"json": {"title": "x"}}), ("delete", {}),
                          ("post", {"json": {"text": "x"}})):
        path = f"/api/v1/chats/{chat['id']}" + ("/messages" if method == "post" else "")
        assert getattr(bob, method)(path, **extra).status_code == 404
    assert bob.get("/api/v1/chats").json() == []
    assert alice.patch(f"/api/v1/chats/{chat['id']}", json={"title": "Renommé"}).json()["title"] == "Renommé"
    assert alice.delete(f"/api/v1/chats/{chat['id']}").status_code == 204
    assert alice.get(f"/api/v1/chats/{chat['id']}").status_code == 404


def test_validation_throttle_and_unknown_model(monkeypatch):
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()["id"]
    url = f"/api/v1/chats/{chat}/messages"
    assert c.post(url, json={"text": ""}).status_code == 422
    assert c.post(url, json={"text": "x" * 4001}).status_code == 422
    assert c.post(url, json={"text": "x", "model": "other/model"}).status_code == 400
    assert c.get("/api/v1/chats/not-a-chat-id").status_code == 422
    monkeypatch.setattr(ratelimit.CHAT, "limit", 2)
    assert c.post(url, json={"text": "1"}).status_code == 200
    assert c.post(url, json={"text": "2"}).status_code == 429
    # The CSRF header is required, like every write.
    del c.headers["X-CSRF-Token"]
    assert c.post("/api/v1/chats", json={}).status_code == 403


def test_problems_are_for_admins_and_no_config_means_no_model(monkeypatch, tmp_path):
    monkeypatch.setenv("ARPENT_PROVIDERS", str(tmp_path / "none.yaml"))
    app = main.create_app()
    admin = login(app, "boss@x.fr", admin=True)
    member = login(app, "m@x.fr")
    assert "assistant désactivé" in admin.get("/api/v1/assistant/models").json()["problems"][0]
    assert member.get("/api/v1/assistant/models").json() == {
        "models": [], "council_default": None, "problems": []}
    chat = member.post("/api/v1/chats", json={}).json()["id"]
    assert member.post(f"/api/v1/chats/{chat}/messages", json={"text": "x"}).status_code == 400


def test_an_ad_given_as_a_link_is_shown_as_a_card():
    """The model forgot present_listings and wrote links: the card goes out all the same,
    for the ads the cache knows (`a1`), in the order the answer names them."""
    linked = [{"text": "Voir [l'immeuble](https://www.leboncoin.fr/ad/ventes_immobilieres/a1) "
                       "et [l'autre](https://www.leboncoin.fr/ad/ventes_immobilieres/9999999999)."}]
    app, _ = app_with(linked)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "Un immeuble ?"}))
    assert [t for t, _ in evs][-2:] == ["ui_block", "done"]
    block = evs[-2][1]
    assert block["type"] == "listings" and block["listing_ids"] == ["a1"]
    final = c.get(f"/api/v1/chats/{chat['id']}").json()["messages"][-1]
    assert final["blocks"] == [block]


def test_no_second_card_when_the_model_showed_one():
    shown = [{"tool_calls": [{"name": "present_listings", "arguments": {
                 "title": "Annonces", "listing_ids": ["a1"]}}]},
             {"text": "La [meilleure](/annonces/a1)."}]
    app, _ = app_with(shown)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "?"}))
    assert [d["title"] for t, d in evs if t == "ui_block"] == ["Annonces"]


def test_a_link_to_an_unknown_ad_makes_no_card():
    app, _ = app_with([{"text": "Voir https://www.leboncoin.fr/ad/ventes_immobilieres/123456789"}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "?"}))
    assert "ui_block" not in [t for t, _ in evs]


TWO = """
providers:
  local:
    type: fake
    models: {rapide: {label: Rapide}, nano: {label: Nano}}
default_model: local/rapide
"""


def _turn_models(c, chat_id, **body):
    events(c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": "Bonjour", **body}))
    with db.session() as s:
        return [u.model for u in s.scalars(select(Usage).where(Usage.chat_id == chat_id)
                                           .order_by(Usage.id))]


def test_a_new_default_reaches_a_conversation_that_picked_none():
    app, _ = app_with([{"text": "Oui."}] * 4)
    app.state.assistant.config = config.parse(TWO)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    assert _turn_models(c, chat["id"]) == ["local/rapide"]
    # The file's default changes: the next turn runs on it, not on the old one.
    app.state.assistant.config = config.parse(TWO.replace("local/rapide", "local/nano"))
    assert _turn_models(c, chat["id"]) == ["local/rapide", "local/nano"]
    assert c.get(f"/api/v1/chats/{chat['id']}").json()["chat"]["model"] is None


def test_a_picked_model_stays_the_conversations_own():
    app, _ = app_with([{"text": "Oui."}] * 4)
    app.state.assistant.config = config.parse(TWO)
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    assert _turn_models(c, chat["id"], model="local/nano") == ["local/nano"]
    assert c.get(f"/api/v1/chats/{chat['id']}").json()["chat"]["model"] == "local/nano"
    # Sent without a model, the next turn keeps the one picked, not the default.
    assert _turn_models(c, chat["id"]) == ["local/nano", "local/nano"]
    # A picked model the file no longer offers gives way to the default.
    app.state.assistant.config = config.parse(TWO.replace("nano: {label: Nano}", "autre: {}"))
    assert _turn_models(c, chat["id"])[-1] == "local/rapide"


def test_an_agents_model_answers_when_nothing_was_picked():
    app, _ = app_with([{"text": "Oui."}] * 2)
    app.state.assistant.config = config.parse(TWO)
    c = login(app, "a@x.fr")
    agent = c.post("/api/v1/agents", json={"name": "Nano", "model": "local/nano"}).json()
    chat = c.post("/api/v1/chats", json={"agent_id": agent["id"]}).json()
    # Not the file's default (`local/rapide`): the agent's own model.
    assert _turn_models(c, chat["id"]) == ["local/nano"]
    assert c.get(f"/api/v1/chats/{chat['id']}").json()["chat"]["model"] is None
