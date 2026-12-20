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
# Full-planet instances only: overpass.osm.ch, once in this list, holds
# Switzerland alone and answered every French query with a well-formed empty
# result, which read as "no school, no station here".
OVERPASS_URL = os.getenv("OVERPASS_URL", "https://overpass-api.de/api/interpreter")
OVERPASS_MIRRORS = [
    OVERPASS_URL,
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
DEFAULT_UA = "arpent/0.1 (contact: local-dev)"
EARTH_RADIUS_M = 6_371_000.0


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
    # The three other French school levels, matched the same two ways: the
    # `school:FR` tag where a mapper set it, the name everywhere else.
    # `kindergarten` below is mostly crèches and day-care in France; an école
    # maternelle is an `amenity=school`.
    "nursery_school": [
        '["amenity"="school"]["school:FR"~"maternelle",i]',
        '["amenity"="school"]["name"~"maternelle",i]',
    ],
    "middle_school": [
        '["amenity"="school"]["school:FR"~"coll[eè]ge",i]',
        '["amenity"="school"]["name"~"coll[eè]ge",i]',
    ],
    "high_school": [
        '["amenity"="school"]["school:FR"~"lyc[eé]e",i]',
        '["amenity"="school"]["name"~"lyc[eé]e",i]',
    ],
    "kindergarten":     '["amenity"="kindergarten"]',
    "university":       '["amenity"="university"]',
    "hospital":         '["amenity"="hospital"]',
    "doctor":           '["amenity"="doctors"]',
    "pharmacy":         '["amenity"="pharmacy"]',
    "supermarket":      '["shop"="supermarket"]',
    "bakery":           '["shop"="bakery"]',
    "train_station":    '["railway"="station"]',
    # A train station that is not a metro one: in Paris every metro station is
    # a `railway=station` too, and "gare à 300 m" would then mean "Pasteur".
    "rail_station":     '["railway"="station"]["station"!="subway"]',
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
    R = EARTH_RADIUS_M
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
    params: dict[str, str | int | float] = {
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
    params: dict[str, str | int | float] = {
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


def _filters(category: str) -> list[str]:
    """Overpass tag filters for a preset key, a raw `[...]` filter or `k=v`."""
    preset = POI_PRESETS.get(category)
    if preset is not None:
        return [preset] if isinstance(preset, str) else list(preset)
    if category.startswith("["):
        return [category]
    # heuristic: accept "amenity=school" form
    if "=" in category:
        k, v = category.split("=", 1)
        return [f'["{k}"="{v}"]']
    raise ValueError(
        f"unknown POI category '{category}'. "
        f"Known: {sorted(POI_PRESETS)} or raw '[key=value]'."
    )


def _union(filters: list[str], lat: float, lng: float, radius_m: int) -> str:
    """Union of every (element type × filter) pair. Overpass de-duplicates
    elements matched by more than one branch, so overlapping filters are safe."""
    around = f"(around:{int(radius_m)},{lat},{lng})"
    return "".join(
        f"{el}{filt}{around};"
        for filt in filters
        for el in ("node", "way", "relation")
    )


def box(lat: float, lng: float, radius_m: float) -> tuple[float, float, float, float]:
    """The (south, west, north, east) square that holds the circle of
    `radius_m` around (lat, lng)."""
    # The same sphere as `haversine_m`, and 1 % wider: east and west, the
    # great circle bends off the parallel and reaches past it.
    dlat = math.degrees(1.01 * radius_m / EARTH_RADIUS_M)
    # Clamped so a point near a pole still yields a finite box.
    dlng = dlat / max(math.cos(math.radians(lat)), 0.01)
    return lat - dlat, lng - dlng, lat + dlat, lng + dlng


def _box(lat: float, lng: float, radius_m: int) -> str:
    """`box` as an Overpass bounding box."""
    s, w, n, e = box(lat, lng, radius_m)
    return f"({s:.6f},{w:.6f},{n:.6f},{e:.6f})"


async def _overpass(query: str, timeout_s: float = 45.0) -> dict:
    """POST one query, falling through the mirrors on 504/429/timeouts.

    A mirror that runs out of time or memory still answers 200, with a
    `remark` saying so and whatever it had gathered: that partial answer is a
    failure too, or a busy server would read as an empty neighbourhood.
    """
    last_err: Optional[Exception] = None
    async with httpx.AsyncClient(timeout=timeout_s) as cx:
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
                remark = str(data.get("remark") or "")
                if "error" in remark.lower():
                    raise RuntimeError(f"Overpass remark: {remark[:200]}")
                return data
            except Exception as e:  # 504/429/timeout — try the next mirror
                last_err = e
    raise RuntimeError(
        f"all Overpass mirrors failed ({len(OVERPASS_MIRRORS)} tried); "
        f"last error: {type(last_err).__name__}: {last_err}"
    )


def _poi(el: dict, lat: float, lng: float) -> Optional[POI]:
    if "lat" in el and "lon" in el:
        ll = (el["lat"], el["lon"])
    elif "center" in el:
        ll = (el["center"]["lat"], el["center"]["lon"])
    else:
        return None
    tags = el.get("tags", {}) or {}
    return POI(
        name=tags.get("name"),
        lat=ll[0],
        lng=ll[1],
        distance_m=haversine_m(lat, lng, ll[0], ll[1]),
        tags=tags,
    )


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
    body = _union(_filters(category), lat, lng, radius_m)
    query = f"[out:json][timeout:25];({body});out center tags {int(limit)};"
    data = await _overpass(query)
    out = [p for el in data.get("elements", []) if (p := _poi(el, lat, lng))]
    out.sort(key=lambda p: p.distance_m)
    return out[:limit]


# The separator `pois_many` asks Overpass to print after each category: a
# derived element (`make`), so the answer can be split back without matching
# tags in Python against filters Overpass already applied.
_SEPARATOR = "arpent_sep"


async def pois_many(
    categories: dict[str, int],
    lat: float,
    lng: float,
    limit: int = 200,
    timeout_s: float = 45.0,
) -> dict[str, list[POI]]:
    """Several categories in ONE Overpass round-trip: {category: radius_m} →
    {category: POIs sorted by distance}.

    A dozen `pois` calls queue behind the 1.5 s courtesy delay — fifteen
    seconds before the last one even leaves. Here each category is its own
    statement, followed by a marker element naming it; the elements between
    two markers are that category's. `timeout_s` bounds each mirror, so a
    caller with a deadline of its own still reaches the next one.

    Each category is asked for in the square around its circle, and the
    places beyond the radius are dropped here. `around` on ways and relations
    makes Overpass compute the geometry of every way nearby, once per
    category: a dozen of them ran past 55 s on a busy mirror, where the boxes
    answer in seconds.
    """
    body = "".join(
        "(" + "".join(f"nwr{filt}{_box(lat, lng, radius)};" for filt in _filters(cat)) + ");"
        f"out center tags {int(limit)};"
        f'make {_SEPARATOR} cat="{i}";out;'
        for i, (cat, radius) in enumerate(categories.items())
    )
    data = await _overpass(f"[out:json][timeout:25];{body}", timeout_s)
    names = list(categories)
    out: dict[str, list[POI]] = {cat: [] for cat in names}
    pending: list[POI] = []
    for el in data.get("elements", []):
        if el.get("type") == _SEPARATOR:
            idx = int((el.get("tags") or {}).get("cat", -1))
            if 0 <= idx < len(names):
                radius = categories[names[idx]]
                within = [p for p in pending if p.distance_m <= radius]
                out[names[idx]] = sorted(within, key=lambda p: p.distance_m)[:limit]
            pending = []
        elif (p := _poi(el, lat, lng)) is not None:
            pending.append(p)
    return out
