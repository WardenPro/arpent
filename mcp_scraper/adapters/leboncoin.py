"""Leboncoin adapter.

Strategy: drive a real browser via patchright, navigate to the search /
listing URLs, and read the SSR __NEXT_DATA__ blob (it always contains
the full ad payloads at `props.pageProps.searchData.ads`). The runtime
/finder/search XHR may return aggregate counts only, so we don't rely
on it for listings.

Defensive parsing: missing fields -> None. The adapter accepts the
neutral `SearchFilters` schema; criteria the LBC URL doesn't expose
cleanly are applied client-side (post-fetch) for accuracy.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from typing import Any, Optional
from urllib.parse import urlencode

from .. import brd
from ..backends import normalize_backend
from ..browser import get_pool, human_move, human_pause, human_scroll
from ..filters import SearchFilters, matches
from ..schemas import Listing, Location, Money, SearchResult, Seller
from .base import ScrapeAdapter, registry

_log = logging.getLogger(__name__)


_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
    re.DOTALL,
)


def _extract_next_data_from_html(html: str) -> Optional[dict]:
    """Pull and parse the SSR __NEXT_DATA__ blob from a raw HTML string."""
    m = _NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


BASE = "https://www.leboncoin.fr"
SEARCH_API_FRAGMENT = "/finder/search"


# leboncoin URL codes
_CATEGORY_BY_KIND_AND_TYPE: dict[tuple[str, str], str] = {
    # (kind, property_type) -> top-level category id
    ("for_sale", "house"):     "9",   # ventes_immobilieres
    ("for_sale", "apartment"): "9",
    ("for_sale", "land"):      "9",
    ("for_sale", "parking"):   "9",
    ("for_rent", "house"):     "10",  # locations
    ("for_rent", "apartment"): "10",
    ("car", ""):               "2",   # voitures
    ("car", "car"):            "2",
}

# leboncoin URL params for vehicles (kind="car").
_URL_FUEL: dict[str, str] = {
    "essence":     "1",
    "diesel":      "2",
    "gpl":         "3",
    "electrique":  "4",
    "électrique":  "4",
    # Measured live 23/09/2026 on Corolla 2022+: 5 = "Autre" (17 ads, all
    # dropped by the client-side fuel check → empty result), 6 = "Hybride"
    # (751), 8 = "Hybride rechargeable" (329).
    "hybride":     "6",
    "hybrid":      "6",
    "hybride rechargeable": "8",
    "hybrid rechargeable":  "8",
}
_URL_GEARBOX: dict[str, str] = {
    "manuelle":     "1",
    "manuel":       "1",
    "automatique":  "2",
    "auto":         "2",
}

# OUTSIDE_ACCESS / amenities supported as URL filters by LBC's web form
_OUTSIDE_ACCESS = {"garden", "terrace", "balcony"}


# ---------- listing parsing ----------

def _first_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(" ", "").replace(",", "."))
        except ValueError:
            return None
    return None


def _money(ad: dict | None) -> Optional[Money]:
    if not ad:
        return None
    amount = _first_number(ad.get("price"))
    currency = ad.get("price_currency") or "EUR"
    if amount is None:
        return None
    return Money(amount=amount, currency=currency)


def _location(ad: dict | None) -> Optional[Location]:
    if not ad:
        return None
    loc = ad.get("location") or {}
    if not loc:
        return None
    return Location(
        city=loc.get("city_label") or loc.get("city"),
        zipcode=loc.get("zipcode"),
        region=loc.get("region_name"),
        country=loc.get("country_id"),
        lat=loc.get("lat"),
        lng=loc.get("lng"),
    )


def _images(ad: dict | None) -> list[str]:
    if not ad:
        return []
    imgs = ad.get("images") or {}
    if isinstance(imgs, list):
        return [u for u in imgs if isinstance(u, str)]
    urls = imgs.get("urls_large") or imgs.get("urls") or []
    if isinstance(urls, list):
        out = [u for u in urls if isinstance(u, str)]
        if out:
            return out
    thumb = imgs.get("thumb_url")
    return [thumb] if isinstance(thumb, str) else []


def _seller(ad: dict | None) -> Optional[Seller]:
    if not ad:
        return None
    owner = ad.get("owner")
    if not owner:
        return None
    return Seller(
        name=owner.get("name"),
        kind=owner.get("type"),
        url=None,
    )


def _attributes(ad: dict | None) -> dict[str, str]:
    if not ad:
        return {}
    attrs = ad.get("attributes")
    if not isinstance(attrs, list):
        return {}
    out: dict[str, str] = {}
    for a in attrs:
        if not isinstance(a, dict):
            continue
        key = a.get("key_label") or a.get("key")
        if not key:
            continue
        value = a.get("value_label")
        if value is None:
            values = a.get("values_label")
            if isinstance(values, list) and values:
                value = values[0] if len(values) == 1 else values
        if value is None:
            value = a.get("value")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value if v is not None)
        if value is None or value == "":
            continue
        out[str(key)] = str(value)
    return out


def _category(ad: dict) -> Optional[str]:
    cat = ad.get("category_name")
    if cat:
        return cat
    sub = ad.get("category")
    if isinstance(sub, dict):
        return sub.get("name")
    return None


def _url(ad: dict) -> str:
    if isinstance(ad.get("url"), str):
        return ad["url"]
    list_id = ad.get("list_id") or ad.get("id")
    return f"{BASE}/ad/{list_id}" if list_id is not None else BASE


def listing_from_ad(ad: dict) -> Optional[Listing]:
    if not isinstance(ad, dict):
        return None
    list_id = ad.get("list_id") or ad.get("id")
    if list_id is None:
        return None
    return Listing(
        site="leboncoin",
        id=str(list_id),
        url=_url(ad),
        title=ad.get("subject") or ad.get("title") or "",
        price=_money(ad),
        description=ad.get("body"),
        category=_category(ad),
        images=_images(ad),
        location=_location(ad),
        seller=_seller(ad),
        posted_at=ad.get("first_publication_date") or ad.get("publication_date"),
        attributes=_attributes(ad),
    )


# ---------- URL building ----------

def _range(lo: Optional[float], hi: Optional[float]) -> Optional[str]:
    if lo is None and hi is None:
        return None
    lo_s = f"{int(lo)}" if lo is not None else "min"
    hi_s = f"{int(hi)}" if hi is not None else "max"
    return f"{lo_s}-{hi_s}"


def _car_model_token(filters: SearchFilters) -> str:
    """leboncoin's `u_car_model` value: "<BRAND>_<model label, verbatim>".

    The label is case- AND space-sensitive on leboncoin's side, and no rule
    derives it: live tokens harvested from a TOYOTA search page include
    `TOYOTA_Auris`, `TOYOTA_RAV4`, `TOYOTA_C-HR`, `TOYOTA_Yaris Cross` and
    `TOYOTA_PROACE CITY Verso` — title case, all caps, hyphens and spaces all
    appear. Upper-casing the model and folding its spaces to underscores
    (what this did until 10/08/2026) makes leboncoin answer `total: 0` with
    no ads and no error: measured on department 74, `TOYOTA_AURIS` → 0,
    `TOYOTA_Auris` → 7. Every model-filtered car search was silently empty,
    including all nine canonical ones in `scripts/refresh_pool.py`.

    So the model goes through verbatim, and because a caller cannot be
    expected to know leboncoin's exact spelling, `_search_with` drops the
    param and filters the model post-fetch when it comes back empty.
    """
    brand = (filters.brand or "").upper().replace(" ", "_")
    model = filters.model or ""
    return f"{brand}_{model}" if brand else model


def _build_url(query: Optional[str], filters: SearchFilters, page: int) -> str:
    params: dict[str, Any] = {}

    if query:
        params["text"] = query

    cat = _CATEGORY_BY_KIND_AND_TYPE.get((filters.kind or "", filters.property_type or ""))
    if not cat and filters.kind == "for_sale":
        cat = "9"
    elif not cat and filters.kind == "for_rent":
        cat = "10"
    if cat:
        params["category"] = cat

    # NOTE: do NOT set real_estate_type — leboncoin's DataDome treats
    # any value here as a high-signal bot heuristic and returns a GeeTest
    # captcha that BrightData currently cannot solve. We filter by
    # property_type post-fetch in filters.matches() instead.

    r = _range(filters.price_min, filters.price_max)
    if r:
        params["price"] = r

    r = _range(filters.surface_min, filters.surface_max)
    if r:
        params["square"] = r

    r = _range(filters.rooms_min, filters.rooms_max)
    if r:
        params["rooms"] = r

    if filters.dpe:
        params["energy_rate"] = ",".join(c.lower() for c in filters.dpe)
    if filters.ges:
        params["ges"] = ",".join(c.lower() for c in filters.ges)

    # Vehicle params — only meaningful when kind=="car" (category=2).
    if filters.kind == "car":
        if filters.brand:
            params["u_car_brand"] = filters.brand.upper().replace(" ", "_")
        if filters.model:
            params["u_car_model"] = _car_model_token(filters)
        r = _range(filters.mileage_min, filters.mileage_max)
        if r:
            params["mileage"] = r
        r = _range(filters.year_min, filters.year_max)
        if r:
            params["regdate"] = r
        if filters.fuel:
            code = _URL_FUEL.get(filters.fuel.lower())
            if code:
                params["fuel"] = code
        if filters.gearbox:
            code = _URL_GEARBOX.get(filters.gearbox.lower())
            if code:
                params["gearbox"] = code
        if filters.vehicle_type:
            params["vehicle_type"] = filters.vehicle_type.lower()

    if filters.features:
        outside = [f for f in filters.features if f in _OUTSIDE_ACCESS]
        if outside:
            params["outside_access"] = ",".join(outside)
        if "elevator" in filters.features:
            params["elevator"] = "1"
        if "parking" in filters.features:
            params["parking"] = "1"
        if "pool" in filters.features:
            params["swimming_pool"] = "1"
        if "cellar" in filters.features:
            params["cellar"] = "1"

    # leboncoin `locations` token formats (in priority order):
    #   "Annecy_74000"   — city + zipcode (most precise)
    #   "Annecy"          — city alone (all zipcodes of that city)
    #   "74100"           — zipcode alone (resolves to the matching commune)
    #   "d_74"            — department-wide
    # Previous bug: passing only `zipcode` (no city) dropped the param,
    # producing a national-wide search that returned ~800k ads and
    # silently exceeded our pagination budget.
    #   "<label>__<lat>_<lng>_<default_radius>_<radius>" — native circular
    #     radius search. leboncoin filters by a real geographic circle around
    #     the point instead of resolving to a single commune. The SSR decodes
    #     this token into `area: {lat, lng, default_radius, radius}`, and the
    #     effective circle radius is the SUM of the two trailing numbers
    #     (empirically: 15000_15000 → ~30 km cutoff, 30000_30000 → ~60 km,
    #     30000_1000 → ~31 km; a trailing 0 disables the radius entirely).
    #     So we split the requested radius across both fields (each = R/2,
    #     min 1 so neither is 0). Caveats: a single trailing number is
    #     silently ignored (commune fallback) and an empty label degrades to
    #     a national search — hence the non-empty label and both fields.
    loc_token: Optional[str] = None
    if filters.near:
        n = filters.near
        label = n.label or filters.city or "France"
        r = int(n.radius_m)
        b = max(r // 2, 1)
        a = max(r - b, 1)   # a + b == r (within 1 of the requested radius)
        loc_token = f"{label}__{n.lat}_{n.lng}_{a}_{b}"
    elif filters.city and filters.zipcode:
        loc_token = f"{filters.city}_{filters.zipcode}"
    elif filters.city:
        loc_token = filters.city
    elif filters.zipcode:
        loc_token = filters.zipcode
    elif filters.department:
        loc_token = f"d_{filters.department}"
    if loc_token:
        params["locations"] = loc_token

    if filters.seller_kind == "private":
        params["owner_type"] = "private"
    elif filters.seller_kind == "pro":
        params["owner_type"] = "pro"

    if page and page > 1:
        params["page"] = page

    qs = urlencode(params, doseq=True)
    return f"{BASE}/recherche{'?' + qs if qs else ''}"


# ---------- JSON finder API (Web Unlocker only) ----------
#
# leboncoin's web frontend reads listings from POST https://api.leboncoin.fr
# /finder/search, returning ~70 KB of pure JSON per page vs ~370 KB for the
# gzipped SSR HTML. The residential proxy refuses POST (no-KYC mode), so this
# path is Web Unlocker only. `api_key` is the public key embedded in the LBC
# web bundle; if LBC rotates it, refresh this constant.
API_SEARCH_URL = "https://api.leboncoin.fr/finder/search"
_LBC_API_KEY = "ba0c2dad52b3ec5e911c2d4ff9b5af18"  # gitleaks:allow — public key of the LBC web bundle
_API_PAGE_SIZE = 35

# leboncoin `real_estate_type` enum as the JSON API expects it. Verified
# against live ad payloads (value_label): 1=Maison, 2=Appartement, 3=Terrain,
# 4=Parking, 5=Autre. The HTML search URL uses a *different* numbering, but
# we never send it there (see the DataDome note in `_build_url`).
_API_REAL_ESTATE_TYPE: dict[str, str] = {
    "house": "1",
    "apartment": "2",
    "land": "3",
    "parking": "4",
    "other": "5",
}

_API_HEADERS = {
    "Content-Type": "application/json",
    "api_key": _LBC_API_KEY,
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "Origin": "https://www.leboncoin.fr",
    "Referer": "https://www.leboncoin.fr/",
}


def _api_location(filters: SearchFilters) -> Optional[dict]:
    """Build the finder-API `location` object, or None if we can't map it.

    Returning None tells the caller to fall back to the HTML path (the API
    needs either a geo `area` or a city+zipcode pair; a bare city name or a
    department is not reliably accepted)."""
    if filters.near:
        n = filters.near
        r = int(n.radius_m)
        # Same A+B≈R semantics as the HTML token: split the radius so the
        # effective circle matches the requested radius_m.
        b = max(r // 2, 1)
        a = max(r - b, 1)
        return {"area": {"lat": n.lat, "lng": n.lng, "default_radius": a, "radius": b}}
    if filters.city and filters.zipcode:
        return {"locations": [{
            "locationType": "city",
            "city": filters.city,
            "zipcode": filters.zipcode,
        }]}
    return None


def _build_api_body(
    query: Optional[str], filters: SearchFilters, offset: int, limit: int,
) -> Optional[str]:
    """Serialize a finder-API request body, or None if filters can't map."""
    location = _api_location(filters)
    if location is None:
        return None

    cat = _CATEGORY_BY_KIND_AND_TYPE.get(
        (filters.kind or "", filters.property_type or ""), "9"
    )
    enums: dict[str, list[str]] = {"ad_type": ["offer"]}
    if filters.property_type and filters.property_type in _API_REAL_ESTATE_TYPE:
        enums["real_estate_type"] = [_API_REAL_ESTATE_TYPE[filters.property_type]]
    if filters.seller_kind == "private":
        enums["owner_type"] = ["private"]
    elif filters.seller_kind == "pro":
        enums["owner_type"] = ["pro"]

    def _range(lo, hi):
        d = {}
        if lo is not None: d["min"] = int(lo)
        if hi is not None: d["max"] = int(hi)
        return d or None

    ranges: dict[str, dict] = {}
    if (rng := _range(filters.price_min, filters.price_max)): ranges["price"] = rng
    if (rng := _range(filters.surface_min, filters.surface_max)): ranges["square"] = rng
    if (rng := _range(filters.rooms_min, filters.rooms_max)): ranges["rooms"] = rng
    if (rng := _range(filters.bedrooms_min, filters.bedrooms_max)): ranges["bedrooms"] = rng

    # Vehicle ranges + enums (kind="car"). Brand/model enums use uppercase
    # underscore-joined strings, same shape as the LBC URL params.
    if filters.kind == "car":
        if (rng := _range(filters.mileage_min, filters.mileage_max)): ranges["mileage"] = rng
        if (rng := _range(filters.year_min, filters.year_max)): ranges["regdate"] = rng
        if filters.brand:
            enums["u_car_brand"] = [filters.brand.upper().replace(" ", "_")]
        if filters.model:
            enums["u_car_model"] = [_car_model_token(filters)]
        if filters.fuel:
            code = _URL_FUEL.get(filters.fuel.lower())
            if code:
                enums["fuel"] = [code]
        if filters.gearbox:
            code = _URL_GEARBOX.get(filters.gearbox.lower())
            if code:
                enums["gearbox"] = [code]
        if filters.vehicle_type:
            enums["vehicle_type"] = [filters.vehicle_type.lower()]

    filt: dict[str, Any] = {
        "category": {"id": cat},
        "enums": enums,
        "location": location,
        "keywords": {"text": query} if query else {},
    }
    if ranges:
        filt["ranges"] = ranges

    body = {
        "filters": filt,
        "limit": min(limit, _API_PAGE_SIZE),
        "limit_alu": 3,
        "offset": offset,
        "sort_by": "time",
        "sort_order": "desc",
    }
    return json.dumps(body)


