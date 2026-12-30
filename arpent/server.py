"""MCP server exposing agnostic scraping + geo + stats tools.

Tools are intentionally site-agnostic and composable: the LLM picks
intent ("find a flat near a primary school in Metz"), chains
`geocode → pois → search → stats`, and assembles a final answer.
"""
from __future__ import annotations

import asyncio
import math
import os
import sys
import time
from typing import Any, Optional

from . import dotenv

# FastMCP and the cache read their settings at import time.
dotenv.load()

from mcp.server.fastmcp import FastMCP
from mcp.types import Tool

from . import budget, cars, detect, freshness, playbook, search_index, settings, store
from .adapters import registry
from .aggregate import as_listing, price_warning, stats, with_gap_from_median
from .browser import get_pool
from .cache import TTLCache
from .filters import SearchFilters
from .geo import POI_PRESETS, geocode as geo_geocode, pois as geo_pois
from .opendata import (
    dpe_aggregate as od_dpe_aggregate,
    dpe_search as od_dpe_search,
    dvf_aggregate,
    dvf_db_info as od_dvf_db_info,
    dvf_search,
    electricity_tariff as od_electricity_tariff,
    georisques as od_georisques,
    georisques_kinds,
    insee_from_postal,
    ods_market_stats,
)
from .schemas import Listing, SearchResult
from .url_safety import marketplace_url, public_http_url


# `instructions` is the one piece of text a client puts in front of the model
# *before* it picks a tool, so it is where the routing has to live — see
# `playbook.py`. Without it the choice is made from tool names alone, and a
# question about a plot gets answered from two tools out of twenty.
class ArpentMCP(FastMCP):
    """FastMCP, minus what is switched off (`cars.py`). Filtered when a client asks
    rather than at registration: the functions keep their one definition, and the
    descriptions their one text."""

    async def list_tools(self) -> list[Tool]:
        tools = [t for t in await super().list_tools() if cars.offers(t.name)]
        for tool in tools:
            # equivalent mutant: every tool of this server has a description
            tool.description = cars.text(tool.description or "")
            if tool.name == "search_cache" and not cars.enabled():
                # A copy: this schema is the one the server validates calls with.
                kept = {k: v for k, v in tool.inputSchema["properties"].items()
                        if k not in cars.FILTERS}
                tool.inputSchema = {**tool.inputSchema, "properties": kept}
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if not cars.offers(name):
            raise cars.CarsOff
        return await super().call_tool(name, arguments)


mcp = ArpentMCP("arpent", instructions=playbook.instructions())
_cache = TTLCache(ttl_seconds=int(os.getenv("CACHE_TTL_SECONDS", "600")))


# ---------- discovery ----------

# Three of these are pure constants. Exposed as resources as well as tools:
# a resource costs no tool-description context on every LLM call, while the
# tool form stays for clients that only speak tools.
@mcp.resource("arpent://sites")
async def sites_resource() -> list[dict[str, str]]:
    """Adapters available on this server."""
    return await list_sites()


@mcp.resource("arpent://poi-categories")
async def poi_categories_resource() -> list[str]:
    """POI category keys accepted by the `pois` tool."""
    return sorted(POI_PRESETS.keys())


@mcp.resource("arpent://georisques-kinds")
async def georisques_kinds_resource() -> list[str]:
    """Géorisques endpoints accepted by the `georisques` tool."""
    return georisques_kinds()


@mcp.resource("arpent://guide")
async def guide_resource() -> dict:
    """How to use this server: the index of playbooks and the routing rules."""
    return playbook.guide()


@mcp.resource("arpent://guide/{intent}")
async def guide_intent_resource(intent: str) -> dict:
    """Playbook for one intent, as listed by `arpent://guide`."""
    return playbook.guide(intent)


@mcp.tool()
async def guide(intent: Optional[str] = None) -> dict:
    """Which tools to call for a given kind of question, in what order, and
    what the answer cannot mean. Read this before a first analysis.

    Each playbook is a short procedure — the tools to chain, the argument that
    is easy to get wrong, and the conclusions the data does not support (a
    terrain's constructibility, <cars>a car's trim level, </cars>a net yield). Cheap: no
    network, no scrape, pure text.

    Args:
        intent: free text, accents and plurals optional — "terrain",
                "des terrains constructibles", "land", "logement", "maison",
                "location", "rendement", <cars>"voiture", "auto", </cars>"zone",
                "quartier". Omit it to list the intents available.

    Returns:
        {intent, playbook, other_intents} — or the index plus `how_to_use`
        when `intent` matches nothing.
    """
    return playbook.guide(intent)


@mcp.tool()
async def dossier(
    place: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    insee: Optional[str] = None,
    property_type: str = "house",
    surface: Optional[float] = None,
    radius_m: int = 1_500,
    kind: Optional[str] = "for_sale",
    scrape: bool = False,
    limit: int = 20,
    furnished: Optional[bool] = None,
) -> dict:
    """Everything this server knows about one place, in a single call.

    **Start here** for any "what is this worth / is this a good deal / what is
    this area like" question, then drill down with the targeted tools.

    Fans out in parallel, each source isolated — one failure degrades its own
    block and nothing else:

    - `prices`         DVF sales around the point, on the basis
                       `property_type` implies: €/m² habitable for a home,
                       €/m² **de terrain** for `land` (and it separates
                       "terrain à bâtir" from bare field — a 40x gap), whole
                       price for a `parking`. With a `surface`, only sales
                       within ±40 % of it are priced (`prices_bounded_on_m2`).
    - `risks`          Géorisques: `rga` (clay shrink-swell → foundation
                       costs), `azi` (flood), `catnat`, `sismicite`, `radon`,
                       `icpe`. On land these *are* the price.
    - `pois`           school / supermarket / station / doctor: count and
                       distance to the nearest.
    - `dpe`            the commune's ADEME energy-label stock.
    - `market_stats`   the open-data price index for the commune.
    - `yield`          gross rental yield, when an INSEE code is known, with the
                       furnished and unfurnished sides (`by_furnishing`).
    - `living`         when an INSEE code is known: the commune's rank among
                       those of its size, recorded crime (burglaries,
                       violence, thefts, damage), nearest emergency and
                       maternity units, doctors per inhabitant. The rank is
                       Arpent's, not an official one: quote `caveats`.
                       `mafrance`: the safety and environment rankings of
                       mafrance.app, to cite under that name.
    - `cached_listings` what the local cache already holds nearby, and
                       `asking_12m`: the asking prices of the last twelve
                       months, ads removed since included (like a year of DVF,
                       but what sellers asked), with how long the removed ones
                       stayed online.
    - `parcel`         land only, and only with an exact lat/lng: the cadastral
                       parcel, its planning zone (PLU, carte communale, RNU) and
                       a check of `surface`. Otherwise `parcel.skipped` says why.

    **Cost: zero unless `scrape=True`.** Everything above is a local read or
    an open-data endpoint. `scrape=True` adds one metered leboncoin page
    (~0.0015 $) of live ads — ask for it only when the cache is empty and the
    user wants what is on the market *right now*.

    Read `read_this_first` before the numbers: it names what this data cannot
    settle (a terrain's constructibility above all: the PLU is only read at an
    exact point, see `parcel`) and `sources` says which blocks answered and
    which failed, and why.

    Args:
        place:         commune name or 5-digit postal code ("Thonon",
                       "74890"). A postal code goes through INSEE, and
                       `location.also_matching` lists the other communes it
                       covers.
        lat, lng:      exact point, wins over `place`; on a land it also unlocks
                       the `parcel` block
        insee:         INSEE code, unlocks the `yield` and `living` blocks
        property_type: "house" | "apartment" | "land" | "parking" — decides
                       the price basis, so passing a plot as "house" compares
                       it to houses and returns nothing usable
        surface:       m² aimed for. Without it the prices cover every sale in
                       the radius and the size is only assumed (90 built / 700
                       land). With it, sales are bounded to ±40 % of it, and
                       when too few fall in that band, all sizes are used and
                       `read_this_first` says so.
        radius_m:      search radius for sales and POIs (default 1500)
        kind:          "for_sale" | "for_rent", for the cached listings
        scrape:        True to also fetch one live page (metered)
        limit:         max cached/live ads returned
        furnished:     true | false, to keep the furnished or the unfurnished
                       rentals in `yield` (and in the ads with `for_rent`);
                       omitted = all, with `by_furnishing`

    Returns:
        {location, basis, unit, read_this_first[], prices, prices_bounded_on_m2,
         risks, pois, dpe, market_stats, yield, living, cached_listings, parcel?,
         sources{}, cost}
    """
    from . import dossier as dossier_mod

    cars.check({"kind": kind})
    return await dossier_mod.build(
        place=place, lat=lat, lng=lng, insee=insee,
        property_type=property_type, surface=surface, radius_m=radius_m,
        kind=kind, scrape=scrape, limit=limit, furnished=furnished,
    )


