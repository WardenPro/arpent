"""Lot 14: BrightData credentials typed on the admin page, and the live
search they open to admins' conversations (and only theirs)."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

from arpent import brd_secrets
from arpent.api.routers import brightdata
from arpent.appdb import db
from arpent.appdb.models import AdPageDay, AuditLog
from arpent.assistant import agents, loop, mcp_bridge

from .test_api_chats import ALONE, app_with, events, login, memory_tools

KEY = "f" * 64
TOKEN = "brd-token-0123456789-wxyz"
PASSWORD = "p" * 16 + "9876"  # low entropy: not a key to gitleaks
URL = "/api/v1/admin/brightdata"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("ARPENT_SECRET_KEY", KEY)
    for name in brd_secrets.MANAGED:
        monkeypatch.delenv(name, raising=False)


def _field(status: dict, key: str) -> dict:
    return next(f for f in status["fields"] if f["key"] == key)


def test_members_and_requests_without_csrf_are_refused():
    app, _ = app_with([])
    member = login(app, "a@x.fr")
    assert member.get(URL).status_code == 403
    assert member.put(URL, json={"token": TOKEN}).status_code == 403
    assert member.post(f"{URL}/test", json={"kind": "unlocker"}).status_code == 403
    admin = login(app, "boss@x.fr", admin=True)
    admin.headers.pop("X-CSRF-Token")
    assert admin.put(URL, json={"token": TOKEN}).status_code == 403
    assert brd_secrets.get("BRD_TOKEN") is None


def test_a_saved_secret_is_never_sent_back_nor_audited():
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    r = admin.put(URL, json={"token": TOKEN, "zone": "unlocker_fr", "customer": "hl_1a2b3c4d",
                             "residential_zone": "resi", "residential_password": PASSWORD,
                             "max_usd_per_day": "3.5"})
    assert r.status_code == 200
    for body in (r.text, admin.get(URL).text):
        assert TOKEN not in body and PASSWORD not in body
    status = admin.get(URL).json()
    token = _field(status, "token")
    assert token == {"key": "token", "secret": True, "set": True, "source": "site", "hint": "…wxyz"}
    assert _field(status, "zone")["hint"] == "unlocker_fr"  # a setting is shown in full
    assert _field(status, "max_usd_per_day")["hint"] == "3.5"
    assert status["backends"] == {"unlocker": True, "residential": True, "datacenter": False}
    with db.session() as s:
        logs = s.scalars(select(AuditLog).where(AuditLog.action == "brightdata_updated")).all()
    assert len(logs) == 1 and TOKEN not in (logs[0].detail or "")
    assert "token" in (logs[0].detail or "") and "residential_password" in (logs[0].detail or "")


def test_an_empty_string_clears_and_a_missing_key_is_unchanged():
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    admin.put(URL, json={"token": TOKEN, "zone": "z1"})
    status = admin.put(URL, json={"token": ""}).json()
    assert not _field(status, "token")["set"] and _field(status, "zone")["hint"] == "z1"


def test_a_value_from_env_is_reported_as_such(monkeypatch):
    monkeypatch.setenv("BRD_TOKEN", "from-the-dotenv-file-1234")
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    token = _field(admin.get(URL).json(), "token")
    assert token["source"] == "env" and token["hint"] == "…1234"


def test_without_a_master_key_saving_is_refused(monkeypatch):
    monkeypatch.delenv("ARPENT_SECRET_KEY")
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    assert admin.get(URL).json()["encryption_ready"] is False
    r = admin.put(URL, json={"token": TOKEN})
    assert r.status_code == 400 and "ARPENT_SECRET_KEY" in r.json()["detail"]


@pytest.mark.parametrize("body", [
    {"customer": "not-an-id"}, {"zone": "a b"}, {"token": "x\ny"},
    {"max_usd_per_day": "-1"}, {"max_usd_per_day": "lots"}, {"other": "x"},
])
def test_malformed_values_are_refused(body):
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    assert admin.put(URL, json=body).status_code == 422


def test_the_connection_test_never_echoes_a_secret(monkeypatch):
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    admin.put(URL, json={"customer": "hl_1a2b3c4d", "datacenter_zone": "dc",
                         "datacenter_password": PASSWORD})

    async def leaky(cfg, session=None):
        return {"ok": False, "error": f"ProxyError: http://user:{cfg.password}@host refused"}

    monkeypatch.setattr("arpent.proxy_client.probe", leaky)
    out = admin.post(f"{URL}/test", json={"kind": "datacenter"}).json()
    assert out["ok"] is False and PASSWORD not in out["detail"] and "***" in out["detail"]
    missing = admin.post(f"{URL}/test", json={"kind": "unlocker"}).json()
    assert missing["ok"] is False and "incomplets" in missing["detail"]


def test_connection_tests_are_rate_limited(monkeypatch):
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    codes = [admin.post(f"{URL}/test", json={"kind": "unlocker"}).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_scrub_removes_every_configured_secret():
    brd_secrets.update({"BRD_TOKEN": TOKEN})
    assert brightdata.scrub(f"Bearer {TOKEN} rejected") == "Bearer *** rejected"


# --- live search in the site's assistant --------------------------------

ASK = [{"text": "ok"}]


def _offered(email: str, admin: bool) -> list[str]:
    app, fake = app_with(ASK)
    c = login(app, email, admin=admin)
    chat = c.post("/api/v1/chats", json=ALONE).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "cherche"}))
    assert evs[-1][0] == "done"
    system = fake.seen[0][0].content
    return [*fake.offered[0], "PAID_RULE" if "COÛTE" in system else ""]


def test_an_admin_gets_live_search_once_brightdata_is_set_up():
    assert "search" not in _offered("boss@x.fr", admin=True)  # nothing configured yet
    brd_secrets.update({"BRD_TOKEN": TOKEN})
    offered = _offered("boss2@x.fr", admin=True)
    assert "search" in offered and "get_listing" in offered and "PAID_RULE" in offered


def test_a_member_never_gets_live_search():
    brd_secrets.update({"BRD_TOKEN": TOKEN})
    offered = _offered("a@x.fr", admin=False)
    assert "search" not in offered and "PAID_RULE" not in offered


@pytest.mark.parametrize("admin, ready, pages", [
    (True, True, mcp_bridge.READ_PAGES), (False, True, mcp_bridge.READ_PAGES),
    (True, False, 0), (False, False, 0)])
@pytest.mark.parametrize("slug", ["investisseur-locatif", agents.GENERAL.slug])
def test_the_site_reads_an_ads_page_whoever_asks(monkeypatch, slug, admin, ready, pages):
    """Whichever agent answers, the general agent's specialists included, and
    without offering any of them a paid tool. A member's have daily limits."""
    if ready:
        brd_secrets.update({"BRD_TOKEN": TOKEN})
    seen = []

    @asynccontextmanager
    async def tools(policy):
        seen.append(policy)
        async with memory_tools(policy) as box:
            yield box

    ask = {"name": "consult_agents", "arguments": {
        "consultations": [{"agent": "investisseur-locatif", "question": "Quel cash-flow ?"}]}}
    script = [{"text": "", "tool_calls": [ask]}, *ASK * 2] if slug == agents.GENERAL.slug else ASK
    app, _ = app_with(script, tools)
    c = login(app, "boss@x.fr", admin=admin)
    name = agents.GENERAL.name if slug == agents.GENERAL.slug else agents.specialist(slug).name
    agent_id = next(a["id"] for a in c.get("/api/v1/agents").json() if a["name"] == name)
    chat = c.post("/api/v1/chats", json={"agent_id": agent_id}).json()
    evs = events(c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "cash-flow ?"}))
    assert evs[-1][0] == "done"
    assert len(seen) == (2 if slug == agents.GENERAL.slug else 1)
    assert [p.read_pages for p in seen] == [pages] * len(seen)
    assert not any(p.permits("get_listing") for p in seen)  # no agent of ours lists it
    # And were it on a specialist's list, it would still be refused.
    assert [p.allow_paid for p in seen[1:]] == [False] * (len(seen) - 1)
    with db.session() as s:
        for n, policy in enumerate(seen, 1):
            if admin or not ready:
                assert policy.claim is None
            else:
                assert policy.claim("unlocker")
                assert s.scalars(select(AdPageDay.pages)).all() == [n]
                s.rollback()


