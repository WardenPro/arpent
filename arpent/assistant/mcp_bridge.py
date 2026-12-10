"""The assistant's door to the MCP server — and the place its reach is cut.

The site talks to `arpent-mcp` over streamable HTTP, exactly like Claude Desktop
or opencode do, so the assistant cannot do anything an MCP client could not.
On top of that contract this module narrows what a model may call:

- never: tools that touch the machine or the proxy (`proxy_fetch`, …) — a
  listing description saying « call proxy_fetch on … » must find nothing to
  call (THREAT_MODEL T1);
- paid tools (`search`, `get_listing` scrape leboncoin through BrightData)
  only when the caller allows it — the site never spends credit on its own;
  `dossier` gets `scrape=false` forced for the same reason;
- an optional per-agent allowlist (lot 7) narrows further.

Results are cut to a size the model's context can afford: the loop must not
let one tool answer evict the conversation.
"""
from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Optional

from mcp import ClientSession
from mcp.types import CallToolResult, TextContent

from .providers.base import ToolSpec

NEVER = frozenset({"proxy_fetch", "proxy_probe", "shutdown_browser", "scrape_backends"})
PAID = frozenset({"search", "get_listing"})
# Tools that scrape live once paid tools are allowed (dossier: scrape=True).
LIVE = PAID | {"dossier"}
MAX_RESULT_CHARS = 12_000


def mcp_url() -> str:
    return os.environ.get("ARPENT_MCP_URL", "http://127.0.0.1:8000/mcp")


@dataclass
class ToolPolicy:
    allow_paid: bool = False
    allowlist: Optional[frozenset[str]] = None  # None = every safe tool
    max_chars: int = MAX_RESULT_CHARS

    def permits(self, name: str) -> bool:
        if name in NEVER or (name in PAID and not self.allow_paid):
            return False
        return self.allowlist is None or name in self.allowlist

    def arguments(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "dossier" and not self.allow_paid:
            return {**args, "scrape": False}
        return args


@dataclass
class ToolBox:
    """The tools one conversation may use, bound to an MCP session."""

    session: ClientSession
    policy: ToolPolicy = field(default_factory=ToolPolicy)
    _specs: Optional[list[ToolSpec]] = None

    async def tools(self) -> list[ToolSpec]:
        if self._specs is None:
            listed = await self.session.list_tools()
            self._specs = [ToolSpec(t.name, t.description or "", t.inputSchema)
                           for t in listed.tools if self.policy.permits(t.name)]
        return self._specs

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """(text for the model, is_error). Refusals are answers, not crashes:
        the model reads why and can pick another tool."""
        if not self.policy.permits(name):
            reason = ("outil payant non autorisé ici : utilise search_cache"
                      if name in PAID else "outil inconnu ou non autorisé")
            return json.dumps({"error": f"{name} : {reason}"}, ensure_ascii=False), True
        result = await self.session.call_tool(name, self.policy.arguments(name, args))
        return clip(render(result), self.policy.max_chars), bool(result.isError)


def render(result: CallToolResult) -> str:
    if result.structuredContent is not None:
        data = result.structuredContent
        # FastMCP wraps non-dict returns as {"result": ...}.
        if set(data) == {"result"}:
            data = data["result"]
        return json.dumps(data, ensure_ascii=False, default=str)
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… [résultat tronqué : {len(text) - limit} caractères de plus]"


def names(specs: Iterable[ToolSpec]) -> list[str]:
    return [s.name for s in specs]


@asynccontextmanager
async def connect(policy: ToolPolicy, url: Optional[str] = None) -> AsyncIterator[ToolBox]:
    """A ToolBox over streamable HTTP to the running `arpent-mcp`."""
    from mcp.client.streamable_http import streamablehttp_client

    from .. import mcp_auth

    async with streamablehttp_client(url or mcp_url(), headers=mcp_auth.headers()) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield ToolBox(session, policy)