@mcp.tool()
async def parcel(
    lat: float,
    lng: float,
    surface: Optional[float] = None,
) -> dict:
    """Cadastral parcel, planning zone and surface check at one exact point. Free.

    Use it on a land once you know where the plot is: a point inside the
    parcel, or a reference you already trust. **Never pass the point of a
    listing.** leboncoin blurs it (commune centre, or a shift of several hundred
    metres), and the cadastre would answer for a neighbour's plot.

    The zoning says what the planning document says at this point. Only the
    certificat d'urbanisme of the mairie binds the commune. The surface check is
    a signal to verify, not proof that the ad is wrong.

    Args:
        lat: latitude of the exact point (WGS84), e.g. 46.31
        lng: longitude of the exact point (WGS84), e.g. 6.44
        surface: area announced, in m², to compare with the cadastral area

    Returns:
        {parcel: {idu, code_insee, commune, section, numero, contenance_m2} | None,
         zoning: {document, zone, zone_type, label_long, approved, constructibility,
                  explanation},
         surface_check: {verdict, ratio, explanation} (only when `surface` is given)}
    """
    from . import parcel as parcel_mod

    return await parcel_mod.land_report(lat, lng, surface=surface)


@mcp.tool()
async def list_sites() -> list[dict[str, str]]:
    """List adapters available on this server.

    Returns {id, description, domains}. Use the `id` as `site` for `search`.
    """
    return [
        {"id": a.id, "description": a.description, "domains": ", ".join(a.domains)}
        for a in registry.all()
    ]


@mcp.tool()
async def scrape_backends() -> dict:
    """Report which scrape transports are currently usable, and what this
    server process has spent so far.

    Returns {default, available, ordering, *_enabled, spend}. The LLM should
    consult this before forcing a backend so it can degrade gracefully, and
    can quote `spend` to the user before launching a bulk run.

    `spend` counts only this process (it resets when the server restarts)
    and is an estimate — BrightData's dashboard remains authoritative.
    """
    from . import brd
    from .adapters.leboncoin import LeboncoinAdapter
    brd_ready = brd.is_enabled()
    proxy_ready = LeboncoinAdapter._proxy_ready()
    available: list[str] = []
    if brd_ready:   available.append("unlocker")
    if proxy_ready: available.append("proxy")
    available.append("browser")

    return {
        "default": "auto",
        "available": available,
        "ordering_in_auto": available,  # tried in this order on hard failure
        "proxy_enabled": proxy_ready,
        "unlocker_enabled": brd_ready,
        "brd_enabled": brd_ready,  # legacy alias for unlocker_enabled
        "notes": {
            "proxy":    "Residential rotating IP + Chrome headers. ~1.5s/page when it lands, ~$0.0033/page (410 KB at $8.40/GB); DataDome refuses most exits. Second tier of auto. Aliases: residential, resi.",
            "unlocker": "Web Unlocker API. ~5-30s/page, $0.0015/req, flat. Cheapest page that lands. First tier of auto. Aliases: web, brd (legacy).",
            "browser":  "Local patchright. Free, but needs DISPLAY + cold-start.",
        },
        "aliases": {"brd": "unlocker", "residential": "proxy", "resi": "proxy", "web": "unlocker"},
        "spend": budget.snapshot(),
    }


@mcp.tool()
async def proxy_probe(zone_kind: str = "datacenter", session: Optional[str] = None) -> dict:
    """Probe a BrightData proxy zone and return the exit IP details.

    Use this as the first step when validating a new proxy zone:
    - Confirms BRD_CUSTOMER / BRD_<KIND>_ZONE / BRD_<KIND>_PASSWORD env vars
    - Reports the country / ASN of the egress IP (residential vs DC vs mobile)
    - Times the round-trip so you can spot a slow region routing

    Args:
        zone_kind: env-var stem to load — "datacenter", "residential", "mobile"
        session:   stickiness token; pass the same value across calls to keep
                   the same exit IP (DataDome cookie reuse). None = random.

    Returns: {ok, exit_ip, country, asn, asn_org, latency_ms, session_id, zone}
    """
    from .proxy_client import ProxyConfig, probe
    try:
        cfg = ProxyConfig.from_env(zone_kind)
    except RuntimeError as e:
        return {"ok": False, "config_error": str(e)}
    return await probe(cfg, session=session)


@mcp.tool()
async def proxy_fetch(
    url: str,
    zone_kind: str = "datacenter",
    method: str = "GET",
    json_body: Optional[dict] = None,
    headers: Optional[dict] = None,
    session: Optional[str] = None,
    timeout: float = 30.0,
    max_body_chars: int = 4000,
) -> dict:
    """Fetch an approved public URL via a BrightData rotating-proxy zone.

    Designed as the cheap path for high-volume JSON-API work (mobile app
    endpoints, GeoJSON, etc). Returns metadata + a body sample so the LLM
    can verify the response and detect blocks without us pushing megabytes
    of content back into the conversation.

    Block detection is best-effort:
      - HTTP 403/429
      - body contains 'datadome' / 'captcha-delivery' / 'Pardon Our'
      - body < 5 KB AND non-JSON

    Args:
        url:        full URL on a registered marketplace or a host named in
                    ARPENT_PROXY_FETCH_ALLOWED_HOSTS (comma-separated)
        zone_kind:  "datacenter" (cheapest), "residential", "mobile"
        method:     GET | POST
        json_body:  optional JSON body for POST
        headers:    optional extra request headers (e.g. {"User-Agent": "LBC/9..."})
        session:    sticky session id; reuse to keep same exit IP across calls
        timeout:    seconds
        max_body_chars: trim response body sample to this many chars

    Returns:
        {ok, http_status, elapsed_ms, content_type, body_bytes,
         blocked, block_reason, body_sample, exit_session_id, zone}
    """
    from .proxy_client import ProxyClient, ProxyConfig

    public_http_url(url)
    allowed_hosts = tuple(
        domain for adapter in registry.all() for domain in adapter.domains
    ) + tuple(
        host.strip().lower() for host in
        os.getenv("ARPENT_PROXY_FETCH_ALLOWED_HOSTS", "").split(",") if host.strip()
    )
    if not marketplace_url(url, allowed_hosts):
        raise ValueError("URL host is not approved for proxy_fetch")
    method = method.upper()
    if method not in {"GET", "POST"}:
        raise ValueError("method must be GET or POST")
    if not math.isfinite(timeout) or not 1 <= timeout <= 60:
        raise ValueError("timeout must be between 1 and 60 seconds")
    if not 0 <= max_body_chars <= 10_000:
        raise ValueError("max_body_chars must be between 0 and 10000")
    try:
        cfg = ProxyConfig.from_env(zone_kind)
    except RuntimeError as e:
        return {"ok": False, "config_error": str(e)}

    t0 = time.monotonic()
    block_markers = ("captcha-delivery", "datadome", "pardon our interruption",
                     '"captcha"', "geetest")
    async with ProxyClient(cfg, session=session, timeout=timeout) as cli:
        try:
            # A redirect can leave the validated host; return it to the caller
            # instead of silently following it with proxy credentials.
            if method == "POST":
                r = await cli.post(url, json=json_body, headers=headers or {},
                                   allow_redirects=False)
            else:
                r = await cli.get(url, headers=headers or {}, allow_redirects=False)
        except Exception as e:
            return {
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "elapsed_ms": round((time.monotonic() - t0) * 1000),
                "exit_session_id": cli.session,
                "zone": cfg.zone,
            }
        elapsed = round((time.monotonic() - t0) * 1000)
        body = r.text
        body_lower = body.lower()
        blocked = False
        block_reason: Optional[str] = None
        if r.status_code in (403, 429):
            blocked = True
            block_reason = f"http_{r.status_code}"
        else:
            for m in block_markers:
                if m in body_lower:
                    blocked = True
                    block_reason = f"marker:{m}"
                    break
        return {
            "ok": not blocked and r.status_code < 400,
            "http_status": r.status_code,
            "elapsed_ms": elapsed,
            "content_type": r.headers.get("content-type"),
            "body_bytes": len(body),
            "blocked": blocked,
            "block_reason": block_reason,
            "body_sample": body[:max_body_chars],
            "exit_session_id": cli.session,
            "zone": cfg.zone,
        }


@mcp.tool()
async def list_poi_categories() -> list[str]:
    """List POI category keys accepted by the `pois` tool.

    Examples: primary_school, supermarket, train_station, park, hospital.
    For anything not listed, pass a raw OSM tag like 'amenity=cinema'.
    """
    return sorted(POI_PRESETS.keys())


# ---------- search & detail ----------

