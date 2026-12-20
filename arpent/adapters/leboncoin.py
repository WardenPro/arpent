"""Leboncoin adapter.

Strategy: drive a real browser via patchright, navigate to the search /
listing URLs, and read the SSR __NEXT_DATA__ blob (it always contains
the full ad payloads at `props.pageProps.searchData.ads`). The runtime
/finder/search XHR may return aggregate counts only, so we don't rely
on it for listings.

Defensive parsing: missing fields -> None, and so are fields of another
type than the one read there (an ad is third-party input). The adapter
accepts the neutral `SearchFilters` schema; criteria the LBC URL doesn't
expose cleanly are applied client-side (post-fetch) for accuracy.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Optional
from urllib.parse import urlencode

from .. import brd, budget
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
    # ValueError: JSONDecodeError, or a number past 4 300 digits; RecursionError:
    # arrays or objects nested too deep for the decoder.
    except (ValueError, RecursionError):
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
# A field whose value has another type than the one read there reads as absent:
# the rest of the ad is still read.

def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _coordinate(value: Any) -> Optional[float]:
    """A finite number, else None: text, a bool, NaN, an int past float range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _first_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except OverflowError:  # an int past float range
            return None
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
    currency = _text(ad.get("price_currency")) or "EUR"
    # No ad costs a negative, NaN or infinite amount ("nan", "1e400" parse as floats).
    if amount is None or not math.isfinite(amount) or amount < 0:
        return None
    return Money(amount=amount, currency=currency)


def _location(ad: dict | None) -> Optional[Location]:
    if not ad:
        return None
    loc = ad.get("location")
    if not isinstance(loc, dict):
        return None
    location = Location(
        city=_text(loc.get("city_label")) or _text(loc.get("city")),
        zipcode=_text(loc.get("zipcode")),
        region=_text(loc.get("region_name")),
        country=_text(loc.get("country_id")),
        lat=_coordinate(loc.get("lat")),
        lng=_coordinate(loc.get("lng")),
    )
    return location if location != Location() else None  # nothing read: as if absent


def _texts(value: Any) -> list[str]:
    """The text items of a list; nothing for anything else."""
    return [u for u in value if isinstance(u, str)] if isinstance(value, list) else []


def _images(ad: dict | None) -> list[str]:
    if not ad:
        return []
    imgs = ad.get("images")
    if not isinstance(imgs, dict):
        return _texts(imgs)
    urls = _texts(imgs.get("urls_large")) or _texts(imgs.get("urls"))
    thumb = _text(imgs.get("thumb_url"))
    return urls or ([thumb] if thumb is not None else [])


def _seller(ad: dict | None) -> Optional[Seller]:
    if not ad:
        return None
    owner = ad.get("owner")
    if not isinstance(owner, dict):
        return None
    seller = Seller(name=_text(owner.get("name")), kind=_text(owner.get("type")))
    return seller if seller != Seller() else None  # nothing read: as if absent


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
    cat = _text(ad.get("category_name"))
    if cat:
        return cat
    sub = ad.get("category")
    if isinstance(sub, dict):
        return _text(sub.get("name"))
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
        title=_text(ad.get("subject")) or _text(ad.get("title")) or "",
        price=_money(ad),
        description=_text(ad.get("body")),
        category=_category(ad),
        images=_images(ad),
        location=_location(ad),
        seller=_seller(ad),
        posted_at=_text(ad.get("first_publication_date")) or _text(ad.get("publication_date")),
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
        radius = int(n.radius_m)
        b = max(radius // 2, 1)
        a = max(radius - b, 1)   # a + b == radius (within 1 of the requested radius)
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
    query: Optional[str], filters: SearchFilters, offset: int,
) -> Optional[str]:
    """Serialize a finder-API request body, or None if filters can't map.

    Always a full page of `_API_PAGE_SIZE` ads, whatever the caller's `limit`:
    the unlocker bills the request, not the ad, so a 20-ad page costs what a
    35-ad page costs. And `offset` advances by `_API_PAGE_SIZE` per page, so a
    shorter page would leave the ads between its end and the next offset
    unread — never fetched, never stored."""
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
        "limit": _API_PAGE_SIZE,
        "limit_alu": 3,
        "offset": offset,
        "sort_by": "time",
        "sort_order": "desc",
    }
    return json.dumps(body)


# ---------- adapter ----------

# Backends a caller can pin. Anything else means `auto`, as it always has.
_PINNED = ("proxy", "unlocker", "browser")

PageAnswer = tuple[list[dict], Optional[int]]


def _chain_name(backend: str) -> str:
    """Canonical backend name, with anything unrecognised read as `auto`."""
    name = normalize_backend(backend)
    return name if name in _PINNED else "auto"


