"""The MCP server over HTTP answers only a client holding ARPENT_MCP_TOKEN
(THREAT_MODEL T20): the paid and fetching tools are reachable through it."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from arpent import mcp_auth, server

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "0"}}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


# FastMCP keeps one session manager per server instance, and it runs once:
# each set-up gets a new one (mutmut's runs set this fixture up more than once
# per process), and the server gets its own back afterwards.
@pytest.fixture(scope="module")
def guarded():
    saved = server.mcp._session_manager
    server.mcp._session_manager = None
    try:
        app = mcp_auth.BearerAuth(server.mcp.streamable_http_app(), "s3cret")
        # The context manager runs the lifespan: the MCP session manager starts.
        with TestClient(app, base_url="http://localhost:8000") as c:
            yield c
    finally:
        server.mcp._session_manager = saved


@pytest.mark.parametrize("auth", [None, "Bearer nope", "s3cret", "Bearer s3cret2"])
def test_without_the_token_every_request_is_refused(guarded, auth):
    headers = {**ACCEPT, **({"Authorization": auth} if auth else {})}
    r = guarded.post("/mcp", json=INIT, headers=headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_with_the_token_the_server_answers(guarded):
    r = guarded.post("/mcp", json=INIT, headers={**ACCEPT, "Authorization": "Bearer s3cret"})
    assert r.status_code == 200, r.text
    assert "serverInfo" in r.text


@pytest.mark.parametrize("host,token,refused", [
    ("127.0.0.1", "", False), ("localhost", "", False), ("::1", "", False),
    ("0.0.0.0", "", True), ("10.0.0.5", "", True), ("0.0.0.0", "t", False),
])
def test_a_non_loopback_server_needs_a_token(host, token, refused):
    assert (mcp_auth.startup_problem(host, token) is not None) is refused


def test_the_bridge_sends_the_token_only_when_configured(monkeypatch):
    monkeypatch.delenv("ARPENT_MCP_TOKEN", raising=False)
    assert mcp_auth.headers() == {}
    monkeypatch.setenv("ARPENT_MCP_TOKEN", " abc ")
    assert mcp_auth.headers() == {"Authorization": "Bearer abc"}


def test_serving_on_all_interfaces_without_a_token_exits(monkeypatch):
    monkeypatch.setenv("MCP_HTTP_HOST", "0.0.0.0")
    monkeypatch.delenv("ARPENT_MCP_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="ARPENT_MCP_TOKEN"):
        server._serve_http()


def test_the_guarded_server_can_be_set_up_twice_in_one_process():
    # As mutmut's clean run does when this file's tests are not run in a row.
    for _ in range(2):
        gen = guarded.__wrapped__()
        client = next(gen)
        r = client.post("/mcp", json=INIT, headers={**ACCEPT, "Authorization": "Bearer s3cret"})
        assert r.status_code == 200, r.text
        gen.close()
