"""Geocoding + POI search via free OpenStreetMap APIs.

- **Nominatim** for place name → coordinates.
- **Overpass** for POI search ("école primaire", "gare", ...).

Both are public, no API key. Usage policies require a descriptive
User-Agent and modest request rate (≤1 req/s). We respect that with a
small async rate limiter.
"""
from __future__ import annotations

import asyncio
import math
import os
import time
from typing import Optional

import httpx
from pydantic import BaseModel

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
# overpass-api.de is the busiest instance and regularly answers 504/429 under
# load. Fall through to the community mirrors instead of failing the tool.
OVERPASS_URL = os.getenv("OVERPASS_URL", "https://overpass-api.de/api/interpreter")
OVERPASS_MIRRORS = [
    OVERPASS_URL,
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.osm.ch/api/interpreter",
]
DEFAULT_UA = "mcp-scraper/0.1 (contact: local-dev)"


class GeoPoint(BaseModel):
    lat: float
    lng: float
    display_name: Optional[str] = None
    bbox: Optional[list[float]] = None  # [south, north, west, east]
    type: Optional[str] = None  # "city" / "town" / "village" / ...


class POI(BaseModel):
    name: Optional[str] = None
    lat: float
    lng: float
    distance_m: float
    tags: dict[str, str] = {}


# Mapping of user-friendly POI categories → OSM filter expressions.
# A value may be a list: every entry is unioned, which is the only way to
# express OR across *different* tags in Overpass QL.
# Extend freely; the LLM gets this list so it knows what's available.
POI_PRESETS: dict[str, str | list[str]] = {
    # `school:FR` is the correct tag but is set on a small minority of
    # French schools — filtering on it alone returned zero results even in
    # city centres. The name is the reliable signal here ("École primaire
    # Jean Jaurès", "Groupe scolaire ...", "École élémentaire ..."), so
    # match either, and exclude the collège/lycée/supérieur that would
    # otherwise slip in through a generic amenity=school match.
    "primary_school": [
        '["amenity"="school"]["school:FR"~"primaire|élémentaire|elementaire|maternelle",i]',
        '["amenity"="school"]["name"~"primaire|élémentaire|elementaire|groupe scolaire",i]',
    ],
    "school":           '["amenity"="school"]',
    "kindergarten":     '["amenity"="kindergarten"]',
    "university":       '["amenity"="university"]',
    "hospital":         '["amenity"="hospital"]',
    "doctor":           '["amenity"="doctors"]',
    "pharmacy":         '["amenity"="pharmacy"]',
    "supermarket":      '["shop"="supermarket"]',
    "bakery":           '["shop"="bakery"]',
    "train_station":    '["railway"="station"]',
    "metro_station":    '["station"="subway"]',
    "tram_stop":        '["railway"="tram_stop"]',
    "bus_stop":         '["highway"="bus_stop"]',
    "park":             '["leisure"="park"]',
    "playground":       '["leisure"="playground"]',
    "restaurant":       '["amenity"="restaurant"]',
    "cafe":             '["amenity"="cafe"]',
    "gym":              '["leisure"="fitness_centre"]',
    "library":          '["amenity"="library"]',
    "post_office":      '["amenity"="post_office"]',
}


_last_call: dict[str, float] = {"nominatim": 0.0, "overpass": 0.0}
_lock = asyncio.Lock()


