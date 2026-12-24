"""The MCP bridge over the SDK's in-memory transport: the real server, the real
protocol, no network."""
from __future__ import annotations

import asyncio
import json

import anyio
import pytest
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CONNECTION_CLOSED, CallToolResult, ErrorData, TextContent

from arpent import brd_secrets, server
from arpent.assistant import mcp_bridge as bridge
from arpent.assistant.mcp_bridge import NEVER, ToolBox, ToolPolicy, clip, names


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
        small = ToolBox(session, ToolPolicy(max_chars=20))
        assert await small.call("borrowing_capacity", {"income_monthly": 3000, "rate_pct": 3}) == (
            clip(text, 20), False)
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


def _reply(data, *, args=None, name="search_cache", limit=None):
    result = CallToolResult(content=[], structuredContent=data)
    return bridge._answer(name, args or {}, result, limit)


@pytest.mark.parametrize("kind", ["for_sale", "for_rent"])
def test_real_estate_uses_whole_records_and_keeps_the_explicit_budget(kind):
    row = {"id": "a", "price": 149_000, "images": ["https://example.org/a"],
           "excerpt": 'Jardin "arboré".\n' * 255 + "Accès piscine."}
    page = {"listings": [row], "total": 22, "page": 2, "page_size": 1}
    text, err = _reply(page, args={"kind": kind, "q": "piscine"}, limit=1000)
    assert not err and len(text) <= 1000
    data = json.loads(text)
    assert (data["total"], data["page"], data["page_size"]) == (22, 2, 1)
    [item] = data["listings"]
    assert item["id"] == "a" and item["price"] == 149_000
    assert "images" not in item and "Accès piscine." in item["excerpt"]
    assert "Accès" in text
    assert row["images"] == ["https://example.org/a"]
    assert _reply({"listings": []}) == ('{"listings":[]}', False)


def test_large_pages_keep_all_ids_scores_and_sale_warnings():
    rows = [{"id": str(i), "price": 90_000, "title": "Appartement", "city": "Nancy",
             "surface": 48, "dpe": "B", "market": {"decote_pct": 12.5, "score": 0.41},
             "url": "https://example.org/" + "x" * 250, "excerpt": "jardin " * 800 + "Sans piscine."}
            for i in range(100)]
    rows[-1].update(price_warning="Viager", market=None)
    text, err = _reply({"total": 107, "listings": rows}, args={"q": "piscine"})
    assert not err and len(text) <= 32_000
    page = json.loads(text)
    assert page["note"] == "Résultats abrégés. Relance search_cache avec page_size=5 pour lire les fiches."
    assert page["total"] == 107
    for row in page["listings"]:
        assert row.pop("excerpt").endswith("Sans piscine.")
    expected = [{k: v for k, v in row.items() if k not in ("excerpt", "url") and v is not None}
                for row in rows]
    assert page["listings"] == expected


def test_long_titles_can_still_be_identified_when_no_description_fits():
    rows = [{"id": str(i), "title": "a" * 300, "excerpt": "x" * 500, "price": 84_000} for i in range(100)]
    rows[-1]["title"] = None
    text, err = _reply({"listings": rows}, limit=15_000)
    assert not err and len(text) <= 15_000
    listings = json.loads(text)["listings"]
    assert listings[:-1] == [{"id": str(i), "title": "a" * 99 + "…", "price": 84_000} for i in range(99)]
    assert listings[-1] == {"id": "99", "price": 84_000}


def test_exact_character_budget_counts_json_overhead_and_escapes():
    short = {"listings": [{"id": "a", "excerpt": "jardin"}]}
    full = '{"listings":[{"id":"a","excerpt":"jardin"}]}'
    assert _reply(short, limit=len(full)) == (full, False)
    empty = '{"listings":[{"id":"a","excerpt":""}]}'
    for ch, available, count in (("x", 128, 127), ('"', 360, 179)):
        text, err = _reply({"listings": [{"id": "a", "excerpt": ch * 500}]}, limit=len(empty) + available)
        assert not err and len(text) <= len(empty) + available
        assert json.loads(text)["listings"] == [{"id": "a", "excerpt": ch * count + "…"}]


@pytest.mark.parametrize("name", ["listing_facts", "detect_underpriced"])
def test_detailed_property_results_do_not_break_at_12000(name):
    page = {"description": 'Entrée "chambre"\n' * 750}
    text, err = _reply(page, name=name)
    assert not err and len(text) > 12_000 and json.loads(text) == page
    text, err = _reply(page, name=name, limit=len(text))
    assert not err and json.loads(text) == page
    text, err = _reply(page, name=name, limit=len(text) - 1)
    reason = ("extrait trop volumineux" if name == "listing_facts" else
              "résultat trop volumineux, demande moins de biens")
    assert err and json.loads(text) == {"error": f"{name} : {reason}"}


def test_fact_quotes_that_overflow_the_budget_leave_the_original_text_readable():
    page = {"listing": {"id": "a"}, "description": "Loué 500 € par mois.", "part": 1, "parts": 1}
    expected = {**page, "note": "Données locatives extraites trop volumineuses. Lis la description originale."}
    size = len(json.dumps(expected, ensure_ascii=False, separators=(",", ":")))
    text, err = _reply({**page, "facts": {"lots": ["x" * 500]}}, name="listing_facts", limit=size)
    assert not err and len(text) == size and json.loads(text) == expected


