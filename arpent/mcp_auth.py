"""A shared bearer token in front of the MCP server over HTTP.

The server's tools include paid ones (`search`) and a fetcher (`proxy_fetch`);
the site's API only offers the safe ones to the model, but that filter lives
in the API. Anything else that reaches the port (another container, a port
published by mistake) would get every tool. With `ARPENT_MCP_TOKEN` set, only a
client presenting it does.
"""
from __future__ import annotations

import hmac
import os
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def token() -> str:
    return os.getenv("ARPENT_MCP_TOKEN", "").strip()


def headers() -> dict[str, str]:
    """What a client of the server sends: the token when one is configured."""
    t = token()
    return {"Authorization": f"Bearer {t}"} if t else {}


def startup_problem(host: str, configured: str) -> str | None:
    """Why the HTTP server must not start, or None. Without a token it may
    only listen on loopback, where reaching it already means being local."""
    if configured or host in LOOPBACK:
        return None
    return (f"arpent-mcp --http sur {host} exige ARPENT_MCP_TOKEN : sans lui, n'importe quel "
            "client du réseau appellerait les outils payants")


class BearerAuth:
    """Pure ASGI: the streamed MCP responses pass through untouched, and the
    lifespan events of the wrapped app still reach it."""

    def __init__(self, app: ASGIApp, expected: str) -> None:
        self.app = app
        self.expected = f"Bearer {expected}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._authorized(scope):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"www-authenticate", b"Bearer")]})
            await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
            return
        await self.app(scope, receive, send)

    def _authorized(self, scope: Scope) -> bool:
        sent = dict(scope.get("headers") or []).get(b"authorization", b"")
        # Constant time: the comparison must not tell how much of it matched.
        return hmac.compare_digest(sent, self.expected)
