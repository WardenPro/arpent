"""Dev only: the demo opens already signed in.

At the end of a task the agent hands over a URL to the screen it changed
(CLAUDE.md, « Fin de tâche »). Behind the login page, opening it would take a
form first. With `e2e/server.py --auto-login` (what `arpent-serve demo`
starts), a browser without a live session gets the demo administrator's: the
session cookie is added to the request on its way in and set on the answer,
so the next requests carry it by themselves.

Never in the site: only e2e/server.py mounts it, and that server holds
nothing real (demo_env); its admin password is in the docs already.
Playwright starts the server without the flag, since its specs sign in and
out by themselves.
"""
from __future__ import annotations

import threading
from typing import Optional

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from arpent.api import auth
from arpent.appdb import accounts, db
from arpent.appdb.models import User


def _live(token: str) -> bool:
    with db.session() as s:
        return accounts.resolve_session(s, token) is not None


class AutoLogin:
    """ASGI middleware: signs in as `email` every browser that is not signed in."""

    def __init__(self, app: ASGIApp, email: str) -> None:
        self.app = app
        self.email = email
        self._token = ""
        self._lock = threading.Lock()

    def demo_token(self, cookie: str) -> Optional[str]:
        """None when the browser's own session is live (the demo's, or another
        account it signed in to). Otherwise the demo's session, opened again
        when the last one was closed by a sign-out or the server restarted on
        a new throwaway database."""
        if cookie and _live(cookie):
            return None
        with self._lock:
            if not (self._token and _live(self._token)):
                with db.session() as s:
                    user = s.scalars(select(User).where(User.email == self.email)).one()
                    self._token = accounts.open_session(s, user, "auto-login (démo)").token
                    s.commit()
            return self._token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cookies = HTTPConnection(scope).cookies
        token = await run_in_threadpool(self.demo_token, cookies.get(auth.COOKIE, ""))
        if token is None:
            await self.app(scope, receive, send)
            return
        cookies[auth.COOKIE] = token
        header = "; ".join(f"{name}={value}" for name, value in cookies.items())
        headers = [(k, v) for k, v in scope["headers"] if k != b"cookie"]
        headers.append((b"cookie", header.encode("latin-1")))
        signed = Response()
        auth.set_session_cookie(signed, token, accounts.SESSION_DAYS * 86400)
        own = f"{auth.COOKIE}=".encode()

        async def send_signed_in(message: Message) -> None:
            if message["type"] == "http.response.start":
                answer = MutableHeaders(scope=message)
                # The answer's own session cookie wins: a sign-in to another account.
                if not any(v.startswith(own) for k, v in answer.raw if k == b"set-cookie"):
                    answer.append("set-cookie", signed.headers["set-cookie"])
            await send(message)

        await self.app({**scope, "headers": headers}, receive, send_signed_in)