def test_an_agents_list_still_caps_paid_tools():
    seed = agents.SEED[0]
    assert "search" not in seed.tools
    policy = mcp_bridge.ToolPolicy(allow_paid=True, allowlist=frozenset(seed.tools))
    assert not policy.permits("search")
    assert agents.policy(None, paid=True).permits("search")
    assert not agents.policy(None).permits("search")


def test_live_tools_get_the_longer_delay_only_when_paid():
    def turn(paid: bool) -> loop.Turn:
        box = mcp_bridge.ToolBox(session=None, policy=mcp_bridge.ToolPolicy(allow_paid=paid))  # type: ignore[arg-type]
        return loop.Turn(provider=None, toolbox=box, exists=lambda ids: set())  # type: ignore[arg-type]

    assert loop.timeout_for(turn(True), "search") == loop.PAID_TOOL_TIMEOUT_S
    assert loop.timeout_for(turn(True), "dossier") == loop.PAID_TOOL_TIMEOUT_S
    assert loop.timeout_for(turn(True), "geocode") == loop.TOOL_TIMEOUT_S
    assert loop.timeout_for(turn(False), "dossier") == loop.TOOL_TIMEOUT_S
    assert loop.timeout_for(turn(True), "listing_facts") == loop.TOOL_TIMEOUT_S
    alone = loop.Turn(provider=None, toolbox=None, exists=lambda ids: set())  # type: ignore[arg-type]
    assert loop.timeout_for(alone, "listing_facts") == loop.TOOL_TIMEOUT_S


def test_the_facts_of_an_ad_are_waited_for_while_its_page_is_read():
    policy = mcp_bridge.ToolPolicy(read_pages=1)
    turn = loop.Turn(provider=None, toolbox=mcp_bridge.ToolBox(session=None, policy=policy),  # type: ignore[arg-type]
                     exists=lambda ids: set())
    assert loop.timeout_for(turn, "listing_facts") == loop.TOOL_TIMEOUT_S + mcp_bridge.READ_PAGE_S
    assert loop.timeout_for(turn, "search_cache") == loop.TOOL_TIMEOUT_S
