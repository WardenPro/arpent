"""FastAPI application factory for the web site.

FastAPI rather than the bare Starlette of the map (`web/app.py`): the site
needs an OpenAPI schema — it generates the TypeScript client and drives the
contract and fuzz tests. FastAPI *is* Starlette, so the map's routes are
reused as they are, at the absolute paths its JS already fetches.
"""
from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from ..documents import store as documents_store
from ..web import app as legacy
from . import metrics, ratelimit, spa
from .auth import session_middleware
from .routers import (
    admin,
    agents,
    auth,
    brightdata,
    chats,
    documents,
    health,
    img,
    listings,
    map,
    me,
    meta,
    notifications,
    push,
    runs,
    schedules,
)
from .upload_limit import UploadLimit


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    yield
    pool = getattr(application.state, "turns", None)  # none before the first message
    if pool is not None:
        await pool.close()


# How long a refused visitor is told to wait: a Redis that restarts is back within
# seconds (deploy/compose.yml restarts it, and it has nothing to load).
LIMITS_RETRY_S = 5


def limits_unavailable(request: Request, exc: Exception) -> JSONResponse:
    """The shared rate limits cannot be read (`ratelimit.Unavailable`): what they
    guard is refused, with a 503 that says to come back, never served uncounted."""
    return JSONResponse({"detail": "service momentanément indisponible, réessayez dans un instant"},
                        status_code=503,
                        # equivalent mutant: header names are not case-sensitive
                        headers={"Retry-After": str(LIMITS_RETRY_S)})


def create_app(*, require_auth: bool = True) -> FastAPI:
    """`require_auth=False` is for tests of features other than access
    control; every deployed entry point uses the default."""
    application = FastAPI(
        title="Arpent",
        summary="Annonces immobilières, marché DVF, assistant MCP",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )
    application.include_router(health.router)
    application.include_router(meta.router)
    application.include_router(listings.router)
    application.include_router(img.router)
    application.include_router(auth.router)
    application.include_router(me.router)
    application.include_router(push.router)
    application.include_router(admin.router)
    application.include_router(brightdata.router)
    application.include_router(chats.router)
    application.include_router(agents.router)
    application.include_router(runs.router)
    application.include_router(schedules.router)
    application.include_router(map.router)
    application.include_router(documents.router)
    application.include_router(notifications.router)
    application.state.require_auth = require_auth
    application.add_exception_handler(ratelimit.Unavailable, limits_unavailable)

    @application.get("/legacy", include_in_schema=False)
    def legacy_map() -> HTMLResponse:
        return legacy.page()

    # Legacy routes go before the SPA catch-all, which must stay last.
    application.router.routes.extend(legacy.api_routes())
    spa.mount(application)
    # Inside the session check: an anonymous upload is refused before it is read.
    application.add_middleware(UploadLimit, path="/api/v1/documents",
                               max_bytes=documents_store.MAX_BYTES)
    # Added last = outermost: the headers land on the 401s too.
    application.add_middleware(BaseHTTPMiddleware, dispatch=session_middleware)
    application.add_middleware(BaseHTTPMiddleware, dispatch=legacy.security_headers)
    if metrics.enabled():
        # Outermost: it times the refusals of the inner layers too.
        application.add_middleware(metrics.Metrics)
    # Outermost of all: every layer, the login rate limit and the audit log
    # included, must see the visitor's address, not the reverse proxy's.
    application.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted_proxies())
    return application


def trusted_proxies() -> list[str]:
    """Peers whose X-Forwarded-For is believed (ARPENT_TRUSTED_PROXIES, comma
    separated addresses or networks). Behind Caddy every request comes from
    Caddy: without this, one stranger's failed logins lock everyone out."""
    raw = os.getenv("ARPENT_TRUSTED_PROXIES", "127.0.0.1")
    return [h.strip() for h in raw.split(",") if h.strip()]


app = create_app()