@mcp.tool()
async def search(
    site: str,
    query: Optional[str] = None,
    filters: Optional[dict[str, Any]] = None,
    page: int = 1,
    limit: int = 20,
    backend: str = "auto",
    refresh: bool = False,
    max_age_days: Optional[float] = None,
) -> dict:
    """Search a marketplace for listings.

    Paid, except when the area was read recently: a search whose area (city,
    postcode, department or circle) was already searched with filters at
    least as wide less than `max_age_days` ago is answered from the stored
    listings, free — `source: "cache"` and a `freshness` block saying how old
    that sweep is. Quote that age. Concurrent searches of one area are run
    once: the second waits for the first and reuses its results.

    Args:
        site: adapter id from `list_sites`.
        query: free-text search (e.g. "appartement avec balcon").
        filters: structured filters (see schema below). Adapters map
            them to the site's URL params and apply client-side
            filtering for the rest.
        page: 1-indexed starting page.
        limit: max listings to return after filtering.
        backend: scrape transport — one of:
            "auto"     (default) — Web Unlocker first, then the
                       residential proxy (often DataDome-blocked), then the
                       local browser. The next tier is tried only on a miss
                       of the one before: an error, a timeout, a block page,
                       or an empty page inside the count leboncoin announced.
                       A page leboncoin reports as zero results is an answer,
                       not a miss.
                       Recommended for resilience.
            "proxy"    force the BrightData residential rotating proxy
                       ($/GB, ~1.5s/page, no server-side captcha solve).
                       Pick this when you explicitly want residential IPs.
                       Aliases: "residential", "resi".
            "unlocker" force BrightData Web Unlocker (billed per
                       successful request, server-side DataDome captcha
                       solve, ~5-30s/page). Pick this for the managed
                       anti-bot API rather than raw proxy IPs.
                       Aliases: "web", "brd" (legacy).
            "browser"  force the local patchright browser. No external
                       cost but at risk of DataDome challenges from a
                       single IP.
        refresh: true ONLY when the user explicitly asks for live / today's
            listings. Skips the freshness rule and scrapes (still once per
            area when several such requests arrive together).
        max_age_days: freshness window for this call (default
            ARPENT_SEARCH_MAX_AGE_DAYS, 5). 0 behaves like refresh.

    Filter schema (all optional):
        kind: "for_sale" | "for_rent"<cars> | "car"</cars>

        # --- Real estate (kind="for_sale" / "for_rent") ---
        property_type: "house" | "apartment" | "land" | "parking" | "other"
            NOTE: pass `query="immeuble de rapport"` for income-property
            buildings — no site has a dedicated category for them; they
            appear under "other" or surface via free-text search.
        surface_min / surface_max: float (m²)
        rooms_min / rooms_max:     int
        bedrooms_min / bedrooms_max: int
        dpe:  ["A", "B", ...]
        ges:  ["A", "B", ...]
        furnished: true | false (ads that do not say are dropped)
        features: ["garden", "balcony", "terrace", "elevator",
                   "parking", "pool", "cellar"]

        <cars># --- Vehicles (kind="car" — maps to leboncoin's Voitures category) ---
        # Set kind="car" for any car search; without it the search runs
        # against the real-estate category and returns nothing useful.
        # Example: {"kind": "car", "brand": "Toyota", "model": "Auris",
        #           "price_max": 11000}
        brand:  str   e.g. "Toyota", "Citroen" (accents optional)
        model:  str   e.g. "Auris", "Clio"
        mileage_min / mileage_max: int (km)
        year_min / year_max:       int (registration year)
        fuel:    "essence" | "diesel" | "electrique" | "hybride" | "hybride rechargeable" | "gpl"
        gearbox: "manuelle" | "automatique"
        vehicle_type: "berline" | "suv" | "citadine" | "break" |
                      "monospace" | "coupe" | "cabriolet" | "4x4" | "utilitaire"
        # To rank cars by how far under the market they sit, use
        # `detect_underpriced_cars` instead of raw `search`.

        </cars># --- Common ---
        price_min / price_max:    float (€)
        # Location — provide ONE of (most→least precise). Mixing city+zipcode
        # is the most reliable; passing only `near` without city/zipcode
        # auto-reverse-geocodes the point to a city.
        city:       str   e.g. "Metz"
        zipcode:    str   e.g. "57000" (works alone — resolves to commune)
        department: str   e.g. "74" for Haute-Savoie, "2A" Corsica
        near: {lat: float, lng: float, radius_m: int}
        seller_kind: "private" | "pro"
    """
    # Before the cache and before any page is paid for.
    cars.check(filters or {})
    adapter = registry.get(site)
    started = time.time()
    sf = SearchFilters(**(filters or {}))

    async def _search() -> SearchResult:
        return await adapter.search(
            query=query, filters=filters or {}, page=page, limit=limit, backend=backend,
        )

    async def _fetch_and_index(*, reuse_response: bool) -> SearchResult:
        if reuse_response:
            # A retry via a different transport must not reuse the previous response.
            fk = sf.model_dump(exclude_none=True)
            key = f"search:{site}:{query}:{sorted(fk.items())}:{page}:{limit}:{backend}"
            result = await _cache.get_or_set(key, _search)
        else:
            result = await _search()
        await search_index.index(result, filters or {})
        return result

    age = freshness.max_age_days() if max_age_days is None else max(0.0, max_age_days)
    refresh = refresh or age == 0
    req = freshness.request_of(site, query, sf, page, limit)
    if req is None:
        result = await _fetch_and_index(reuse_response=not refresh)
        return {**result.model_dump(), "source": "live"}

    since = started if refresh else started - age * freshness.DAY
    if not refresh:
        hit = await asyncio.to_thread(freshness.lookup, req, since)
        if hit is not None:
            return hit
    async with freshness.area_lease(req):
        # Another request may have searched this area while we waited for it.
        hit = await asyncio.to_thread(freshness.lookup, req, since, refresh=refresh)
        if hit is not None:
            return hit
        # The response cache may hold this exact request for up to an hour:
        # fine inside a 5-day window, not inside a window shorter than that.
        reuse = not refresh and age * freshness.DAY >= max(_cache.ttl, _cache.disk_ttl)
        result = await _fetch_and_index(reuse_response=reuse)
        await asyncio.to_thread(freshness.record, req, result)
    return {**result.model_dump(), "source": "live"}


@mcp.tool()
async def get_listing(url: str, backend: str = "auto") -> dict:
    """Fetch full details for a single listing URL.

    The adapter is resolved automatically from the URL's domain.

    Args:
        url: listing URL.
        backend: "auto" | "proxy" | "unlocker" | "browser" — see `search`
            for semantics. "brd" is accepted as a legacy alias of "unlocker".
    """
    if cars.hidden_url(url):
        raise cars.CarsOff
    adapter = registry.resolve(url)
    key = f"detail:{adapter.id}:{url}:{backend}"

    async def _do() -> Listing:
        # Paid like a search page: stored on the way in, whoever asked.
        listing = await adapter.get_detail(url, backend=backend)
        return await search_index.index_detail(listing, url)

    result = await _cache.get_or_set(key, _do)
    from .listing_facts import extract
    # The rental facts read in the ad, each with its passage (`listing_facts`).
    return {**result.model_dump(),
            "facts": extract(result.title, result.description, result.attributes)}


# ---------- geo ----------

@mcp.tool()
async def geocode(place: str, country: str = "fr") -> Optional[dict]:
    """Resolve a place name to coordinates (Nominatim / OpenStreetMap).

    Returns {lat, lng, display_name, bbox, type} or None when not found.
    """
    key = f"geocode:{country}:{place.strip().lower()}"

    async def _do():
        gp = await geo_geocode(place, country=country)
        return gp.model_dump() if gp else None

    return await _cache.get_or_set(key, _do)


@mcp.tool()
async def pois(
    category: str,
    lat: float,
    lng: float,
    radius_m: int,
    limit: int = 100,
) -> list[dict]:
    """Find OSM points-of-interest of `category` near (lat, lng) within radius.

    `category` can be a preset key (use `list_poi_categories` to see
    them) or a raw OSM filter like 'amenity=cinema' / '[shop=bakery]'.
    Returns POIs sorted by distance.
    """
    key = f"pois:{category}:{lat:.5f}:{lng:.5f}:{radius_m}:{limit}"

    async def _do():
        items = await geo_pois(category, lat, lng, radius_m, limit=limit)
        return [p.model_dump() for p in items]

    return await _cache.get_or_set(key, _do)


# ---------- analytics ----------

@mcp.tool()
async def listings_stats(listings: list[dict], metric: str = "price") -> dict:
    """Compute count/mean/median/p25/p75 over a previously-fetched
    listing collection.

    `metric` ∈ {"price", "price_per_sqm", "surface"}.
    Pass the listings returned by `search` or `search_cache` (with no
    transformation). `search_cache` already answers `median_price` and
    `median_ppsqm` over all its matches: quote those rather than a page's.

    The price medians leave out the sales whose price does not compare (viager,
    nue-propriété, 1 €…); `caveats` then says how many and why.
    """
    parsed = [as_listing(l) for l in listings]
    warnings = [price_warning(p, l) for p, l in zip(parsed, listings, strict=True)]
    return stats(parsed, metric=metric, warnings=warnings)


@mcp.tool()
async def listings_gap(
    listings: list[dict],
    metric: str = "price_per_sqm",
    max_gap_pct: Optional[float] = None,
) -> list[dict]:
    """Annotate each listing with its gap (%) vs. the median of `metric`.

    Useful for "show me listings ≥20% under the median €/m²" — pass
    `max_gap_pct=-20.0` to keep only listings ≤ median × 0.8.

    Takes the listings of `search` or `search_cache`. A `search_cache` ad with a
    `market.decote_pct` is already measured against its market, a better
    reference than the median of the ads passed here: quote that one.

    A sale whose price does not compare (viager, nue-propriété, 1 €…) is not in
    the median of prices: it is listed with `price_warning` and no gap, so
    `max_gap_pct` never returns it on a price metric.
    """
    parsed = [as_listing(l) for l in listings]
    warnings = [price_warning(p, l) for p, l in zip(parsed, listings, strict=True)]
    out = with_gap_from_median(parsed, metric=metric, warnings=warnings)
    if max_gap_pct is not None:
        out = [d for d in out if d.get("_gap_pct") is not None and d["_gap_pct"] <= max_gap_pct]
    return out