class FetchError(RuntimeError):
    """Every tier of a fetch raised, so nothing answered at all.

    A miss that some tier did answer is not this error: it comes back as an
    empty page, which the caller counts as a gap.
    """


# One SSR search page holds 40 ads. Only used to place a page inside the announced
# count (see `_is_hit`); the JSON route pages by `_API_PAGE_SIZE`.
_HTML_PAGE_SIZE = 40


def _is_hit(ads: list[dict], total: Optional[int], first_index: int) -> bool:
    """Whether one tier's answer for a page ends the chain.

    `first_index` is where the page starts in the result set. Ads end the chain.
    So does a count of zero: "no match" is a real answer, and sending it on would
    pay the proxy and the browser for the same empty result. So does a page that
    starts past the announced count: leboncoin has nothing there. Everything else
    is a miss: no ads and no count (a block page, an interstitial, a garbled
    body), or no ads on a page that starts inside the announced count, where ads
    were due. That last case needs no caller flag: the count says so.
    """
    if ads:
        return True
    if total is None:
        return False
    return total == 0 or first_index >= total


def _next_data_total(data: Any) -> Optional[int]:
    """leboncoin's count for the search in an SSR payload, or None if it has none.

    Zero is kept: it is leboncoin saying there is no match. The old `> 0` filter
    turned it into None, which read as a miss. A positive count wins over a zero
    found earlier in the payload, so a stray facet cannot hide the real count.
    """
    counts = [
        node["total"] for node in _walk(data)
        if isinstance(node, dict) and isinstance(node.get("total"), int)
    ]
    if not counts:
        return None
    positive = [c for c in counts if c > 0]
    return positive[0] if positive else 0


async def _run_tiers(
    tiers: list[tuple[str, Callable[[], Awaitable[Any]]]],
    *,
    accept: Callable[[Any], bool],
) -> tuple[Any, str]:
    """Run `tiers` in order until one answer is accepted.

    Returns `(answer, tier_name)`. When no answer is accepted, the last one comes
    back under the name `miss`, so the caller can count the gap. A tier that
    raises is a miss too, unless it is the only tier: a pinned backend fails
    loudly. `BudgetExceeded` always propagates, so a spent ceiling stops the
    fetch instead of sending it to a free tier. When every tier raised, nothing
    answered and `FetchError` says why.
    """
    last: Any = None
    answered = False
    errors: list[str] = []
    for name, fetch in tiers:
        try:
            answer = await fetch()
        except budget.BudgetExceeded:
            raise
        except Exception as e:
            if len(tiers) == 1:
                raise
            errors.append(f"{name}: {type(e).__name__}: {e}")
            _log.warning("backend=%s err — fallback: %s", name, e)
            continue
        answered = True
        if accept(answer):
            _log.info("backend=%s served the page", name)
            return answer, name
        last = answer
        _log.info("backend=%s miss — fallback", name)
    if not answered:
        raise FetchError("no tier answered: " + "; ".join(errors))
    return last, "miss"


def _detail_ad_from_data(data: Any) -> Optional[dict]:
    """The ad node of a detail page's `__NEXT_DATA__`: the richest one with a list_id."""
    best: Optional[dict] = None
    for node in _walk(data):
        if isinstance(node, dict) and "list_id" in node and ("subject" in node or "body" in node):
            if best is None or len(node) > len(best):
                best = node
    return best


