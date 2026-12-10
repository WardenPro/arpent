"""Who is calling: the session middleware and the dependencies built on it.

Fail-closed by design. Every `/api/*` path and the legacy map need a live
session unless they are on the short PUBLIC list below, so a router added
later is private even if its author forgets — the opposite default would
publish it.
"""
from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from ..appdb import accounts, db
from ..appdb.models import User, UserSession

COOKIE = "arpent_session"
CSRF_HEADER = "X-CSRF-Token"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}

# Exact paths and prefixes reachable without a session.
PUBLIC = {"/api/v1/meta", "/api/openapi.json", "/api/docs", "/api/docs/oauth2-redirect",
          "/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/reset"}
PUBLIC_PREFIXES = ("/api/v1/auth/invite/", "/api/v1/auth/reset/")
# Data paths behind the session; anything else (the SPA, its assets, probes)
# is public — the SPA itself shows the login page.
PRIVATE_PREFIXES = ("/api/", "/legacy", "/static/")


def cookie_secure() -> bool:
    """Secure cookies unless explicitly turned off for plain-http development."""
    return os.getenv("ARPENT_COOKIE_SECURE", "1") != "0"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _needs_session(path: str) -> bool:
    if path in PUBLIC or path.startswith(PUBLIC_PREFIXES):
        return False
    return path.startswith(PRIVATE_PREFIXES)


def _resolve(token: str) -> Optional[tuple[UserSession, User]]:
    with db.session() as s:
        return accounts.resolve_session(s, token)


async def session_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    request.state.user = None
    request.state.session = None
    token = request.cookies.get(COOKIE, "")
    found = await run_in_threadpool(_resolve, token) if token else None
    if found:
        request.state.session, request.state.user = found
    if request.app.state.require_auth and _needs_session(request.url.path):
        if found is None:
            return JSONResponse({"detail": "connexion requise"}, status_code=401)
        # SameSite=Lax already stops cross-site form posts; the header is the
        # second lock, and the one that also covers same-site subdomains.
        if request.method in UNSAFE and not accounts.csrf_ok(found[0], request.headers.get(CSRF_HEADER)):
            return JSONResponse({"detail": "jeton anti-CSRF manquant ou invalide"}, status_code=403)
    return await call_next(request)


def current_user(request: Request) -> User:
    user: Optional[User] = request.state.user
    if user is None:
        raise HTTPException(status_code=401, detail="connexion requise")
    return user


def require_admin(request: Request) -> User:
    user = current_user(request)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="réservé à l'administrateur")
    return user


def set_session_cookie(response: Response, token: str, max_age: int) -> None:
    response.set_cookie(COOKIE, token, max_age=max_age, httponly=True, secure=cookie_secure(),
                        samesite="lax", path="/")


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=cookie_secure(), httponly=True, samesite="lax")
