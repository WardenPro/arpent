"""The MCP bridge over the SDK's in-memory transport: the real server, the real
protocol, no network."""
from __future__ import annotations

import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from mcp_scraper import server
from mcp_scraper.assistant.mcp_bridge import NEVER, ToolBox, ToolPolicy, clip, names


async def test_the_default_policy_hides_paid_and_dangerous_tools():
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        tb = ToolBox(session)
        listed = names(await tb.tools())
        assert "search_cache" in listed and "borrowing_capacity" in listed
        assert not set(listed) & (NEVER | {"search", "get_listing"})
        # Cached: listing twice asks the server once.
        assert await tb.tools() is await tb.tools()


async def test_calls_return_text_and_refusals_are_answers():
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        tb = ToolBox(session)
        text, err = await tb.call("borrowing_capacity", {"income_monthly": 3000, "rate_pct": 3})
        assert not err and json.loads(text)["price_max"] > 0
        text, err = await tb.call("search", {"query": "maison"})
        assert err and "search_cache" in json.loads(text)["error"]
        text, err = await tb.call("proxy_fetch", {"url": "http://169.254.169.254/"})
        assert err and "non autorisé" in json.loads(text)["error"]


async def test_allowlist_and_paid_opt_in():
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        tb = ToolBox(session, ToolPolicy(allow_paid=True, allowlist=frozenset({"search", "guide", "proxy_fetch"})))
        assert sorted(names(await tb.tools())) == ["guide", "search"]  # NEVER wins over the allowlist


def test_dossier_never_scrapes_unless_allowed():
    assert ToolPolicy().arguments("dossier", {"q": "x", "scrape": True})["scrape"] is False
    assert ToolPolicy(allow_paid=True).arguments("dossier", {"scrape": True})["scrape"] is True
    assert ToolPolicy().arguments("guide", {"intent": "x"}) == {"intent": "x"}


@pytest.mark.parametrize("n", [10, 10_000])
def test_clip(n):
    out = clip("x" * n, 100)
    assert len(out) <= 100 + 60
    assert ("tronqué" in out) == (n > 100)