def _detail_listing(data: Any, url: str) -> Listing:
    listing = listing_from_ad(_detail_ad_from_data(data) or {})
    if not listing:
        raise ValueError(f"could not extract listing from {url}")
    return listing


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
        *,
        served: Optional[list[str]] = None,
    ) -> SearchResult:
        """Loop pages until `limit` matching listings, or `max_pages` exhausted.

        Every ad of every page fetched is parsed, even past `limit` and even
        when the filters reject it: the page is paid for whole. The ones not
        returned go to `SearchResult.also_read`, for the store.

        `served`, when given, gets one entry per page: the tier that answered
        (`unlocker`, `proxy`, `browser`) or `miss`. The JSON route is asked once
        per search: once it has failed or missed, the rest of the search goes to
        the HTML page of the unlocker without asking it again.
        """
        kept: list[Listing] = []
        others: list[Listing] = []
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
        # HTML (~370 KB/page), so the unlocker tier asks it first. It needs
        # filters that map to an API location (geo area or city+zipcode).
        norm = normalize_backend(backend)
        use_api = (
            norm in ("unlocker", "auto")
            and brd.is_enabled()
            and _build_api_body(query, filters, 0) is not None
        )

        # `u_car_model` has to spell the model exactly as leboncoin does (see
        # `_car_model_token`), which no caller can be expected to know. When it
        # matches nothing, retry the page without the param — `match_filters`
        # still keeps only the model that was asked for, so a wrong spelling
        # costs bandwidth rather than the entire result set. Once only: a
        # genuinely empty search must still be allowed to be empty.
        url_filters = filters
        may_drop_model = bool(filters.model)
        json_ok = [use_api]  # one flag for the whole search, see `_unlocker_page`

        while len(kept) < limit and page < start_page + max_pages:
            url = _build_url(query, url_filters, page)
            json_call = None
            if json_ok[0]:
                json_call = partial(self._fetch_api, query, url_filters,
                                    (page - 1) * _API_PAGE_SIZE)
            ads, page_total = await self._fetch_page(
                url, backend=norm, page=page, json_call=json_call,
                json_ok=json_ok, served=served,
            )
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
                if len(kept) < limit and matches(l, match_filters):
                    kept.append(l)
                else:
                    others.append(l)

            page += 1

        return SearchResult(
            site=self.id,
            query={"text": query, "filters": filters.model_dump(exclude_none=True), "page": start_page},
            total=total,
            scanned=len(seen_ids),
            page=start_page,
            listings=kept,
            also_read=others,
        )

    async def _fetch_api(
        self, query: Optional[str], filters: SearchFilters, offset: int,
    ) -> tuple[list[dict], Optional[int]]:
        """Fetch one page from leboncoin's JSON finder API via Web Unlocker."""
        body = _build_api_body(query, filters, offset)
        if body is None:
            return [], None
        # brd's default timeout, on purpose: brd retries a timed-out POST up to
        # eight times, so the HTML route's 150 s would become a 20 minute wait.
        raw = await brd.fetch_post_json(API_SEARCH_URL, body, _API_HEADERS)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return [], None
        ads = data.get("ads") or []
        total = data.get("total")
        return ads, (total if isinstance(total, int) else None)

    async def _fetch_page(
        self,
        url: str,
        backend: str = "auto",
        *,
        page: int = 1,
        json_call: Optional[Callable[[], Awaitable[PageAnswer]]] = None,
        json_ok: Optional[list[bool]] = None,
        served: Optional[list[str]] = None,
    ) -> PageAnswer:
        """Fetch one search page through the tiers `backend` allows.

        `auto` walks unlocker → proxy → browser. Each tier is reached only on a
        miss of the one before (`_is_hit`): an error, a timeout, a block page, or
        an empty page inside the count leboncoin announced. A page leboncoin
        reports as zero results is an answer. A pinned backend is a single tier:
        its errors surface and it never escalates.

        `page` (1-indexed) places the page inside the count. `json_call` is the
        unlocker's JSON route for this page; `json_ok[0]` turns False once that
        route has failed, so the rest of the search does not ask it again. `served`
        gets the tier that answered, or `miss`.

        Why the unlocker leads: it is a flat $0.0015 per page that lands, and it
        solves DataDome server-side. A page costs 410 KB × $8.40/GB = $0.0033 on
        the residential proxy, and that pool refuses most of its exits (72 of 83
        pages in July 2026).
        """
        backend = _chain_name(backend)
        brd_ready = brd.is_enabled()
        proxy_ready = self._proxy_ready()
        if json_ok is None:
            json_ok = [json_call is not None]
        first_index = (page - 1) * _HTML_PAGE_SIZE

        if backend == "proxy" and not proxy_ready:
            raise ValueError(
                "backend='proxy' requires BRD_CUSTOMER + BRD_RESIDENTIAL_ZONE + "
                "BRD_RESIDENTIAL_PASSWORD in .env"
            )
        if backend == "unlocker" and not brd_ready:
            raise ValueError("backend='unlocker' requested but BRD_TOKEN is not configured")

        tiers: list[tuple[str, Callable[[], Awaitable[PageAnswer]]]] = []
        if backend in ("auto", "unlocker") and brd_ready:
            tiers.append(("unlocker", partial(
                self._unlocker_page, url, page, json_call, json_ok,
            )))
        if backend in ("auto", "proxy") and proxy_ready:
            tiers.append(("proxy", partial(self._fetch_page_proxy, url)))
        if backend in ("auto", "browser"):
            tiers.append(("browser", partial(self._fetch_page_browser, url)))

        (ads, total), tier = await _run_tiers(
            tiers, accept=lambda answer: _is_hit(answer[0], answer[1], first_index),
        )
        if served is not None:
            served.append(tier)
        return ads, total

    async def _unlocker_page(
        self,
        url: str,
        page: int,
        json_call: Optional[Callable[[], Awaitable[PageAnswer]]],
        json_ok: list[bool],
    ) -> PageAnswer:
        """The unlocker tier: its JSON route, then the HTML page of the same search.

        Both routes are Web Unlocker requests at the same flat price, and the
        proxy is not. So a JSON route that fails, or answers an empty page inside
        the count, is answered by the HTML page here, before the tier is left. A
        robots refusal is the same case: the zone honours leboncoin's robots.txt,
        which disallows /finder/, while the HTML page is allowed. Once the JSON
        route has failed, `json_ok[0]` is False and the rest of the search skips
        it, so each page does not wait for it again.
        """
        if json_call is not None:
            try:
                ads, total = await json_call()
                if _is_hit(ads, total, (page - 1) * _API_PAGE_SIZE):
                    return ads, total
                _log.info("leboncoin JSON API gave a miss (no ads, no count inside the "
                          "total) — HTML page of the same unlocker instead")
            except budget.BudgetExceeded:
                raise
            except Exception as e:
                _log.warning("leboncoin JSON API failed (%s) — HTML page of the same "
                             "unlocker instead", e)
            json_ok[0] = False
        return await self._fetch_page_brd(url)

    @staticmethod
    def _proxy_ready() -> bool:
        from .. import brd_secrets
        return brd_secrets.proxy_ready("residential")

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
    PROXY_ATTEMPTS = int(os.getenv("ARPENT_PROXY_ATTEMPTS", "3"))

    async def _proxy_next_data(self, url: str) -> Optional[dict]:
        """GET `url` through the residential proxy, retrying on a fresh exit IP.

        Each `ProxyClient` picks a new sticky-session token, so every attempt
        leaves from a different IP. Returns the parsed `__NEXT_DATA__`, or None
        once every attempt was refused (a DataDome 403, or a page without data).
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
                    return data
            if attempt < self.PROXY_ATTEMPTS:
                # Immediate retries land on the same DataDome decision; a short
                # jittered gap is enough for the pool to hand out a cold IP.
                await asyncio.sleep(random.uniform(0.8, 2.0))
        return None

    async def _fetch_page_proxy(self, url: str) -> PageAnswer:
        """Search page via the residential proxy; `([], None)` once every try is refused."""
        data = await self._proxy_next_data(url)
        if data is None:
            return [], None
        return _walk_for_ads(data), _next_data_total(data)

    # leboncoin is one of the slow ones for Web Unlocker: it has to solve a
    # GeeTest challenge server-side. Measured on search pages: 16 s, 65 s,
    # 133 s. brd's 45 s default turned most of those into ReadTimeout, i.e. we
    # paid the wait and threw the answer away.
    UNLOCKER_TIMEOUT = float(os.getenv("ARPENT_UNLOCKER_TIMEOUT", "150"))

    async def _fetch_page_brd(self, url: str) -> PageAnswer:
        """Search page via the Web Unlocker HTML route; `([], None)` without a search payload."""
        html = await brd.fetch_html(url, timeout=self.UNLOCKER_TIMEOUT)
        data = _extract_next_data_from_html(html)
        if not data:
            return [], None
        return _walk_for_ads(data), _next_data_total(data)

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
        """One listing page, through the same tiers and miss rule as `search`.

        A tier that raises (no listing in the page, a timeout, a block) is a miss,
        so `auto` escalates. The last error surfaces only when no tier answered.
        """
        backend = _chain_name(backend)
        brd_ready = brd.is_enabled()
        proxy_ready = self._proxy_ready()

        if backend == "unlocker" and not brd_ready:
            raise ValueError("backend='unlocker' requested but BRD_TOKEN is not configured")
        if backend == "proxy" and not proxy_ready:
            raise ValueError(
                "backend='proxy' requires BRD_CUSTOMER + BRD_RESIDENTIAL_ZONE + "
                "BRD_RESIDENTIAL_PASSWORD in .env"
            )

        tiers: list[tuple[str, Callable[[], Awaitable[Any]]]] = []
        if backend in ("auto", "unlocker") and brd_ready:
            tiers.append(("unlocker", partial(self._get_detail_brd, url)))
        if backend in ("auto", "proxy") and proxy_ready:
            tiers.append(("proxy", partial(self._get_detail_proxy, url)))
        if backend in ("auto", "browser"):
            tiers.append(("browser", partial(self._get_detail_browser, url)))
        listing, _ = await _run_tiers(tiers, accept=lambda _: True)
        return listing

    async def _get_detail_brd(self, url: str) -> Listing:
        html = await brd.fetch_html(url)
        return _detail_listing(_extract_next_data_from_html(html), url)

    async def _get_detail_proxy(self, url: str) -> Listing:
        return _detail_listing(await self._proxy_next_data(url), url)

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
            return _detail_ad_from_data(json.loads(raw))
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