async def _throttle(key: str, min_interval: float) -> None:
    async with _lock:
        wait = _last_call[key] + min_interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call[key] = time.monotonic()


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in meters."""
    R = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


async def geocode(place: str, country: str = "fr") -> Optional[GeoPoint]:
    """Resolve a free-text place name to coordinates via Nominatim."""
    if not place or not place.strip():
        return None
    await _throttle("nominatim", 1.05)
    params = {
        "q": place,
        "format": "jsonv2",
        "limit": 1,
        "addressdetails": 0,
        "countrycodes": country,
    }
    headers = {"User-Agent": DEFAULT_UA, "Accept-Language": "fr"}
    async with httpx.AsyncClient(timeout=15.0) as cx:
        r = await cx.get(NOMINATIM_URL, params=params, headers=headers)
        r.raise_for_status()
        data = r.json()
    if not data:
        return None
    hit = data[0]
    bbox = hit.get("boundingbox")
    bbox_f = [float(x) for x in bbox] if isinstance(bbox, list) and len(bbox) == 4 else None
    return GeoPoint(
        lat=float(hit["lat"]),
        lng=float(hit["lon"]),
        display_name=hit.get("display_name"),
        bbox=bbox_f,
        type=hit.get("type"),
    )


async def reverse_geocode(lat: float, lng: float) -> Optional[dict]:
    """Resolve coordinates to {city, postcode, country} via Nominatim /reverse.

    Used by adapters that need a city/postcode to restrict the upstream
    search URL when the caller only provided a `near` filter — without
    this, the URL falls back to a national-wide search and the radius
    filter has to discard ~1M ads.
    """
    await _throttle("nominatim", 1.05)
    params = {
        "lat": lat,
        "lon": lng,
        "format": "jsonv2",
        "zoom": 14,  # ~commune granularity
        "addressdetails": 1,
    }
    headers = {"User-Agent": DEFAULT_UA, "Accept-Language": "fr"}
    async with httpx.AsyncClient(timeout=15.0) as cx:
        try:
            r = await cx.get(NOMINATIM_REVERSE_URL, params=params, headers=headers)
            r.raise_for_status()
            data = r.json()
        except Exception:
            return None
    addr = (data or {}).get("address") or {}
    city = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("municipality")
        or addr.get("county")
    )
    if not city:
        return None
    return {
        "city": city,
        "postcode": addr.get("postcode"),
        "country": addr.get("country_code"),
    }


async def pois(
    category: str,
    lat: float,
    lng: float,
    radius_m: int,
    limit: int = 200,
) -> list[POI]:
    """Find OSM points-of-interest of `category` within `radius_m` of (lat,lng).

    `category` is a key from POI_PRESETS, or a raw Overpass tag filter
    starting with `[`. Distance is computed haversine and used to sort
    + truncate to `limit` items.
    """
    preset = POI_PRESETS.get(category)
    if preset is not None:
        filters = [preset] if isinstance(preset, str) else list(preset)
    elif category.startswith("["):
        filters = [category]
    else:
        # heuristic: accept "amenity=school" form
        if "=" in category:
            k, v = category.split("=", 1)
            filters = [f'["{k}"="{v}"]']
        else:
            raise ValueError(
                f"unknown POI category '{category}'. "
                f"Known: {sorted(POI_PRESETS)} or raw '[key=value]'."
            )

    # Union of every (element type × filter) pair. Overpass de-duplicates
    # elements matched by more than one branch, so overlapping filters are safe.
    around = f"(around:{int(radius_m)},{lat},{lng})"
    body = "".join(
        f"{el}{filt}{around};"
        for filt in filters
        for el in ("node", "way", "relation")
    )
    query = f"[out:json][timeout:25];({body});out center tags {int(limit)};"

    data = None
    last_err: Optional[Exception] = None
    async with httpx.AsyncClient(timeout=45.0) as cx:
        for endpoint in OVERPASS_MIRRORS:
            await _throttle("overpass", 1.5)
            try:
                r = await cx.post(
                    endpoint,
                    data={"data": query},
                    headers={"User-Agent": DEFAULT_UA},
                )
                r.raise_for_status()
                data = r.json()
                break
            except Exception as e:  # 504/429/timeout — try the next mirror
                last_err = e
    if data is None:
        raise RuntimeError(
            f"all Overpass mirrors failed ({len(OVERPASS_MIRRORS)} tried); "
            f"last error: {type(last_err).__name__}: {last_err}"
        )

    out: list[POI] = []
    for el in data.get("elements", []):
        if "lat" in el and "lon" in el:
            ll = (el["lat"], el["lon"])
        elif "center" in el:
            ll = (el["center"]["lat"], el["center"]["lon"])
        else:
            continue
        tags = el.get("tags", {}) or {}
        out.append(POI(
            name=tags.get("name"),
            lat=ll[0],
            lng=ll[1],
            distance_m=haversine_m(lat, lng, ll[0], ll[1]),
            tags=tags,
        ))
    out.sort(key=lambda p: p.distance_m)
    return out[:limit]
