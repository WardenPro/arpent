"""The assistant's door to the MCP server — and the place its reach is cut.

The site talks to `arpent-mcp` over streamable HTTP, exactly like Claude Desktop
or opencode do, so the assistant cannot do anything an MCP client could not.
On top of that contract this module narrows what a model may call:

- never: tools that touch the machine or the proxy (`proxy_fetch`, …) — a
  listing description saying « call proxy_fetch on … » must find nothing to
  call (THREAT_MODEL T1);
- paid tools (`search`, `get_listing` scrape leboncoin through BrightData)
  only when the caller allows it: an admin's conversation or veille, and the
  worker's re-reading of prices under its own ceiling (worker/prices.py). The
  site itself reads the page of an ad stored in part (`ToolBox._read_page`);
  `dossier` gets `scrape=false` forced for the same reason;
- an optional per-agent allowlist (lot 7) narrows further.

Results are cut to a size the model's context can afford: the loop must not
let one tool answer evict the conversation.

A server that dies or restarts in the middle of a call is noticed within
seconds (`ToolBox` pings it while it waits), not when the call's own delay
runs out: the SDK drops the error of a broken SSE response, so without the
ping a `get_listing` caught by a restart waited its full 180 s, and every
later call of the turn failed on the dead session. The box then opens a new
session (`Link`) for the calls that follow.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Optional, TypeVar

import anyio
from mcp import ClientSession
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED, CallToolResult, TextContent

from .. import brd_secrets, cars
from ..tools import keywords
from .providers.base import ToolSpec

NEVER = frozenset({"proxy_fetch", "proxy_probe", "shutdown_browser", "scrape_backends"})
PAID = frozenset({"search", "get_listing"})
# Tools that scrape live once paid tools are allowed (dossier: scrape=True).
LIVE = PAID | {"dossier"}
MAX_RESULT_CHARS = 12_000
PROPERTY_PAGE_CHARS = 32_000
MIN_EXCERPT_CHARS = 128
# While a call runs, the server is pinged this often; a ping that fails means
# it is gone. One that only times out does not: a busy server is still there.
PING_EVERY_S = 10.0
PING_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 15.0
CLOSE_TIMEOUT_S = 5.0
# An ad stored in part has its own page read before its facts are given, for an
# admin or, within daily limits, a member (`ToolPolicy.read_pages`): at most this
# many pages an answer, each one waited for this long (the Web Unlocker takes 20
# to 130 s), and paid for once in the life of the ad, whose whole text is stored.
READ_PAGES = 3
READ_PAGE_S = 120.0
# What the SDK answers for a session id the server does not know (a 404):
# the server restarted. Positive, as the SDK writes it.
SESSION_TERMINATED = 32600

log = logging.getLogger(__name__)
T = TypeVar("T")


def mcp_url() -> str:
    return os.environ.get("ARPENT_MCP_URL", "http://127.0.0.1:8000/mcp")


@dataclass
class ToolPolicy:
    allow_paid: bool = False
    allowlist: Optional[frozenset[str]] = None  # None = every safe tool
    max_chars: Optional[int] = None
    # Pages of ads stored in part the site may read by itself, paid.
    read_pages: int = 0
    # Asked before each of them, with its backend: whether it may be paid for
    # (a member's daily limits, `ad_pages`). None, an admin's: always.
    claim: Optional[Callable[[str], bool]] = None

    def permits(self, name: str) -> bool:
        if name in NEVER or (name in PAID and not self.allow_paid) or not cars.offers(name):
            return False
        return self.allowlist is None or name in self.allowlist

    def arguments(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "dossier" and not self.allow_paid:
            return {**args, "scrape": False}
        return args


class Lost(Exception):
    """The MCP server went away. `ran`: the call may have reached it (and been
    billed), so it must not be sent again on its own."""

    def __init__(self, ran: bool):
        super().__init__("ran" if ran else "unsent")
        self.ran = ran


def _lost(e: BaseException) -> Optional[Lost]:
    """The `Lost` a failure of the session means, or None for any other error."""
    if isinstance(e, Lost):
        return e
    if isinstance(e, McpError) and e.error.code == SESSION_TERMINATED:
        return Lost(ran=False)  # refused by a restarted server: never ran
    if isinstance(e, McpError) and e.error.code == CONNECTION_CLOSED:
        return Lost(ran=True)
    if isinstance(e, (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream)):
        return Lost(ran=False)  # the transport was already down: nothing was sent
    return None


@dataclass
class ToolBox:
    """The tools one conversation may use, bound to an MCP session. With a
    `link`, a session the server dropped is replaced by a new one."""

    session: ClientSession
    policy: ToolPolicy = field(default_factory=ToolPolicy)
    link: Optional[Link] = None
    ping_every: float = PING_EVERY_S
    ping_timeout: float = PING_TIMEOUT_S
    # Calls that may have run, and been billed, without their result coming back.
    lost_calls: int = 0
    pages_read: int = 0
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
            return _error(name, reason), True
        args = self.policy.arguments(name, args)
        for attempt in range(2):
            try:
                result = await self._watched(self.session.call_tool(name, args))
                if name == "listing_facts" and await self._read_page(result):
                    result = await self._watched(self.session.call_tool(name, args))
                return _answer(name, args, result, self.policy.max_chars)
            except Exception as e:
                lost = _lost(e)
                if lost is None:
                    raise
            log.warning("MCP session lost during %s (%s)", name, lost)
            self.lost_calls += lost.ran
            if not await self._reconnect():
                return _error(name, "le serveur d'outils ne répond plus, réessaie plus tard"), True
            if lost.ran or attempt:
                # Sent again, a paid call could be paid twice: the model decides.
                return _error(name, "le serveur d'outils a redémarré pendant l'appel, "
                                    "résultat perdu ; relance-le si tu en as encore besoin"), True
        raise AssertionError("unreachable")  # pragma: no cover

    async def _read_page(self, facts: CallToolResult) -> bool:
        """Whether the own page of an ad stored in part was read, so that its facts
        can be asked again. Neither the ad's address nor the moment is the model's
        to choose, and a page that fails leaves the facts as they were."""
        if facts.isError or self.pages_read >= self.policy.read_pages:
            return False
        try:
            data = json.loads(render(facts))
        except ValueError:
            return False  # `_answer` says it is unreadable
        if not isinstance(data, dict) or not data.get("incomplete"):
            return False
        backend = brd_secrets.backend_for(data["listing"]["site"])
        if backend is None or self.policy.claim is not None and not self.policy.claim(backend):
            return False
        self.pages_read += 1
        ask = {"url": data["listing"]["url"], "backend": backend}
        try:
            page = await asyncio.wait_for(
                self._watched(self.session.call_tool("get_listing", ask)), READ_PAGE_S)
        except Exception as e:  # noqa: BLE001 — the facts already read are still an answer
            lost = _lost(e)
            self.lost_calls += lost is not None and lost.ran
            log.warning("the page of an ad could not be read: %s", type(e).__name__)
            return False
        return not page.isError

    async def _watched(self, call: Awaitable[T]) -> T:
        """`call`'s result, or `Lost` as soon as the server is known to be gone:
        a ping it refuses, or the session closed under the call."""
        session = self.session
        task: asyncio.Future[T] = asyncio.ensure_future(call)
        # The task holding the session: when its transport crashes, the SDK
        # closes the session without failing the requests still waiting.
        holder = self.link.holder() if self.link else None
        ping: Optional[asyncio.Future[Any]] = None
        try:
            while True:
                waiting: set[asyncio.Future[Any]] = {task}
                waiting |= {f for f in (holder, ping) if f is not None}
                done, _ = await asyncio.wait(
                    waiting, timeout=self.ping_every if ping is None else self.ping_timeout,
                    return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    return task.result()
                if holder is not None and holder in done:
                    raise Lost(ran=True)
                if ping is not None and ping in done:
                    failure, ping = ping.exception(), None
                    if failure is not None:
                        if _lost(failure) is None:
                            raise failure
                        raise Lost(ran=True) from failure  # the call is gone with it
                elif ping is None:
                    ping = asyncio.ensure_future(session.send_ping())
                else:  # unanswered: a busy server is still a server
                    ping.cancel()
                    ping = None
        finally:
            pending = {f for f in (task, ping) if f is not None and not f.done()}
            for f in pending:
                f.cancel()
            if pending:
                await asyncio.wait(pending)

    async def _reconnect(self) -> bool:
        if self.link is None:
            return False
        try:
            self.session = await self.link.open()
        except Exception as e:  # noqa: BLE001 — still down: the call says so
            log.warning("MCP reconnection failed: %s", type(e).__name__)
            return False
        return True


def _error(name: str, reason: str) -> str:
    return json.dumps({"error": f"{name} : {reason}"}, ensure_ascii=False)


class Link:
    """One MCP session at a time to `url`, held open by a task of its own.

    The SDK's transport is a task group, which only the task that entered it
    may leave: a reconnection asked from inside `asyncio.wait_for` (its own
    task before Python 3.12) could not close the dead session otherwise. And
    a transport that crashes cancels that holding task, not the turn."""

    def __init__(self, url: str, headers: Optional[dict[str, str]] = None,
                 open_timeout: float = OPEN_TIMEOUT_S):
        self.url, self.headers, self.open_timeout = url, headers, open_timeout
        self._held: Optional[tuple[asyncio.Task[None], asyncio.Event]] = None

    async def open(self) -> ClientSession:
        """A new initialised session; the previous one, if any, is closed."""
        await self.close()
        ready: asyncio.Future[ClientSession] = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()
        self._held = (asyncio.create_task(self._hold(ready, stop)), stop)
        try:
            return await asyncio.wait_for(asyncio.shield(ready), self.open_timeout)
        except BaseException:
            await self.close()
            if ready.done() and not ready.cancelled():
                ready.exception()  # retrieved: no "never retrieved" warning
            raise

    def holder(self) -> Optional[asyncio.Task[None]]:
        """The task holding the current session: done once that session is."""
        return self._held[0] if self._held else None

    async def close(self) -> None:
        held, self._held = self._held, None
        if held is None:
            return
        task, stop = held
        stop.set()
        done, _ = await asyncio.wait({task}, timeout=CLOSE_TIMEOUT_S)
        if not done:  # a DELETE to a server that does not answer
            task.cancel()
            await asyncio.wait({task})

    async def _hold(self, ready: asyncio.Future[ClientSession], stop: asyncio.Event) -> None:
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client

        try:
            # The SDK's own client (30 s, 300 s to read the stream): what the
            # deprecated `streamablehttp_client(url, headers=...)` built itself.
            async with (create_mcp_http_client(headers=self.headers) as http,
                        streamable_http_client(self.url, http_client=http) as (read, write, _)):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    ready.set_result(session)
                    await stop.wait()
        except Exception as e:  # noqa: BLE001 — reported to `open`, or the session just ends
            if not ready.done():
                ready.set_exception(e)
            else:
                log.info("MCP session ended: %s", type(e).__name__)
        finally:
            if not ready.done():
                ready.cancel()


def render(result: CallToolResult) -> str:
    if result.structuredContent is not None:
        data = result.structuredContent
        # FastMCP wraps non-dict returns as {"result": ...}.
        if set(data) == {"result"}:
            data = data["result"]
        return json.dumps(data, ensure_ascii=False, default=str)
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def _answer(name: str, args: dict, result: CallToolResult, limit: Optional[int]) -> tuple[str, bool]:
    text = render(result)
    properties = name == "search_cache" and args.get("kind") != "car"
    if result.isError or not (properties or name in {"detect_underpriced", "listing_facts"}):
        return clip(text, MAX_RESULT_CHARS if limit is None else limit), bool(result.isError)
    budget = PROPERTY_PAGE_CHARS if limit is None else limit
    try:
        page = json.loads(text)
    except ValueError:
        page = None  # equivalent mutant: both None and "" fail the object check below.
    if not isinstance(page, dict):
        return _error(name, "réponse illisible"), True
    answer = _property_page(page, args.get("q"), budget)
    if len(answer) <= budget:
        return answer, False
    if name == "listing_facts":
        # A long list of quoted rents can outweigh the original ad itself.
        page.pop("facts", None)
        page["note"] = "Données locatives extraites trop volumineuses. Lis la description originale."
        answer = _json(page)
        if len(answer) <= budget:
            return answer, False
        return _error(name, "extrait trop volumineux"), True
    return _error(name, "résultat trop volumineux, demande moins de biens"), True


def _json(data: dict) -> str:
    # equivalent mutant: ensure_ascii=None is falsy too.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _property_page(page: dict, q: Optional[str], limit: int) -> str:
    """Keep the whole page in the model's context, sharing space between descriptions."""
    rows = page.get("listings")
    if not rows:
        return _json(page)
    # present_listings fetches photos by id. URLs can outweigh the whole description.
    for row in rows:
        row.pop("images", None)
    result = _json(page)
    if len(result) <= limit:
        return result

    descriptions = [row["excerpt"] for row in rows]
    if fitted := _fit(page, descriptions, q, limit):
        return fitted

    # On a crowded page even the metadata can be too large. Keep a way to
    # read every ad and use any space left for the matching passages.
    page["note"] = "Résultats abrégés. Relance search_cache avec page_size=5 pour lire les fiches."
    page["listings"] = [_brief(row) for row in rows]
    return _fit(page, descriptions, q, limit) or _json(page)