# ---------- open data ----------

async def _cached_dvf(
    code_postal: Optional[str], code_commune: Optional[str], nom_commune: Optional[str],
    type_local: Optional[str], year_min: Optional[int], year_max: Optional[int], limit: int,
    *, aggregate: bool,
) -> Any:
    # Keep the disk keys distinct: one stores transactions, the other only statistics.
    prefix = "dvf_stats" if aggregate else "dvf"
    key = f"{prefix}:{code_postal}:{code_commune}:{nom_commune}:{type_local}:{year_min}:{year_max}:{limit}"

    async def read() -> dict | list[dict]:
        sales = await dvf_search(
            code_postal=code_postal, code_commune=code_commune, nom_commune=nom_commune,
            type_local=type_local, year_min=year_min, year_max=year_max, limit=limit,
        )
        return dvf_aggregate(sales) if aggregate else [sale.model_dump() for sale in sales]

    return await _cache.get_or_set(key, read)


@mcp.tool()
async def dvf(
    code_postal: Optional[str] = None,
    code_commune: Optional[str] = None,
    nom_commune: Optional[str] = None,
    type_local: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    limit: int = 200,
) -> list[dict]:
    """Real notarial sale transactions (DVF — Demandes Valeurs Foncières).

    Every property sold in France since 2014. Use to benchmark a
    listing's asking price against actual sold prices in the same area.

    Args:
        code_postal: e.g. "57000"
        code_commune: INSEE code (e.g. "57463" for Metz)
        nom_commune: free-text (e.g. "Metz")
        type_local: "Maison" | "Appartement" | "Local" | "Dépendance"
        year_min / year_max: filter sale year
        limit: max rows
    """
    return await _cached_dvf(code_postal, code_commune, nom_commune, type_local,
                             year_min, year_max, limit, aggregate=False)


@mcp.tool()
async def dvf_stats(
    code_postal: Optional[str] = None,
    code_commune: Optional[str] = None,
    nom_commune: Optional[str] = None,
    type_local: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    limit: int = 500,
) -> dict:
    """Aggregate DVF: count/mean/median/p25/p75 for price, surface
    and €/m² over the matched transactions. Same args as `dvf`."""
    return await _cached_dvf(code_postal, code_commune, nom_commune, type_local,
                             year_min, year_max, limit, aggregate=True)


@mcp.tool()
async def dvf_db_info() -> dict:
    """Inspect the local DVF DuckDB: rows per year + last mutation
    date. Use to check freshness before benchmarking. `datasets` dates each
    reference the file holds (sales, map grid, cadastral sections, stations
    and schools, rents): `data_until` is the date of the data itself (last
    sale, rents' edition year), `built_at` when it was loaded; quote them
    when a figure's age matters."""
    return await od_dvf_db_info()


@mcp.tool()
async def opendata_market(
    commune: Optional[str] = None,
    code_postal: Optional[str] = None,
    property_type: Optional[str] = None,
) -> dict:
    """Real-estate market price statistics per commune, from OpenDataSoft DVF.

    Queries the free OpenDataSoft mirror of Etalab's DVF dataset — no API
    key, no browser. Returns median / mean / P25 / P75 €/m² for the
    requested commune and property type. Use alongside `dvf` and
    `detect_underpriced` as an independent price reference.

    Paris, Lyon and Marseille aggregate all their arrondissements.
    DVF does not cover Alsace-Moselle (departments 57, 67, 68), which
    use the livre foncier — those communes return an error, not zero.

    Args:
        commune:       city name (e.g. "Lyon", "Aix-en-Provence")
        code_postal:   postal code — echoed back, commune drives the query
        property_type: "apartment" | "house" | "land" | "other"

    Returns:
        {
          source, commune, type_bien,
          nb_transactions, prix_median_m2, prix_moyen_m2,
          prix_p25_m2, prix_p75_m2, surface_mediane, annee_min, annee_max
        }
    """
    stats = await ods_market_stats(
        commune=commune,
        code_postal=code_postal,
        property_type=property_type,
    )

    if stats is None:
        return {
            "source": "opendata_dvf",
            "error": (
                f"No DVF data for '{commune}'. Either the commune name is wrong, "
                f"or it sits in Alsace-Moselle (dept 57/67/68), which DVF does "
                f"not cover — use `dpe` / `pois` for those areas instead."
            ),
        }

    return {
        "source": "opendata_dvf",
        **stats.model_dump(exclude_none=True),
    }


@mcp.tool()
async def rental_yield(
    city: Optional[str] = None,
    insee: Optional[str] = None,
    property_type: Optional[str] = None,
    furnished: Optional[bool] = None,
) -> dict:
    """Gross rental yield of a commune: asked rents against signed sale prices.

    Joins two datasets this project already holds — the `for_rent` ads in the
    local cache (numerator) and DVF notarial sales (denominator) — with no
    network call and no scrape:

        rendement brut = loyer médian €/m² × 12 / prix de vente médian €/m²

    Both sides ship with their sample size, and `caveats` spells out what the
    number cannot mean. Read them before acting on it: advertised rents sit
    above agreed ones (so the yield is a ceiling), leboncoin does not say
    whether a rent includes charges, and gross is not net — taxe foncière,
    charges, vacancy and management are not in this data at all.

    `cells` breaks the commune down by H3 cell (~500 m), best yield first:
    a commune-wide figure hides the 2x spread between neighbourhoods that
    makes or breaks a purchase.

    Rentals are only cached for the departments actually swept (see
    `scripts/refresh_pool.py`). Where fewer than 3 are cached, the rent comes
    from the « Carte des loyers » (`reference`, charges included, unfurnished
    let) and `rent_source` says which of the two the yield was computed on.

    A furnished home rents for more. Without `furnished` the figure is that of
    all rentals, and `by_furnishing` gives each side: {furnished, unfurnished},
    each {n, rent_ppsqm, rent_median, yield_pct, sale_basis}, null under 3 ads.
    An ad that does not say is in neither. Say which one you quote.

    Args:
        city:          commune name, accents optional ("Aix-en-Provence")
        insee:         INSEE code — more precise, wins over `city`
        property_type: "apartment" | "house" — restricts BOTH sides, so a
                       flat's yield is measured against flat sale prices
        furnished:     true | false, to rest the yield on that side alone; too
                       few ads: the reference rent, raised by the furnished
                       premium when true

    Returns:
        {commune, insee, gross_yield_pct, rent_source, rents{...}, sales{...},
         furnished, by_furnishing{...}|null, reference{...}, cells[...], caveats[...]}
    """
    if not city and not insee:
        return {"error": "city or insee is required"}
    from . import yields

    try:
        return await asyncio.to_thread(
            yields.commune_yield,
            insee=insee, city=city, property_type=property_type, furnished=furnished,
        )
    except Exception as e:
        # No DVF file, no listings cache, h3 extension missing: a missing
        # dataset is a normal state here, not a crash.
        return {
            "error": f"{type(e).__name__}: {e}",
            "hint": "needs the local DVF DuckDB (docker/dvf) and cached "
                    "`for_rent` listings — see the map's Location layer",
        }


@mcp.tool()
async def rent_estimate(
    city: Optional[str] = None,
    insee: Optional[str] = None,
    department: Optional[str] = None,
    property_type: Optional[str] = None,
    surface: Optional[float] = None,
    rooms: Optional[int] = None,
    items: Optional[list[dict]] = None,
    furnished: Optional[bool] = None,
) -> dict:
    """Rent of a dwelling in any commune of France, when the ad gives none.

    Reads the « Carte des loyers » (ANIL and the housing ministry, from the
    leboncoin and SeLoger ads), built into the local DVF file: a predicted
    asking rent in €/m² per commune, flats (T1-T2, T3+) and houses apart, with
    its 95 % interval. Offline, free, every commune — unlike `rental_yield`,
    which needs our own cached rentals.

    Use it to get the `rent_monthly` of `rental_cashflow` when the person gave
    no rent: `estimate.rent_monthly` = rent €/m² × surface. **Several
    dwellings of one commune** (the ads of a search): ONE call with `items`,
    not one call each. Read `caveats`
    first: the figure is **charges included** (cash-flow wants hors charges),
    for an **unfurnished** let, and modelled for a dwelling of reference
    (52 m² flat, 37 m² T1-T2, 72 m² T3+, 92 m² house). Say it is an estimate,
    and from where.

    `furnished=true` raises that rent by `premium` {pct, origin, source,
    note}: measured on the commune's cached ads at the same type and size
    (`local`), else the national average (`national`). Quote the premium and
    its origin; there is no 95 % interval for a furnished rent.

    Args:
        city:          commune name, accents optional ("Saint-Étienne")
        insee:         INSEE code — wins over `city` (Paris 75056 = mean of
                       its arrondissements; 75101…75120 are sharper)
        department:    narrows an ambiguous `city` ("42")
        property_type: "apartment" (default) | "house"
        surface:       m² habitable, for the monthly figure
        rooms:         a flat's rooms: ≤ 2 → T1-T2 model, ≥ 3 → T3+ model
        items:         several dwellings of this commune, each {id, surface,
                       rooms, property_type, furnished} (top-level
                       `property_type`, `rooms` and `furnished` are their
                       defaults; `surface` is ignored); up to 50
        furnished:     true | false (default: the model's rent, unfurnished)

    Returns:
        {commune, insee, segment_label, furnished, premium{…}, rent_ppsqm,
         unfurnished_rent_ppsqm, interval_ppsqm (null if furnished), scope,
         n_obs_commune, year, charges, estimate{surface, rent_monthly, low,
         high}, caveats[...]}, or {error, candidates?} for an ambiguous name.
        With `items`: {commune, insee, year, charges, caveats (shared by all),
        estimates[{id, segment_label, rent_ppsqm, estimate{…}, caveats (its
        own)} or {id, error}]} in the order of `items`.
    """
    from . import rents

    try:
        if items is not None:
            return await asyncio.to_thread(
                rents.estimate_many, items, insee=insee,
                city=city, department=department, property_type=property_type, rooms=rooms,
                furnished=furnished)
        return await asyncio.to_thread(
            rents.estimate, insee=insee, city=city, department=department,
            property_type=property_type, rooms=rooms, surface=surface,
            furnished=furnished)
    except Exception as e:
        return {
            "error": f"{type(e).__name__}: {e}",
            "hint": "needs the local DVF DuckDB with its rents reference, "
                    "built by arpent-init (arpent-init --status dates it)",
        }