def test_legacy_tool_budget_and_mcp_errors_are_preserved():
    data = {"lots": "a" * 20_000}
    for name in ("search_cache", "dvf"):
        text, err = _reply(data, name=name, args={"kind": "car"} if name == "search_cache" else {})
        assert not err and text == clip(json.dumps(data), 12_000)
        assert _reply(data, name=name, args={"kind": "car"}, limit=20)[0] == clip(json.dumps(data), 20)
    plain = CallToolResult(content=[TextContent(type="text", text="erreur")], isError=True)
    assert bridge._answer("search_cache", {}, plain, None) == ("erreur", True)
    plain.isError = False
    for raw in ("erreur", "[]"):
        plain.content = [TextContent(type="text", text=raw)]
        text, err = bridge._answer("search_cache", {}, plain, None)
        assert err and json.loads(text) == {"error": "search_cache : réponse illisible"}


# ---------- the own page of an ad stored in part ----------

PART = {"listing": {"site": "leboncoin", "url": "https://www.leboncoin.fr/ad/x/1"},
        "description": "Immeuble…", "incomplete": "le début seulement"}
FULL = {"listing": PART["listing"], "description": "Immeuble. Toiture à prévoir."}


class Pages:
    """A session whose ads are stored in part until their page is read."""

    def __init__(self, page=None, facts=PART, error=False):
        self.page, self.facts, self.calls = page or CallToolResult(content=[]), facts, []
        self.error = error

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        if name == "get_listing":
            if isinstance(self.page, Exception):
                raise self.page
            if self.page == "never":
                await asyncio.sleep(60)
            return self.page
        read = any(n == "get_listing" for n, _ in self.calls)
        facts = FULL if read and self.facts is PART and not self.page_failed() else self.facts
        # As FastMCP answers a bare `dict`: text, and nothing structured.
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(facts))],
                              isError=self.error)

    def page_failed(self):
        return isinstance(self.page, (Exception, str)) or self.page.isError

    async def send_ping(self):
        return None


def reader(session, pages=1, **kw):
    return ToolBox(session, ToolPolicy(read_pages=pages, **kw))


@pytest.fixture
def unlocker(monkeypatch):
    monkeypatch.setattr(brd_secrets, "backends", lambda: {
        "unlocker": True, "residential": False, "datacenter": False})


async def test_the_page_of_an_ad_stored_in_part_is_read_before_its_facts(unlocker):
    session = Pages()
    box = reader(session)
    text, err = await box.call("listing_facts", {"listing_id": "1"})
    assert not err and json.loads(text) == FULL
    assert session.calls == [
        ("listing_facts", {"listing_id": "1"}),
        ("get_listing", {"url": PART["listing"]["url"], "backend": "unlocker"}),
        ("listing_facts", {"listing_id": "1"})]
    # Still no tool the model could call, and no more pages than allowed.
    assert not box.policy.permits("get_listing")
    session.calls.clear()
    assert json.loads((await box.call("listing_facts", {"listing_id": "2"}))[0]) == PART
    assert [n for n, _ in session.calls] == ["listing_facts"]


async def test_no_page_is_read_without_need_or_leave(unlocker, monkeypatch):
    for session, pages, name in ((Pages(), 0, "listing_facts"), (Pages(facts=FULL), 1, "listing_facts"),
                                 (Pages(), 1, "search_cache")):
        await reader(session, pages).call(name, {"listing_id": "1"})
        assert [n for n, _ in session.calls] == [name]
    for unread in (Pages(facts={"error": "annonce inconnue"}), Pages(error=True)):
        await reader(unread).call("listing_facts", {"listing_id": "1"})
        assert len(unread.calls) == 1
    unreadable = Pages(facts=["not", "an", "object"])
    text, err = await reader(unreadable).call("listing_facts", {"listing_id": "1"})
    assert err and "illisible" in json.loads(text)["error"] and len(unreadable.calls) == 1
    # No paid backend for that site: never the visitor's own browser instead.
    monkeypatch.setattr(brd_secrets, "backends", lambda: {
        "unlocker": False, "residential": False, "datacenter": True})
    session = Pages()
    await reader(session).call("listing_facts", {"listing_id": "1"})
    assert len(session.calls) == 1


async def test_a_members_page_is_claimed_before_it_is_read(unlocker):
    claimed = []

    def claim(answer):
        return lambda backend: claimed.append(backend) or answer

    refused = Pages()
    box = reader(refused, claim=claim(False))
    assert json.loads((await box.call("listing_facts", {"listing_id": "1"}))[0]) == PART
    assert len(refused.calls) == 1 and box.pages_read == 0 and claimed == ["unlocker"]
    allowed = Pages()
    text, _ = await reader(allowed, claim=claim(True)).call("listing_facts", {"listing_id": "1"})
    assert json.loads(text) == FULL and claimed == ["unlocker"] * 2
    # An ad already whole takes nothing from their day.
    await reader(Pages(facts=FULL), claim=claim(True)).call("listing_facts", {"listing_id": "1"})
    assert len(claimed) == 2


@pytest.mark.parametrize("page, lost", [
    (CallToolResult(content=[], isError=True), 0), (ValueError("parse"), 0), ("never", 0),
    (anyio.ClosedResourceError(), 0),
    (McpError(ErrorData(code=CONNECTION_CLOSED, message="closed")), 1),
])
async def test_a_page_that_fails_leaves_the_facts_already_read(unlocker, monkeypatch, page, lost):
    monkeypatch.setattr(bridge, "READ_PAGE_S", 0.05)
    session = Pages(page)
    box = reader(session, 2)
    text, err = await box.call("listing_facts", {"listing_id": "1"})
    assert not err and json.loads(text) == PART
    assert (box.pages_read, box.lost_calls) == (1, lost)  # tried is counted, and maybe paid
