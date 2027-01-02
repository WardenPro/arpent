"""Starlette app serving the standalone map and the site's legacy map routes.

Every DuckDB call goes through `asyncio.to_thread` — DuckDB is synchronous, so
calling it inline would stall the event loop and the browser's other requests
with it. In their threads the reads run side by side: each takes its own
cursor (arpent/duck.py), and DuckDB lets go of the GIL while it executes.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
from functools import wraps
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import cars
from . import data

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"

# Risk families shown in the dossier, matching the reference UI's "Risques ·
# Géorisques" block. Kept short on purpose: each one is a live HTTP call.
RISK_KINDS = ("rga", "radon", "sismicite", "gaspar")

# A bbox wider than this is a whole-country view; the client should not ask
# for one, and if it does the cell limit would truncate arbitrarily.
MAX_SPAN_DEG = 12.0


def _bbox(request: Request) -> tuple[float, float, float, float]:
    """`bbox=west,south,east,north` → tuple, validated.

    Raises ValueError, which `_guard` turns into a 400 — the browser is a
    trust boundary like any other.
    """
    raw = request.query_params.get("bbox")
    if not raw:
        raise ValueError("bbox is required: bbox=west,south,east,north")
    if len(raw) > 128:
        raise ValueError("bbox is too long")
    parts = [float(x) for x in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("bbox needs 4 numbers: west,south,east,north")
    w, s, e, n = parts
    if not all(math.isfinite(value) for value in parts) or not (
        -180 <= w < e <= 180 and -90 <= s < n <= 90
    ):
        raise ValueError("bbox is not ordered west,south,east,north")
    if e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
        raise ValueError(f"bbox wider than {MAX_SPAN_DEG}° — zoom in")
    return w, s, e, n


def _checked_res(raw: str | int) -> int:
    res = int(raw)
    if not 0 <= res <= data.MAX_RES:
        raise ValueError(f"res must be 0..{data.MAX_RES}")
    return res


def _res(request: Request) -> int:
    """Explicit `res`, else derived from `zoom`."""
    raw = request.query_params.get("res")
    if raw is not None:
        return _checked_res(raw)
    zoom = float(request.query_params.get("zoom", 8))
    if not math.isfinite(zoom):
        raise ValueError("zoom must be finite")
    return data.res_for_zoom(zoom)


def _guard(handler: RequestResponseEndpoint) -> RequestResponseEndpoint:
    """Turn a bad query string into a 400 instead of a 500 traceback."""
    @wraps(handler)
    async def wrapped(request: Request) -> Response:
        try:
            return await handler(request)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
    return wrapped


def _filters(request: Request) -> dict[str, str]:
    """The listing filters carried by this query string, and only those.

    `data.filter_sql` whitelists the keys again on its side; picking them out
    here keeps `bbox`, `zoom` and friends from ever looking like filters.
    """
    return {k: v for k, v in request.query_params.items() if k in data.FILTER_KEYS and v != ""}


@_guard
async def cells(request: Request) -> JSONResponse:
    """The mesh. `source=dvf` colours notarial sales, `source=listings` colours
    the ads themselves — the only mesh a car map can have."""
    source = request.query_params.get("source", "dvf")
    default = "median_price" if source == "listings" else "median_ppsqm"
    metric = request.query_params.get("metric", default)
    payload = await asyncio.to_thread(
        data.mesh, _bbox(request), _res(request), metric,
        source=source, kind=request.query_params.get("kind") or None,
        filters=_filters(request),
    )
    return JSONResponse(payload)


@_guard
async def listings(request: Request) -> JSONResponse:
    kind = request.query_params.get("kind", "for_sale")
    scored = request.query_params.get("scored", "1") != "0"
    payload = await asyncio.to_thread(
        data.listings, _bbox(request), kind or None, scored=scored,
        filters=_filters(request), sort=request.query_params.get("sort"),
    )
    return JSONResponse(payload)


@_guard
async def listing(request: Request) -> JSONResponse:
    detail = await asyncio.to_thread(data.listing, request.path_params["listing_id"])
    if detail is None:
        return JSONResponse({"error": "unknown listing"}, status_code=404)
    return JSONResponse(detail)


@_guard
async def cell(request: Request) -> JSONResponse:
    res = _checked_res(request.path_params["res"])
    cell_id = request.path_params["cell_id"]
    # Keep H3 ids as strings for JavaScript, but check DuckDB's UBIGINT range.
    if not re.fullmatch(r"[0-9]{1,20}", cell_id) or int(cell_id) >= 2**64:
        raise ValueError("cell_id must be an unsigned 64-bit decimal integer")
    if request.query_params.get("source") == "listings":
        detail = await asyncio.to_thread(
            data.listing_cell, res, cell_id,
            kind=request.query_params.get("kind") or None, filters=_filters(request),
        )
    else:
        detail = await asyncio.to_thread(data.cell, res, cell_id,
            furnished=data.furnished_filter(request.query_params.get("furnished")))
    if detail is None:
        return JSONResponse({"error": "unknown cell"}, status_code=404)
    return JSONResponse(detail)


@_guard
async def communes(request: Request) -> JSONResponse:
    """Name search for the map's go-to box. No bbox: the point is to leave the
    view you are looking at."""
    payload = await asyncio.to_thread(data.communes, request.query_params.get("q", ""))
    return JSONResponse(payload)


@_guard
async def summary(request: Request) -> JSONResponse:
    payload = await asyncio.to_thread(
        data.summary, _bbox(request), _res(request),
        kind=request.query_params.get("kind") or None, filters=_filters(request),
    )
    return JSONResponse(payload)


async def risks(request: Request) -> JSONResponse:
    """Géorisques for one point. Network-bound and best-effort: a dossier that
    renders without the risk block is better than one that fails to render."""
    try:
        lat = float(request.query_params["lat"])
        lng = float(request.query_params["lng"])
    except (KeyError, ValueError):
        return JSONResponse({"error": "lat and lng are required"}, status_code=400)
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90
            and -180 <= lng <= 180):
        return JSONResponse({"error": "invalid coordinates"}, status_code=400)
    insee = request.query_params.get("insee")
    if insee and not re.fullmatch(r"(?:[0-9]{5}|2[AB][0-9]{3})", insee, re.I):
        return JSONResponse({"error": "invalid INSEE code"}, status_code=400)

    from .. import opendata

    async def one(kind: str) -> tuple[str, dict | None]:
        try:
            return kind, await asyncio.wait_for(
                opendata.georisques(kind, code_insee=insee, lat=lat, lng=lng, limit=10),
                timeout=8.0,
            )
        except Exception as e:
            log.info("georisques %s unavailable (%s)", kind, type(e).__name__)
            return kind, None

    results = await asyncio.gather(*(one(k) for k in RISK_KINDS))
    return JSONResponse({k: v for k, v in results if v is not None})


def page() -> HTMLResponse:
    """The map's page, told whether to offer cars (`arpent.cars`): map.js drops their
    button without this attribute."""
    # equivalent mutant: "UTF-8" names the same codec, and None reads the locale's, UTF-8 here
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("<body>", "<body data-cars>") if cars.enabled() else html)


async def index(request: Request) -> HTMLResponse:
    return page()


# Shared with the FastAPI site (`arpent.api`), which serves these same
# endpoints at the same absolute paths: the map's JS fetches `/api/...` and
# `/static/...`, so mounting it under a prefix would break every request.
CSP = (
    "default-src 'self'; script-src 'self' https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com; "
    "connect-src 'self' https:; img-src 'self' https: data: blob:; "
    "font-src 'self' https: data:; worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


async def security_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response = await call_next(request)
    # MapLibre's tiles/styles come from several HTTPS hosts. Executable
    # scripts are limited to this app and the pinned MapLibre CDN origin.
    # A route may set a stricter policy of its own (a downloaded document is
    # sandboxed); every other response gets the site's.
    if "content-security-policy" not in response.headers:
        response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    # API responses can carry account data, including on public auth routes.
    # Keep explicit policies such as the private browser cache for photos.
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "private, no-store")
    return response


def api_routes() -> list:
    """The map's JSON and asset routes, without its `/` page."""
    return [
        Route("/api/cells", cells),
        Route("/api/listings", listings),
        Route("/api/listing/{listing_id}", listing),
        Route("/api/cell/{res:int}/{cell_id}", cell),
        Route("/api/communes", communes),
        Route("/api/summary", summary),
        Route("/api/risks", risks),
        Mount("/static", app=StaticFiles(directory=STATIC), name="static"),
    ]


def create_app() -> Starlette:
    application = Starlette(routes=[Route("/", index), *api_routes()])
    application.add_middleware(BaseHTTPMiddleware, dispatch=security_headers)
    return application


app = create_app()