# ---------- adapter ----------

class LeboncoinAdapter(ScrapeAdapter):
    id = "leboncoin"
    description = "Leboncoin.fr — French classifieds across 80+ categories"
    domains = ("leboncoin.fr",)

    async def search(
        self,
        query: Optional[str] = None,
        filters: Optional[dict] = None,
        page: int = 1,
        limit: int = 20,
        backend: str = "auto",
    ) -> SearchResult:
        sf = SearchFilters(**(filters or {}))
        # `near` maps to leboncoin's native circular-radius `locations` token
        # ("<label>__<lat>_<lng>_<radius_m>"), so the upstream search honours
        # the full radius instead of collapsing to a single commune. The label
        # is cosmetic; reverse-geocode the point to fill it with a real city
        # name when the caller didn't supply one.
        if sf.near and not sf.near.label and not sf.city:
            from ..geo import reverse_geocode
            addr = await reverse_geocode(sf.near.lat, sf.near.lng)
            if addr and addr.get("city"):
                sf = sf.model_copy(update={
                    "near": sf.near.model_copy(update={"label": addr["city"]}),
                })
        return await self._search_with(
            query=query, filters=sf, start_page=page, limit=limit, backend=backend,
        )

    async def _search_with(
        self,
        query: Optional[str],
        filters: SearchFilters,
        start_page: int,
        limit: int,
        backend: str = "auto",
        max_pages: int = 5,
    ) -> SearchResult:
        """Loop pages until `limit` matching listings, or `max_pages` exhausted."""
        kept: list[Listing] = []
        seen_ids: set[str] = set()
        total: Optional[int] = None
        page = start_page

        # Filters applied URL-side AND post-fetch are: price_min/max,
        # surface_min/max, rooms_min/max. We re-check them in matches()
        # to defend against LBC URL ambiguities. Filters applied only
        # post-fetch (because URL coverage is unreliable): bedrooms,
        # dpe, ges, features (advanced), seller_kind.
        #
        # `near` is delegated to leboncoin's native radius token (see
        # `_build_url`), so the upstream result set is already constrained
        # to the circle. Re-running the haversine check here would trim the
        # commune-edge listings LBC legitimately includes, so we drop `near`
        # from the post-fetch matcher.
        match_filters = filters.model_copy(update={"near": None}) if filters.near else filters

        # leboncoin's JSON finder API (~70 KB/page) is far lighter than the SSR
        # HTML (~370 KB/page), so we prefer it for both the explicit `unlocker`
        # backend and `auto`. It requires Web Unlocker (residential refuses
        # POST) and filters that map to an API location (geo area or
        # city+zipcode). If the API path hard-fails, we degrade to the HTML
        # path: `unlocker` → HTML-via-unlocker, `auto` → unlocker → proxy →
        # browser chain.
        norm = normalize_backend(backend)
        use_api = (
            norm in ("unlocker", "auto")
            and brd.is_enabled()
            and _build_api_body(query, filters, 0, limit) is not None
        )
        html_backend = "unlocker" if norm == "unlocker" else norm  # for fallback

        # `u_car_model` has to spell the model exactly as leboncoin does (see
        # `_car_model_token`), which no caller can be expected to know. When it
        # matches nothing, retry the page without the param — `match_filters`
        # still keeps only the model that was asked for, so a wrong spelling
        # costs bandwidth rather than the entire result set. Once only: a
        # genuinely empty search must still be allowed to be empty.
        url_filters = filters
        may_drop_model = bool(filters.model)

        while len(kept) < limit and page < start_page + max_pages:
            if use_api:
                try:
                    offset = (page - 1) * _API_PAGE_SIZE
                    ads, page_total = await self._fetch_api(query, url_filters, offset, limit)
                except brd.BRDRobotsError as e:
                    # Intermittent: the zone honours leboncoin's robots.txt,
                    # which disallows /finder/. Retried inside brd already, so
                    # take the HTML path for this search — but keep trying the
                    # API on the next one, it is ~5x lighter when it lands.
                    _log.warning(
                        "leboncoin JSON API refused by robots policy (%s) — "
                        "HTML fallback for this search", e
                    )
                    use_api = False
                    continue  # re-fetch this page via the HTML path
                except Exception as e:
                    _log.warning(
                        "leboncoin JSON API failed (%s) — falling back to HTML", e
                    )
                    use_api = False
                    continue  # re-fetch this page via the HTML path
            else:
                url = _build_url(query, url_filters, page)
                ads, page_total = await self._fetch_page(url, backend=html_backend)
            if page_total is not None:
                total = page_total
            if not ads and may_drop_model:
                may_drop_model = False
                _log.warning(
                    "leboncoin matched nothing for u_car_model=%s — retrying "
                    "without it, %r is enforced post-fetch",
                    _car_model_token(filters), filters.model,
                )
                url_filters = filters.model_copy(update={"model": None})
                total = None       # the empty attempt's 0 must not stand as the total
                continue
            if not ads:
                break

            for ad in ads:
                l = listing_from_ad(ad)
                if l is None or l.id in seen_ids:
                    continue
                seen_ids.add(l.id)
                if not matches(l, match_filters):
                    continue
                kept.append(l)
                if len(kept) >= limit:
                    break

            page += 1

        return SearchResult(
            site=self.id,
            query={"text": query, "filters": filters.model_dump(exclude_none=True), "page": start_page},
            total=total,
            page=start_page,
            listings=kept[:limit],
        )

    async def _fetch_api(
        self, query: Optional[str], filters: SearchFilters, offset: int, limit: int,
    ) -> tuple[list[dict], Optional[int]]:
        """Fetch one page from leboncoin's JSON finder API via Web Unlocker."""
        body = _build_api_body(query, filters, offset, limit)
        if body is None:
            return [], None
        raw = await brd.fetch_post_json(API_SEARCH_URL, body, _API_HEADERS)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return [], None
        ads = data.get("ads") or []
        total = data.get("total")
        return ads, (total if isinstance(total, int) else None)

    async def _fetch_page(
        self, url: str, backend: str = "auto",
    ) -> tuple[list[dict], Optional[int]]:
        """Fetch one search page using the requested backend.

        backend (aliases normalized via backends.normalize_backend):
          - "proxy"    → residential rotating proxy + Chrome headers (fastest
                         on-demand path: ~1.5s/page, ~$0.015/page residential).
                         Aliases: "residential", "resi".
          - "unlocker" → Web Unlocker. For leboncoin this POSTs the JSON
                         finder API (~70 KB/page vs ~370 KB HTML) when the
                         filters map to a geo area or city+zipcode, falling
                         back to HTML otherwise. Server-side anti-bot;
                         ~5-30s/page, $0.0015/req; ValueError if no token.
                         Aliases: "web", "brd" (legacy).
          - "browser"  → local patchright (no BD spend; slow cold-start, needs DISPLAY)
          - "auto"     → unlocker → proxy → browser, in order, on hard failure only

        Bulk indexers should pin "unlocker", not "proxy". Measured per page of
        40 ads: proxy 410 KB × $8.40/GB = $0.0033, unlocker a flat $0.0015 —
        the unlocker is 2.2x cheaper *and* lands ~100% of the time, against 13%
        for the residential pool once DataDome has it (72 of 83 pages came back
        403 on a July 2026 sweep, and every failure then escalates to the
        unlocker anyway, so the proxy attempt is pure added latency).
        """
        backend = normalize_backend(backend)
        brd_ready = brd.is_enabled()
        proxy_ready = self._proxy_ready()

        if backend == "proxy":
            if not proxy_ready:
                raise ValueError(
                    "backend='proxy' requires BRD_CUSTOMER + BRD_RESIDENTIAL_ZONE + "
                    "BRD_RESIDENTIAL_PASSWORD in .env"
                )
            return await self._fetch_page_proxy(url)

        if backend == "unlocker":
            if not brd_ready:
                raise ValueError("backend='unlocker' requested but BRD_TOKEN is not configured")
            return await self._fetch_page_brd(url)

        if backend == "browser":
            return await self._fetch_page_browser(url)

        # auto: Web Unlocker first. The residential pool is DataDome-blocked
        # most of the time (403 + geo.captcha-delivery.com page, 72/83 pages
        # in July 2026, 2/2 probes on 10/10/2026), and an exhausted proxy
        # returns an empty page that reads like "no results". The unlocker
        # solves the challenge server-side and is cheaper per page anyway.
        # Proxy stays as a fallback, browser is last resort.
        chain: list[str] = []
        if brd_ready:   chain.append("unlocker")
        if proxy_ready: chain.append("proxy")
        chain.append("browser")

        last_ads: list[dict] = []
        last_total: Optional[int] = None
        for be in chain:
            try:
                ads, total = await self._dispatch_fetch(be, url)
                if ads or (total is not None and total > 0):
                    _log.info("backend=%s ok url=%s ads=%d total=%s", be, url, len(ads), total)
                    return ads, total
                last_ads, last_total = ads, total
                _log.info("backend=%s empty url=%s — fallback", be, url)
            except Exception as e:
                _log.warning("backend=%s err url=%s %s — fallback", be, url, e)
                continue
        return last_ads, last_total

    @staticmethod
    def _proxy_ready() -> bool:
        from .. import brd_secrets
        return brd_secrets.proxy_ready("residential")

    async def _dispatch_fetch(
        self, backend: str, url: str,
    ) -> tuple[list[dict], Optional[int]]:
        if backend == "proxy":
            return await self._fetch_page_proxy(url)
        if backend == "unlocker":
            return await self._fetch_page_brd(url)
        return await self._fetch_page_browser(url)

    # Navigation headers DataDome expects on a document request. User-Agent,
    # Sec-Ch-Ua and Accept-Encoding are deliberately absent: `ProxyClient`
    # impersonates a real Chrome (TLS + HTTP/2 + header set), and a hand-written
    # UA that disagrees with the handshake is worse than no UA at all. Set
    # BRD_IMPERSONATE to change which Chrome.
    _BROWSER_HEADERS = {
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }

    # A DataDome 403 is a property of the exit IP, not of the request: the
    # same URL on a fresh residential IP usually lands. The block page is
    # ~1 KB against ~410 KB for a real one, so a retry costs 0.3% of a page —
    # far cheaper than escalating to Web Unlocker, which is 20-130 s.
    # Measured over 20 alternating pages: 1 try ≈ 30-70% depending on how hard
    # the zone has been worked, 3 tries ≈ 1-(1-p)³.
    PROXY_ATTEMPTS = int(os.getenv("LBC_PROXY_ATTEMPTS", "3"))

    async def _fetch_page_proxy(self, url: str) -> tuple[list[dict], Optional[int]]:
        """Fetch via BD residential proxy, retrying on a fresh exit IP.

        Each `ProxyClient` picks a new sticky-session token, so every attempt
        leaves from a different IP. Returns empty on exhaustion, which is what
        makes the `auto` chain escalate to Web Unlocker.
        """
        from ..proxy_client import ProxyClient, ProxyConfig
        cfg = ProxyConfig.from_env("residential")
        for attempt in range(1, self.PROXY_ATTEMPTS + 1):
            async with ProxyClient(cfg, timeout=30.0) as cli:
                r = await cli.get(url, headers=self._BROWSER_HEADERS)
            _log.info("proxy fetch try=%d/%d status=%s size=%d url=%s",
                      attempt, self.PROXY_ATTEMPTS, r.status_code, len(r.content), url)
            if r.status_code == 200:
                data = _extract_next_data_from_html(r.text)
                if data:
                    break
            if attempt < self.PROXY_ATTEMPTS:
                # Immediate retries land on the same DataDome decision; a short
                # jittered gap is enough for the pool to hand out a cold IP.
                await asyncio.sleep(random.uniform(0.8, 2.0))
        else:
            return [], None
        ads = _walk_for_ads(data)
        total: Optional[int] = None
        for node in _walk(data):
            if isinstance(node, dict):
                t = node.get("total")
                if isinstance(t, int) and t > 0 and total is None:
                    total = t
        return ads, total

    # leboncoin is one of the slow ones for Web Unlocker: it has to solve a
    # GeeTest challenge server-side. Measured on search pages: 16 s, 65 s,
    # 133 s. brd's 45 s default turned most of those into ReadTimeout, i.e. we
    # paid the wait and threw the answer away.
    UNLOCKER_TIMEOUT = float(os.getenv("LBC_UNLOCKER_TIMEOUT", "150"))

    async def _fetch_page_brd(self, url: str) -> tuple[list[dict], Optional[int]]:
        """Fetch via BrightData Web Unlocker — no local browser needed."""
        html = await brd.fetch_html(url, timeout=self.UNLOCKER_TIMEOUT)
        data = _extract_next_data_from_html(html)
        if not data:
            return [], None
        ads = _walk_for_ads(data)
        total: Optional[int] = None
        for node in _walk(data):
            if isinstance(node, dict):
                t = node.get("total")
                if isinstance(t, int) and t > 0 and total is None:
                    total = t
        return ads, total

    async def _fetch_page_browser(self, url: str) -> tuple[list[dict], Optional[int]]:
        captured: list[dict] = []
        async with get_pool().page() as p:
            async def on_response(resp):
                try:
                    if SEARCH_API_FRAGMENT in resp.url and resp.status == 200:
                        body = await resp.json()
                        if isinstance(body, dict):
                            captured.append(body)
                except Exception:
                    pass

            p.on("response", on_response)
            await p.goto(url, wait_until="domcontentloaded", timeout=30000)
            await human_pause(400, 1200)
            try:
                await human_move(p)
                await human_scroll(p, steps=3)
            except Exception:
                pass
            try:
                await p.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            ads = await self._extract_next_data_ads(p)

        total: Optional[int] = None
        for body in captured:
            t = body.get("total")
            if isinstance(t, int):
                total = t
            if not ads:
                xhr_ads = body.get("ads")
                if isinstance(xhr_ads, list):
                    ads = xhr_ads
        return ads, total

    async def get_detail(self, url: str, backend: str = "auto") -> Listing:
        backend = normalize_backend(backend)
        brd_ready = brd.is_enabled()

        if backend == "unlocker":
            if not brd_ready:
                raise ValueError("backend='unlocker' requested but BRD_TOKEN is not configured")
            return await self._get_detail_brd(url)

        if backend == "browser":
            return await self._get_detail_browser(url)

        # auto: try preferred backend, fall back on parse failure.
        primary, secondary = ("unlocker", "browser") if brd_ready else ("browser", "unlocker")
        try:
            return await self._dispatch_detail(primary, url)
        except Exception as e:
            primary_err = e
        if secondary == "unlocker" and not brd_ready:
            raise primary_err
        try:
            return await self._dispatch_detail(secondary, url)
        except Exception:
            # Surface the primary backend's error: the fallback failing too
            # is expected noise, and chaining it buries the useful traceback.
            raise primary_err from None

    async def _dispatch_detail(self, backend: str, url: str) -> Listing:
        if backend == "unlocker":
            return await self._get_detail_brd(url)
        return await self._get_detail_browser(url)

    async def _get_detail_brd(self, url: str) -> Listing:
        html = await brd.fetch_html(url)
        data = _extract_next_data_from_html(html)
        ad: Optional[dict] = None
        if data:
            for node in _walk(data):
                if isinstance(node, dict) and "list_id" in node and ("subject" in node or "body" in node):
                    if ad is None or len(node) > len(ad):
                        ad = node
        listing = listing_from_ad(ad or {})
        if not listing:
            raise ValueError(f"could not extract listing from {url}")
        return listing

    async def _get_detail_browser(self, url: str) -> Listing:
        async with get_pool().page() as p:
            await p.goto(url, wait_until="domcontentloaded", timeout=30000)
            await human_pause(500, 1400)
            try:
                await human_move(p)
                await human_scroll(p, steps=2)
            except Exception:
                pass
            try:
                await p.wait_for_load_state("networkidle", timeout=6000)
            except Exception:
                pass
            ad = await self._extract_detail_ad(p)
        listing = listing_from_ad(ad or {})
        if not listing:
            raise ValueError(f"could not extract listing from {url}")
        return listing

    async def _extract_next_data_ads(self, page) -> list[dict]:
        try:
            raw = await page.evaluate(
                "() => document.getElementById('__NEXT_DATA__')?.textContent || ''"
            )
            if not raw:
                return []
            data = json.loads(raw)
            return _walk_for_ads(data)
        except Exception:
            return []

    async def _extract_detail_ad(self, page) -> Optional[dict]:
        try:
            raw = await page.evaluate(
                "() => document.getElementById('__NEXT_DATA__')?.textContent || ''"
            )
            if not raw:
                return None
            data = json.loads(raw)
            best: Optional[dict] = None
            for node in _walk(data):
                if isinstance(node, dict) and "list_id" in node and ("subject" in node or "body" in node):
                    if best is None or len(node) > len(best):
                        best = node
            return best
        except Exception:
            return None


def _walk(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _walk_for_ads(obj: Any) -> list[dict]:
    out: list[dict] = []
    for node in _walk(obj):
        if isinstance(node, dict):
            ads = node.get("ads")
            if isinstance(ads, list) and ads and isinstance(ads[0], dict) and "list_id" in ads[0]:
                out.extend(ads)
    return out


registry.register(LeboncoinAdapter())