@mcp.tool()
async def property_tax_estimate(
    city: Optional[str] = None,
    insee: Optional[str] = None,
    department: Optional[str] = None,
    surface: Optional[float] = None,
    units: Optional[int] = None,
) -> dict:
    """Taxe foncière a dwelling (or a whole building) likely pays, in any
    commune of France, when the ad and the seller give none.

    From the REI of the DGFiP built into the local DVF file: the rates voted
    in the commune (commune, intercommunality, syndicates, TSE, GEMAPI, and
    the TEOM apart), exact, applied to the mean cadastral rental value of a
    dwelling of the commune brought to the m². An **estimate with a range**
    (±35 %, ±50 % where the department stood in): the dwelling's own rental
    value is not public. Say so, give `low`–`high`, and ask for the seller's
    tax notice, which settles it. `rental_cashflow(insee=…, surface=…)` uses
    it by itself when no `property_tax_annual` is given.

    Args:
        city:       commune name, accents optional
        insee:      INSEE code — wins over `city` (an arrondissement of Paris,
                    Lyon or Marseille is answered with its city)
        department: narrows an ambiguous `city`
        surface:    m² habitable, of all the dwellings together
        units:      number of dwellings (a building sold whole); without a
                    surface, that many dwellings of the commune's mean

    Returns:
        {commune, insee, year, rates_pct{commune, epci, syndicates, tse,
         gemapi, tasa, property_tax, teom}, basis{vlc_per_dwelling,
         dwellings_sampled, vlc_scope, surface_reference, base_ppsqm},
         estimate{base, property_tax, teom, total, low, high,
         property_tax_low, property_tax_high, total_per_unit?}, summary,
         caveats[...]}, or {error, candidates?}.
    """
    from . import property_tax

    try:
        return await asyncio.to_thread(
            property_tax.estimate, insee=insee, city=city, department=department,
            surface=surface, units=units)
    except Exception as e:
        return {
            "error": f"{type(e).__name__}: {e}",
            "hint": "needs the local DVF DuckDB with its REI reference, "
                    "built by arpent-init (arpent-init --status dates it)",
        }


@mcp.tool()
async def list_georisques_kinds() -> list[str]:
    """List Géorisques endpoints exposed by `georisques`:
    flood (azi/tri/ppr/catnat), seismic, radon, retrait-gonflement
    argiles (rga), ICPE/Seveso, sols pollués, cavités, mvts terrain."""
    return georisques_kinds()


@mcp.tool()
async def georisques(
    kind: str,
    code_insee: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    rayon_m: int = 1000,
    limit: int = 50,
) -> dict:
    """Risk data from georisques.gouv.fr for a commune (INSEE) or a
    point (lat/lng + radius).

    `kind`: see `list_georisques_kinds`. Common ones:
        gaspar     — risk summary
        azi / tri  — flood zones
        catnat     — past natural-disaster declarations
        sismicite  — seismic zoning
        rga        — clay shrink-swell (foundation cracks)
        icpe       — classified industrial sites (Seveso etc.)
        radon      — radon potential
    """
    key = f"georisques:{kind}:{code_insee}:{lat}:{lng}:{rayon_m}:{limit}"

    async def _do():
        return await od_georisques(
            kind=kind, code_insee=code_insee,
            lat=lat, lng=lng, rayon_m=rayon_m, limit=limit,
        )

    return await _cache.get_or_set(key, _do)


@mcp.tool()
async def electricity_tariff(
    option: str = "base",
    puissance_kva: Optional[int] = None,
    year_min: Optional[int] = None,
    limit: int = 50,
) -> list[dict]:
    """Regulated electricity tariff history (Tarif Bleu) from CRE open data.

    Args:
        option: "base" | "hphc" | "tempo"
        puissance_kva: 3, 6, 9, 12, 15, 18, 24, 30, 36
        year_min: e.g. 2020 (keeps tariffs in effect from this year on)

    Each row: date_debut/date_fin, p_souscrite (kVA), part_fixe_ht/ttc
    (€/year), part_variable_ht/ttc (€/kWh). Sorted most-recent first.
    """
    key = f"elec:{option}:{puissance_kva}:{year_min}:{limit}"

    async def _do():
        return await od_electricity_tariff(
            option=option, puissance_kva=puissance_kva,
            year_min=year_min, limit=limit,
        )

    return await _cache.get_or_set(key, _do)


@mcp.tool()
async def insee_lookup(code_postal: str) -> list[dict]:
    """Resolve a French postal code to INSEE commune codes (and centroid).
    One CP can map to several communes. Use the `code` (INSEE) for
    `dvf` / `georisques`."""
    key = f"insee:{code_postal}"

    async def _do():
        return await insee_from_postal(code_postal)

    return await _cache.get_or_set(key, _do)


# ---------- DPE ----------

@mcp.tool()
async def dpe(
    commune: Optional[str] = None,
    code_postal: Optional[str] = None,
    address: Optional[str] = None,
    surface_min: Optional[float] = None,
    surface_max: Optional[float] = None,
    etiquettes: Optional[list[str]] = None,
    limit: int = 50,
) -> dict:
    """Search DPE certificates from ADEME (DPE-v2, logements existants).

    At least one of `commune` / `code_postal` required.

    Args:
        commune: commune name (e.g. "Nancy")
        code_postal: postal code (e.g. "54000")
        address: optional street address for finer search
        surface_min / surface_max: surface filter (m²)
        etiquettes: filter by DPE class (e.g. ["A","B","C"])
        limit: max records (default 50, max 10 000)

    Returns distribution A–G, energy stats, and individual records.
    """
    key = f"dpe:{commune}:{code_postal}:{address}:{surface_min}:{surface_max}:{etiquettes}:{limit}"

    async def _do() -> dict:
        records = await od_dpe_search(
            commune=commune,
            code_postal=code_postal,
            address=address,
            surface_min=surface_min,
            surface_max=surface_max,
            etiquettes=etiquettes,
            limit=limit,
        )
        agg = od_dpe_aggregate(records)
        return {**agg, "records": [r.model_dump() for r in records]}

    return await _cache.get_or_set(key, _do)


# ---------- underpriced detection ----------
#
# The pipelines live in `arpent.detect`; what stays here is the part that
# is genuinely MCP's: the signature and docstring the LLM reads, and the
# response cache keyed on the arguments.


@mcp.tool()
async def detect_underpriced(
    city: str,
    property_type: str = "apartment",
    department: Optional[str] = None,
    max_price: Optional[float] = None,
    min_surface: Optional[float] = None,
    max_surface: Optional[float] = None,
    exclude_renovation: bool = False,
    k: int = 10,
    min_decote_pct: float = 5.0,
    limit: int = 10,
) -> dict:
    """Detect underpriced listings by comparing the asking price to a DVF cohort.

    For each listing found on Leboncoin, builds a cohort of up to `k`
    recent DVF comparable sales (same city, same type, surface ±40%).
    Computes the cohort median and the discount (décote) of the listing.

    Three pricing bases, because French property is sold three ways (the
    response says which one under `basis` / `unit`):

      dwelling  €/m² of floor area, against sales of the same type_local
      land      €/m² of *terrain*, against bare-plot sales — and against the
                subset DVF labels "terrain à bâtir" when there are enough of
                them nearby, since a field trades 40x below a serviced plot
      parking   the whole price, against `Dépendance` sales: €/m² of a 12 m²
                box is not a number anyone trades on

    For land and parking only the local DVF cohort is used: the commune-wide
    and cache fallbacks are both measured in €/m² of floor area, so a plot
    gets no score rather than a meaningless one.

    Args:
        city: city name (e.g. "Nancy")
        property_type: "apartment" | "house" | "immeuble" | "land" |
                       "parking" | "other"
        department: optional department number to disambiguate (e.g. "54")
        max_price: max asking price (€)
        min_surface / max_surface: surface filters (m²)
        exclude_renovation: if True, excludes listings with DPE F or G
        k: max DVF comparables per listing for cohort
        min_decote_pct: minimum discount % to include (default 5%)
        limit: max results to return (sorted by décote descending)

    Returns:
        {
          city, property_type, dvf_type_local,
          dvf_sales_loaded, listings_analyzed,
          results: [{
            title, price, surface, price_per_sqm,
            cohort_size, cohort_median_ppsqm,
            decote_pct, confidence, dpe, url
          }]
        }
    """
    key = (
        f"underpriced:{city}:{property_type}:{department}:{max_price}:"
        f"{min_surface}:{max_surface}:{exclude_renovation}:{k}:{min_decote_pct}:{limit}"
    )
    return await _cache.get_or_set(key, lambda: detect.immo.run(
        city=city, property_type=property_type, department=department,
        max_price=max_price, min_surface=min_surface, max_surface=max_surface,
        exclude_renovation=exclude_renovation, k=k,
        min_decote_pct=min_decote_pct, limit=limit,
    ))