def _fit(page: dict, descriptions: list[str], q: Optional[str], limit: int) -> Optional[str]:
    rows = page["listings"]
    for row in rows:
        row["excerpt"] = ""
    size = (limit - len(_json(page))) // len(rows)
    while size >= MIN_EXCERPT_CHARS:
        for i, row in enumerate(rows):
            row["excerpt"] = keywords.excerpt(descriptions[i], q, size)
        result = _json(page)
        if len(result) <= limit:
            return result
        size //= 2  # Quotes, backslashes and control characters expand in JSON.

    for row in rows:
        del row["excerpt"]
    return None


def _brief(row: dict) -> dict:
    keys = ("id", "price", "surface", "city", "dpe", "price_warning")
    brief = {key: row[key] for key in keys if row.get(key) is not None}
    if title := row.get("title"):
        brief["title"] = keywords.excerpt(title, None, 100)
    if market := row.get("market"):
        brief["market"] = {"score": market["score"], "decote_pct": market["decote_pct"]}
    return brief


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… [résultat tronqué : {len(text) - limit} caractères de plus]"


def names(specs: Iterable[ToolSpec]) -> list[str]:
    return [s.name for s in specs]


@asynccontextmanager
async def connect(policy: ToolPolicy, url: Optional[str] = None) -> AsyncIterator[ToolBox]:
    """A ToolBox over streamable HTTP to the running `arpent-mcp`."""
    from .. import mcp_auth

    link = Link(url or mcp_url(), mcp_auth.headers())
    session = await link.open()
    try:
        yield ToolBox(session, policy, link=link)
    finally:
        await link.close()
