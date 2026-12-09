"""Serving the built React app (frontend/ → `mcp_scraper/api/static/`).

The SPA owns client-side routing, so any unknown GET that is not an API call
answers with `index.html`. API paths keep returning JSON 404s: a typo in a
fetch must fail loudly, not come back as 200 text/html.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.routing import Match
from starlette.staticfiles import StaticFiles

DIST = Path(__file__).parent / "static"

_NOT_BUILT = """<!doctype html><html lang="fr"><meta charset="utf-8">
<title>lbc — front non compilé</title>
<body style="font-family:sans-serif;background:#141414;color:#eee;padding:2rem">
<h1>Front non compilé</h1>
<p>Lancer <code>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</code>.
La carte historique reste disponible sur <a href="/legacy" style="color:#F0612D">/legacy</a>.</p>
</body></html>"""

_RESERVED = ("api/", "static/", "assets/")


def is_built() -> bool:
    return (DIST / "index.html").is_file()


_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


def _other_methods(request: Request) -> set[str]:
    """Methods under which some other route serves this exact path.

    Probed method by method through `matches`, which works the same for a
    plain route and for an included router, whatever FastAPI wraps it in.
    """
    allowed: set[str] = set()
    for method in _METHODS - {request.method}:
        scope = {**request.scope, "method": method}
        for route in request.app.router.routes:
            if getattr(route, "path", None) == "/{path:path}":
                continue
            if route.matches(scope)[0] == Match.FULL:
                allowed.add(method)
                break
    return allowed


def mount(app: FastAPI) -> None:
    if (DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request) -> Response:
        if path.startswith(_RESERVED):
            allowed = _other_methods(request)
            # A GET on a POST-only API path is « wrong method », not « no such
            # path »: without this the catch-all would answer 404 for it.
            if allowed:
                raise HTTPException(status_code=405, headers={"Allow": ", ".join(sorted(allowed))})
            raise HTTPException(status_code=404)
        if not is_built():
            return HTMLResponse(_NOT_BUILT, status_code=503)
        # Top-level files Vite copies from public/ (favicon, robots.txt).
        candidate = (DIST / path).resolve()
        if path and candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(DIST / "index.html")