@mcp.tool()
async def detect_underpriced_cars(
    brand: str,
    model: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    mileage_max: Optional[int] = None,
    fuel: Optional[str] = None,
    gearbox: Optional[str] = None,
    department: Optional[str] = None,
    city: Optional[str] = None,
    zipcode: Optional[str] = None,
    price_max: Optional[float] = None,
    pool_size: int = 100,
    k: int = 20,
    min_decote_pct: float = 10.0,
    limit: int = 10,
    enrich: bool = False,
) -> dict:
    """Detect underpriced car listings against a fitted price model.

    Cars are an asking-price market — there is no DVF for them — so the
    reference is built from comparable ads. Two ways, and the pool decides:

      hedonic     a regression fitted on the cohort,
                  log(price) ~ year + mileage + fuel + gearbox + trim + department,
                  which gives an expected price for *this* car and a residual σ
                  to size the gap against. Used whenever the pool supports it
                  (~25 ads+).
      knn_median  the median of the `k` nearest ads in (year, mileage), the
                  previous behaviour, kept as the fallback for thin cohorts.

    The difference shows at the edges: the 20 nearest examples of a 210 000 km
    car mostly have far less mileage, so their median is a price no such car
    sells for and the "discount" it reports is really the mileage. Every result
    carries `reference_model`, `expected_price` and `expected_range`; the fit's
    coefficients, σ and r² are in `price_model` at the top level — a
    depreciation of x %/year and y %/100 000 km you can argue with.

    The trim (finition) is read from the ad's title, and its premium is
    estimated from the cohort, so a GTI is not priced against the Lifes around
    it. An ad naming no trim is the reference. The department is a term of the
    fit when the cohort spans several; the most frequent one is the reference.
    `price_model` reports both as `trim_premiums_pct` and `department_effects_pct`.

    `enrich=True` adds the external quote (lacentrale.fr, argus fallback) and
    with it the one thing an asking-price market cannot see about itself: its
    own *level*. If every seller of that model in that region asks 15 % over
    the going rate, the cohort learns the inflated level and calls itself fair.
    The quote is compared to the cohort's reference at its median year and
    mileage, and `anchor.bias_pct` reports the gap. Its kind is
    `anchor.reference_kind`: "asking_price" for the lacentrale median of ads,
    "cote" for the argus price guide. A lacentrale asking price is mostly set by
    professionals, so a cohort *below* it is what a private market looks like and
    is not penalised; a cote is penalised in either direction.

    That gap lowers **confidence**, never the expected price: one scraped
    figure, for a car whose options and condition are unknown, does not get to
    move a price — but it does get to say how much to believe a discount
    measured against a cohort it disagrees with. The factor is bounded
    (never below x0.5), reported as `anchor.confidence_factor`, and explained
    in `anchor.note`. Below 5 % of gap nothing is applied: that is ordinary
    marketplace spread. Costs one extra fetch for the cohort, plus one per
    result as before.

    Args:
        brand: required car brand (e.g. "Peugeot")
        model: optional model (e.g. "208"); narrows pool sharply
        year_min/max: registration year range
        mileage_max: cap on km
        fuel: "essence" | "diesel" | "electrique" | "hybride" | "hybride rechargeable" | "gpl"
        gearbox: "manuelle" | "automatique"
        department/city/zipcode: location narrowing
        price_max: cap on asking price (€)
        pool_size: how many listings to sample for cohort building (default 100)
        k: cohort size per listing (default 20)
        min_decote_pct: minimum discount % to include (default 10%)
        limit: max results returned (sorted by décote desc)
        enrich: if True, fetch lacentrale.fr reference price for cross-check

    Returns:
        {
          brand, model, pool_size_loaded, analyzed,
          reference_model, price_model, anchor,
          results: [{
            title, price, year, mileage_km, brand, model, fuel, gearbox, trim,
            reference_model, expected_price, expected_range,
            cohort_size, cohort_median_price, decote_pct, score, confidence,
            seller_kind, url,
            [lacentrale_ref, lacentrale_decote_pct, lacentrale_kind]  # if enrich=True
          }]
        }
    """
    key = (
        f"underpriced_cars:{brand}:{model}:{year_min}:{year_max}:{mileage_max}:"
        f"{fuel}:{gearbox}:{department}:{city}:{zipcode}:{price_max}:"
        f"{pool_size}:{k}:{min_decote_pct}:{limit}:{enrich}"
    )
    return await _cache.get_or_set(key, lambda: detect.cars.run(
        brand=brand, model=model, year_min=year_min, year_max=year_max,
        mileage_max=mileage_max, fuel=fuel, gearbox=gearbox,
        department=department, city=city, zipcode=zipcode, price_max=price_max,
        pool_size=pool_size, k=k, min_decote_pct=min_decote_pct, limit=limit,
        enrich=enrich,
    ))


@mcp.tool()
async def search_cache(
    kind: str = "for_sale",
    q: Optional[str] = None,
    property_type: Optional[str] = None,
    city: Optional[str] = None,
    zipcode: Optional[str] = None,
    department: Optional[str] = None,
    price_min: Optional[float] = None,
    price_max: Optional[float] = None,
    surface_min: Optional[float] = None,
    surface_max: Optional[float] = None,
    rooms_min: Optional[int] = None,
    furnished: Optional[bool] = None,
    dpe_max: Optional[str] = None,
    seller_kind: Optional[str] = None,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    year_min: Optional[int] = None,
    mileage_max: Optional[int] = None,
    near_lat: Optional[float] = None,
    near_lng: Optional[float] = None,
    radius_km: float = 10.0,
    station_max_m: Optional[int] = None,
    school_max_m: Optional[int] = None,
    school_level: Optional[str] = None,
    sort: str = "recent",
    page: int = 1,
    page_size: int = 10,
) -> dict:
    """Search listings ALREADY in the local cache — free, instant, no scraping.

    Call this BEFORE `search` (which scrapes leboncoin and costs credit per
    page). Each result carries its market position (`market.decote_pct`, the
    gap under the local DVF reference) and the summary gives `total`,
    `median_price` and `median_ppsqm` over all matches, not just the page.

    - kind: "for_sale" | "for_rent"<cars> | "car"</cars>
    - q: keywords, comma-separated terms, words in order (« vue mer, piscine »
      matches « vue sur la mer » but not « commerce »)
    - property_type: apartment | house | immeuble | land | parking | other
    - furnished: true (meublé) | false (non meublé); ads that do not say are in
      neither, so an omitted filter finds more
    - dpe_max: worst acceptable label ("C" → A, B or C)
    - seller_kind: "private" | "pro"
    - near_lat/near_lng + radius_km: a circle (geocode a place first)
    - station_max_m / school_max_m: train station (no metro/tram) / school
      within N m; school_level maternelle|elementaire|college|lycee
    - sort: recent | relevance | discount | price_asc | price_desc |
      ppsqm_asc | ppsqm_desc | surface_desc | station_asc | school_asc

    Results carry `proximity` in metres, approximate (blurred ad point).
    For properties, `excerpt` includes the description or selected passages
    around the keywords. Check the wording before claiming an amenity exists
    (e.g. "sans piscine"). Use `listing_facts(listing_id)` when available
    to read the original text, or request a smaller page for more detail.

    An empty result means "not indexed here yet", not "nothing on the market":
    say so, and offer `search` (paid) only if the user wants live results.
    """
    from .tools import cache_search

    if (near_lat is None) != (near_lng is None):
        return {"error": "invalid filters: near_lat and near_lng go together"}
    params = {k: v for k, v in locals().items()
              if k in cache_search.CacheQuery.model_fields and v is not None}
    if not cars.enabled() and cars.asked(params):
        return {"error": cars.REFUSED}
    if near_lat is not None:
        params["near"] = f"{near_lat},{near_lng}"
    try:
        cq = cache_search.CacheQuery(**params)
    except ValueError as e:
        return {"error": f"invalid filters: {e}"}
    return await asyncio.to_thread(cache_search.search, cq, for_assistant=cq.kind != "car")


@mcp.tool()
async def borrowing_capacity(
    income_monthly: float,
    income_basis: str = "net",
    status: str = "non_cadre",
    other_income_monthly: float = 0.0,
    rental_income_monthly: float = 0.0,
    charges_monthly: float = 0.0,
    down_payment: float = 0.0,
    years: int = 25,
    rate_pct: Optional[float] = None,
    insurance_pct: float = 0.30,
    new_build: bool = False,
) -> dict:
    """Maximal purchase price, fees included, for a buyer's income — computed,
    never estimated: quote `summary` and `assumptions` rather than redoing it.

    - income_monthly + income_basis: "net" (before income tax, what banks use)
      or "gross" — say which one the user gave; « 3K8 brut » is not 3 800 net.
    - status: non_cadre | cadre | fonction_publique | independant (gross → net)
    - charges_monthly: loans already being repaid
    - down_payment: apport; years: 5–30 (25 is the HCSF limit)
    - rate_pct: omit for an indicative market rate (and say it is indicative)
    - new_build: notary fees 2.5 % instead of 7.5 %

    Rules: 35 % debt ratio insurance included, rental income at 70 %, notary
    and guarantee fees inside the budget. Read `warnings` to the user.
    Then search with `search_cache(price_max=price_max, ...)`.
    """
    from .tools import borrowing

    try:
        who = borrowing.Borrower(
            income_monthly, income_basis, status,  # type: ignore[arg-type]
            other_income_monthly, rental_income_monthly, charges_monthly, down_payment)
        terms = borrowing.LoanTerms(years, rate_pct, insurance_pct, new_build=new_build)
    except ValueError as e:
        return {"error": f"invalid input: {e}"}
    return borrowing.borrowing_capacity(who, terms)


@mcp.tool()
async def rent_capacity(
    income_monthly: float,
    income_basis: str = "net",
    status: str = "non_cadre",
    other_income_monthly: float = 0.0,
    charges_monthly: float = 0.0,
) -> dict:
    """Maximal monthly rent, charges included, landlords will accept for this
    income (income ≥ 3 × rent). Same income fields as `borrowing_capacity`.
    Then search with `search_cache(kind="for_rent", price_max=rent_max, ...)`.
    """
    from .tools import borrowing

    try:
        who = borrowing.Borrower(
            income_monthly, income_basis, status,  # type: ignore[arg-type]
            other_income_monthly, 0.0, charges_monthly)
    except ValueError as e:
        return {"error": f"invalid input: {e}"}
    return borrowing.rent_capacity(who)


@mcp.tool()
async def rental_cashflow(
    price: float,
    rent_monthly: Optional[float] = None,
    lots: Optional[list[dict]] = None,
    listing_id: Optional[str] = None,
    reading: Optional[dict] = None,
    rent_charges_monthly: Optional[float] = None,
    units: Optional[int] = None,
    insee: Optional[str] = None,
    surface: Optional[float] = None,
    monthly_payment: Optional[float] = None,
    down_payment: Optional[float] = None,
    co_ownership_annual: Optional[float] = None,
    property_tax_annual: Optional[float] = None,
    insurance_annual: Optional[float] = None,
    management_pct: Optional[float] = None,
    maintenance_pct: Optional[float] = None,
    vacancy_months: Optional[float] = None,
    unpaid_pct: Optional[float] = None,
    tax_regime: Optional[str] = None,
    tax_bracket_pct: Optional[int] = None,
    furniture_cost: float = 0.0,
    furnished: Optional[bool] = None,
    furnished_premium_pct: Optional[float] = None,
    property_type: Optional[str] = None,
    works_cost: float = 0.0,
    works_financed: bool = True,
    years: int = 25,
    rate_pct: Optional[float] = None,
    insurance_pct: float = 0.30,
    new_build: bool = False,
) -> dict:
    """Cash-flow of a rental investment, first year, before and after tax:
    rent minus vacancy and unpaid rent, owner's costs, loan and income tax.

    Only `price` and the rent are required: `rent_monthly` (excluding
    charges), or `lots` — no rent in the ad: take `estimate.rent_monthly` of
    `rent_estimate` and say so. Pass
    every other figure the person gave and leave out the rest — each missing
    one gets a stated default (`defaults_used`, `assumptions`). Compute first,
    then ask for the figures that would move the result most; never hold the
    estimate back for want of a detail.

    - lots: instead of `rent_monthly`, the property let lot by lot — a
      building, a flat with its garage: [{kind: logement|garage|local|autre,
      rent_monthly (hors charges), charges_monthly, source:
      annonce|estime|utilisateur, quote, label}]. A rent from an ad comes from
      `listing_facts(listing_id)`, lot by lot with its `quote` (the passage of
      the ad); pass `listing_id` with it: a lot « annonce » whose quote is not
      in the ad, or does not hold its amount, is refused. A lot the ad does
      not price: `source: "estime"` (rent_estimate) or "utilisateur". The
      total rent and charges are the lots'; several « logement » make a
      building (`units`)
    - rent_charges_monthly: the recoverable charges inside `rent_monthly` when
      that rent is charges included (« CC », or `rent_estimate`), or when it
      adds a « HC » rent and a « CC » one (« 410 € HC + 625 € CC »): pass the
      total as rent_monthly and the charges here; they are taken out, never
      counted as income. CC with charges unknown: say so, never sum silently
    - units: number of dwellings when several are sold together (immeuble de
      rapport, « vendu loué », « 3 appartements »): no co-ownership, so the
      insurance and upkeep defaults are a whole building's. Only a number the
      ad or the person gives, never deduced from the rooms, the surface or
      what could be created there; a shop is no dwelling (a lot `local`).
      Unknown: property_type "building" alone
    - property_type: apartment (default) | house | building (sold whole).
      A house has no co-ownership but a dearer landlord insurance and upkeep
      (roof, front, grounds): pass it for every house ad
    - works_cost: works at purchase (renovation, a DPE F or G to bring up —
      G may no longer be let since 2025, F from 2028 — or works the ad or the
      person mentions). works_financed (default true): in the loan, else paid
      on top of the down payment. First year: deducted in réel (the loss off
      the other income up to 10 700 €), depreciated in LMNP réel, nothing in micro
    - listing_id: always pass it for an ad: its taxe foncière stands for the
      one not given, `units` the ad contradicts or does not back is refused,
      and `warnings` say what the ad announces that the sums leave out
    - reading: with listing_id, what YOU read in the whole ad (the
      `description` of `listing_facts`), each fact with the exact passage that
      proves it: {units: {value, quote}, shops: {value, quote},
      property_tax_annual: {value, quote}, works: [{what, quote, cost}]}.
      Homes that exist (« 3 T2 et 1 T3 »: 4), shops however said (« ancienne
      boulangerie »), works to do (what: toiture, façade, électricité,
      chauffage, menuiseries, plomberie, isolation, travaux). The passage is
      checked; a fact the ad does not state is left out, never guessed. Where
      the site's own patterns read otherwise, `warnings` give both
    - insee, surface: the commune and the m² habitable (all dwellings): with
      no property_tax_annual, the taxe foncière is the commune's estimate
      (`property_tax_estimate`, TEOM left out as the tenant pays it back)
      instead of one month of rent
    - furnished: the state the rent stands for, when known (the ad,
      `listing_facts`, the person): true meublé, false non meublé. The regimes
      of the other state are then compared on a rent moved by the premium
      (`regimes[].rent_monthly`, `rent_adjusted`), the rent given never
      changes; true also makes lmnp_micro the default regime. Unknown: leave
      it out, never guess
    - furnished_premium_pct: that premium (`rent_estimate`'s `premium.pct`);
      default: the commune's with `insee`, else the national average
    - monthly_payment: the loan payment if known (e.g. from
      `borrowing_capacity`); otherwise it is computed from the price,
      `down_payment` (default 10 % of the price), years, rate_pct, new_build
    - tax_regime: micro_foncier (default) | reel | lmnp_micro | lmnp_reel
    - tax_bracket_pct: 0 | 11 | 30 | 41 | 45 (default 30, said as assumed)
    - vacancy_months (default 1), unpaid_pct (default 3), maintenance_pct
      (default 5), management_pct (default 0, self-managed)

    Quote `summary`, the `assumptions` and every `warnings`. The numbers are a
    calculation, not an opinion: give yours as well (`next`).
    """
    from . import ad_reading
    from .listing_facts import checks, contradiction, for_card, from_ad, verify_lots
    from .tools import borrowing, cashflow

    # The ad, read once: what it says, and what the lots quote from it.
    found = await asyncio.to_thread(_cached_texts, [listing_id]) if listing_id else {}
    ad = for_card(found[listing_id]) if listing_id and found.get(listing_id) else None
    partial = bool(listing_id and ad is not None
                   and await asyncio.to_thread(_cached_cut, [listing_id]))
    try:
        if reading is not None:
            if ad is None or not listing_id:
                raise ValueError("reading : passe le listing_id d'une annonce du cache, dont le "
                                 "texte vérifie les passages")
            ad = ad_reading.merge(ad, ad_reading.read(found[listing_id], reading))
        if partial:
            ad = {**(ad or {}), "partial": True}
        given: dict[str, Any] = {
            "co_ownership_annual": co_ownership_annual, "property_tax_annual": property_tax_annual,
            "insurance_annual": insurance_annual, "management_pct": management_pct,
            "maintenance_pct": maintenance_pct, "vacancy_months": vacancy_months,
            "unpaid_pct": unpaid_pct, "furniture_cost": furniture_cost,
            "rent_charges_monthly": rent_charges_monthly, "units": units,
            "property_type": property_type, "works_cost": works_cost,
            "furnished": furnished, "furnished_premium_pct": furnished_premium_pct}
        if (rent_monthly is None) == (lots is None):
            raise ValueError("rent_monthly ou lots, l'un des deux (pas les deux : un loyer "
                             "par lot ne s'ajoute pas à un total)")
        if why := contradiction(ad, units, lots is not None, property_type):
            raise ValueError(why)
        if rent_monthly is not None:
            home = cashflow.Rental(price, rent_monthly, **{**given, **from_ad(ad, given)})
        else:
            parsed = cashflow.lots_from(lots)
            why = verify_lots(parsed, listing_id, lambda ids: found)
            if why:
                return {"error": f"invalid lots: {why}"}
            home = cashflow.Rental.from_lots(price, parsed, **given)
        tax = cashflow.Tax(tax_regime, tax_bracket_pct)
        terms = borrowing.LoanTerms(years, rate_pct, insurance_pct, new_build=new_build)
    except ValueError as e:
        return {"error": f"invalid input: {e}"}
    estimate = None
    ad_tax = ad["property_tax_annual"] if ad else None
    if property_tax_annual is None and ad_tax is None and insee:
        from . import property_tax

        # home.units: the dwellings of the lots when `units` is not given.
        estimate = await asyncio.to_thread(property_tax.for_cashflow, insee, surface,
                                           home.units)
    premium = None
    if insee and furnished is not None and furnished_premium_pct is None:
        from . import rents

        premium = await asyncio.to_thread(rents.premium, insee, home.property_type)
    try:
        out = cashflow.rental_cashflow(home, tax, terms, down_payment, monthly_payment,
                                       works_financed=works_financed,
                                       property_tax_estimate=estimate,
                                       furnished_premium=premium, property_tax_ad=ad_tax)
    except ValueError as e:
        return {"error": f"invalid input: {e}"}
    out["warnings"] = checks(ad, {
        "units": home.units, "property_type": home.kind, "lots": out.get("lots"),
        "works_cost": works_cost,
        "property_tax_annual": out["figures"]["property_tax_annual"]}) + out["warnings"]
    if listing_id:
        out["listing_id"] = listing_id
    return out


def _cached_texts(ids: list[str]) -> dict[str, str]:
    from .tools import cache_search
    try:
        return cache_search.texts(ids)
    except Exception:  # noqa: BLE001 — no cache: nothing can be checked, said as missing
        return {}


def _cached_cut(ids: list[str]) -> set[str]:
    from .tools import cache_search
    try:
        return cache_search.cut_short(ids)
    except Exception:  # noqa: BLE001 — a file being replaced: the sums still run
        return set()


@mcp.tool()
async def listing_facts(listing_id: str, part: int = 1) -> dict:
    """Read a cached property's original description and rental facts, free.

    Check details missing from a search excerpt here. Read `description`
    from part 1 through `parts` in order. Facts always cover the entire ad,
    but patterns read them and miss what is said in other words: read the
    description yourself, and give the cash-flow what you read (`reading`,
    each fact with its exact passage).

    For the cash-flow of an ad (a building, a flat « vendu loué »): its lots
    and their rents (HC or CC), charges, rented garages, taxe foncière,
    « vendu loué », DPE, the shops (`shops`) and works (`works`) it announces,
    each with `quote`, the exact passage of the ad. `units` is what exists,
    not what could be created; null, the patterns did not find it: look for it
    in the description, and never give a number no passage backs.
    Pass `facts.lots` as they are to `rental_cashflow(lots=…, listing_id=…)`
    (and `units`, `property_tax_annual`); add the lots the ad does not price
    with `source: "estime"`. `listing.furnished` (true, false, or null when the
    ad does not say) goes to `rental_cashflow(furnished=…)` with a rent of the
    ad. `unclear` lists what the ad leaves open (a CC
    rent without its charges, an estimated rent, a total that is not the sum
    of the lots): say each one, never settle it yourself.
    `incomplete`, when present: only the beginning of the ad is stored. Follow
    what it says before any cash-flow, and never take silence for « no works ».
    """
    from .tools import cache_search

    found = await asyncio.to_thread(cache_search.facts, listing_id, part)
    if found is None:
        return {"error": f"annonce inconnue : {listing_id} — reprends un id de search_cache"}
    return found


@mcp.tool()
async def offer_advice(listing_id: str, works: Optional[float] = None) -> dict:
    """How much to offer for a cached property on sale — computed, free, never
    a figure of your own: opening offer, target and ceiling in euros.

    Anchored on the DVF sales around it, never above the asking price.
    - works: euros of works, only if the user or a quote gave the amount;
      omit it otherwise and say that works are not counted.

    `advice.lines` lead from the nearby sales to `target`, each with its
    source; `assumed: true` marks an assumption, not a measurement: say so.
    Quote `verdict`, the range, `confidence`, `checks`, and that it is an
    estimate, not an appraisal. `status: "refused"` means the data cannot
    support a price: give `reason`, and no figure in its place.
    """
    from .tools import listing_offer

    if works is not None and not (math.isfinite(works) and works >= 0):
        return {"error": "invalid input: works doit être un montant positif"}
    found = await asyncio.to_thread(listing_offer.find, listing_id, works)
    if found is None:
        return {"error": f"annonce inconnue : {listing_id} — reprends un id de search_cache"}
    return found


@mcp.tool()
async def cache_stats() -> dict:
    """Return the local listings cache summary.

    Use this to check how much historical data is available for cohort
    queries before running `detect_underpriced_*`. A larger cache (more
    listings, especially in your target department) means tighter cohort
    medians and higher confidence scores.

    `response_cache` covers the separate TTL cache in front of every
    scrape/open-data call. Its disk tier survives server restarts, so a
    repeated search within `disk_ttl_seconds` costs nothing at BrightData.
    """
    listings_stats, disk = await asyncio.gather(
        asyncio.to_thread(store.stats),
        asyncio.to_thread(store.cache_disk_stats),
    )
    return {
        **listings_stats,
        "response_cache": {**_cache.stats(), **disk},
    }


# ---------- lifecycle ----------

@mcp.tool()
async def shutdown_browser() -> str:
    """Close the warm browser context (frees memory). Auto-restarts on next call."""
    await get_pool().stop()
    return "ok"


def _install_parent_death_signal() -> None:
    """Linux-only: ask the kernel to deliver SIGTERM when our parent dies.

    Claude Desktop launches this server via SSH; when the SSH session
    drops, sshd dies but Python keeps holding the (now broken) stdio
    pipe and waits forever. Each reconnect then spawns a new instance,
    and stale instances accumulate (we have seen 4+ in production).
    PR_SET_PDEATHSIG (prctl op 1) reaps us automatically.
    """
    import ctypes
    import platform
    import signal
    if platform.system() != "Linux":
        return
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        # PR_SET_PDEATHSIG = 1
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)
    except OSError:
        # Non-fatal: server still works, just won't auto-reap on parent loss.
        pass


def main() -> None:
    import logging

    _install_parent_death_signal()

    # stderr: stdout is the MCP transport, anything written there corrupts it.
    from . import logs

    logs.setup()
    log = logging.getLogger("arpent")

    # Say what this process can actually do, before the first tool call rather
    # than halfway through a scrape.
    try:
        cfg = settings.load()
        log.info("arpent-mcp starting — %s", cfg.describe())
        for problem in cfg.problems():
            log.warning("config: %s", problem)
    except Exception as e:  # never let config reporting stop the server
        log.warning("could not summarise configuration: %s", e)

    # One sweep per process: expired rows are already invisible to reads,
    # this just stops the table growing without bound across restarts. It is also
    # the first opening of listings.db after a deployment, which migrates it and
    # reads the sales again, before the API starts (deploy/compose.yml).
    try:
        store.cache_purge_expired()
    except Exception:  # a cold/locked cache file must not block startup
        pass
    if "--http" in sys.argv:
        _serve_http()
        return
    mcp.run(transport="sse" if "--sse" in sys.argv else "stdio")


def _serve_http() -> None:
    """Streamable HTTP: on 127.0.0.1 behind `tailscale serve` (bare metal),
    or on 0.0.0.0 in a container, where ARPENT_MCP_TOKEN is then mandatory."""
    import uvicorn

    from . import mcp_auth

    mcp.settings.port = int(os.getenv("MCP_HTTP_PORT", "8000"))
    mcp.settings.host = os.getenv("MCP_HTTP_HOST", mcp.settings.host)
    # FastMCP's DNS-rebinding guard only admits localhost Host headers, so a
    # proxied or compose service name must be allowed too. Without settings
    # (FastMCP built for a non-loopback host) there is no guard: every Host
    # header is already admitted, there is nothing to add.
    extra = [h for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if h]
    security = mcp.settings.transport_security
    if security is not None:
        security.allowed_hosts += extra
    token = mcp_auth.token()
    problem = mcp_auth.startup_problem(mcp.settings.host, token)
    if problem:
        sys.exit(problem)
    app: Any = mcp.streamable_http_app()
    if token:
        app = mcp_auth.BearerAuth(app, token)
    # What FastMCP.run does for this transport, with the auth layer around it.
    uvicorn.run(app, host=mcp.settings.host, port=mcp.settings.port, log_config=None)


if __name__ == "__main__":
    main()
