"""Freshness of an area: answer a live search from the cache when it is recent.

The `search` tool scrapes leboncoin and pays BrightData for every page. Two
users asking for flats in Metz the same week used to pay twice — the response
cache only caught a byte-identical request inside the hour (cache.py). This
module adds the rule the cost actually calls for:

    an area read less than `max_age_days` ago (5 by default) is answered from
    the listings already stored, unless the caller explicitly asks to refresh.

Three pieces:

1. **Coverage.** Every live search records the area it read (`area_sweeps`):
   site, kind, location, the other filters and the free text, how many ads
   the site announced and how many were read. The indexer records its
   department sweeps the same way. A later request is *covered* when a fresh
   sweep read the same area (or one containing it: a department contains its
   postcodes, a circle the circles inside it) with filters at least as wide.

2. **Enough to answer.** A covered request is served from the store when the
   sweep read its whole area (`complete`: scanned >= total), or when the store
   already holds enough matching ads seen inside the window to fill the page
   asked for. A sweep cut short at 20 ads answers the same request again,
   not a request for 100.

3. **One live search per area at a time.** A lease per area (`search_leases`,
   shared across processes through the SQLite file) makes a second request
   for the same area wait for the first, then re-check coverage: the first
   search's results usually answer it. With `refresh=True` the wait still
   happens, and a sweep that finished *after the request arrived* counts as
   fresh — two users pressing "refresh" together still pay once.

What this cannot say: whether an ad stored five days ago is still online, or
whether its price moved since. Each answer from the cache says how old its
sweep is (`freshness`) so the caller can quote it, and `refresh=True` is the
way to get today's market.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from . import store
from .filters import FEATURE_HINTS, SearchFilters, gearbox_asked
from .geo import haversine_m
from .hedonic import car_fold
from .schemas import Listing, Location, Money, SearchResult, Seller
from .text import fold

log = logging.getLogger(__name__)

DEFAULT_MAX_AGE_DAYS = 5.0
# How long one live search may hold its area. Longer than the slowest search
# measured (5 pages through the unlocker, ~130 s), so a lease does not expire
# under a search still running; short enough that a killed process frees it.
LEASE_SECONDS = 240.0
# How long a second request waits for the first. Under the assistant's paid
# tool timeout (180 s, assistant/loop.py) so the waiter still gets to answer.
DEFAULT_WAIT_SECONDS = 150.0
POLL_SECONDS = 1.0
DAY = 86400.0
_M_PER_DEG_LAT = 111_320.0

# Filters compared as bounds: a request is covered when it is at least as
# narrow as the sweep on each of them.
_COLUMN = {
    "price_min": "price", "price_max": "price",
    "surface_min": "surface", "surface_max": "surface",
    "rooms_min": "rooms", "rooms_max": "rooms",
    "bedrooms_min": "bedrooms", "bedrooms_max": "bedrooms",
    "mileage_min": "mileage_km", "mileage_max": "mileage_km",
    "year_min": "year", "year_max": "year",
}
_MIN_KEYS = frozenset(key for key in _COLUMN if key.endswith("_min"))
_MAX_KEYS = frozenset(key for key in _COLUMN if key.endswith("_max"))
# Lists: a request's DPE letters must all be letters the sweep accepted; its
# features must include every feature the sweep required.
_SUBSET_KEYS = frozenset({"dpe", "ges"})
_SUPERSET_KEYS = frozenset({"features"})
_LOCATION_KEYS = frozenset({"city", "zipcode", "department", "near", "kind"})
# Filters the store can apply in SQL. A request carrying any other key (an
# adapter-specific extra) is never answered from the cache.
_TEXT_EQ = ("property_type", "seller_kind")  # normalised values: the whole of one
# Labels as the ad writes them: what is asked is a part of one, as in `filters.matches`.
_TEXT_PART = ("brand", "fuel", "vehicle_type")
# Compared as the price model keys them (`hedonic.car_fold`).
_CAR_NAMES = ("brand", "model")
_SUPPORTED = (_MIN_KEYS | _MAX_KEYS | _SUBSET_KEYS | _SUPERSET_KEYS | _LOCATION_KEYS
              | frozenset(_TEXT_EQ + _TEXT_PART) | {"model", "gearbox", "furnished"})


def max_age_days() -> float:
    """The freshness window, `ARPENT_SEARCH_MAX_AGE_DAYS` (5 days by default)."""
    try:
        return max(0.0, float(os.getenv("ARPENT_SEARCH_MAX_AGE_DAYS", DEFAULT_MAX_AGE_DAYS)))
    except ValueError:
        return DEFAULT_MAX_AGE_DAYS


def wait_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("ARPENT_SEARCH_WAIT_SECONDS", DEFAULT_WAIT_SECONDS)))
    except ValueError:
        return DEFAULT_WAIT_SECONDS


# ------------------------------------------------------------------ areas

@dataclass(frozen=True)
class Area:
    """Where a search looked. `departments` are the ones it is known to lie in."""

    kind: str   # near | zipcode | city | department
    value: str
    departments: frozenset[str] = field(default=frozenset(), compare=False)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.value}"

    def circle(self) -> tuple[float, float, float]:
        lat, lng, radius = (float(x) for x in self.value.split(","))
        return lat, lng, radius

    def contains(self, other: Area) -> bool:
        if (self.kind, self.value) == (other.kind, other.value):
            return True
        if self.kind == "department":
            return other.kind != "near" and self.value in other.departments
        if self.kind == "near" and other.kind == "near":
            lat, lng, r = self.circle()
            olat, olng, orad = other.circle()
            return haversine_m(lat, lng, olat, olng) + orad <= r + 1
        return False


def area_of(sf: SearchFilters) -> Optional[Area]:
    """The area a search reads, in leboncoin's own order of precedence
    (`leboncoin._build_url`): circle, postcode, city, department. None for a
    search with no location — a nationwide search is never answered here."""
    depts = set()
    if sf.department:
        depts.add(str(sf.department).strip().upper())
    zip_dept = store.department_from_zipcode(sf.zipcode)
    if zip_dept:
        depts.add(zip_dept)
    frozen = frozenset(depts)
    if sf.near:
        n = sf.near
        return Area("near", f"{n.lat:.5f},{n.lng:.5f},{int(n.radius_m)}", frozen)
    if sf.zipcode and str(sf.zipcode).strip().isdigit() and len(str(sf.zipcode).strip()) == 5:
        return Area("zipcode", str(sf.zipcode).strip(), frozen)
    town = store.town_key(sf.city)
    if town:
        return Area("city", town, frozen)
    if sf.department:
        return Area("department", str(sf.department).strip().upper(), frozen)
    return None


# ------------------------------------------------------------------ scope

def scope_of(sf: SearchFilters) -> dict[str, Any]:
    """The non-location filters, normalised so two spellings compare equal."""
    out: dict[str, Any] = {}
    for key, value in sf.model_dump(exclude_none=True).items():
        if key in _LOCATION_KEYS or value in ("", []):
            continue
        if key in _SUBSET_KEYS or key in _SUPERSET_KEYS:
            norm = (str(v).upper() if key in _SUBSET_KEYS else str(v).lower() for v in value)
            out[key] = sorted(set(norm))
        elif isinstance(value, str):
            out[key] = (car_fold if key in _CAR_NAMES else fold)(value)
        else:
            out[key] = value
    return out


def covers(sweep: dict[str, Any], request: dict[str, Any]) -> bool:
    """Whether everything `request` may match, a sweep with `sweep` read too."""
    for key, bound in sweep.items():
        asked = request.get(key)
        if asked is None:
            return False
        if key in _MIN_KEYS:
            ok = asked >= bound
        elif key in _MAX_KEYS:
            ok = asked <= bound
        elif key in _SUBSET_KEYS:
            ok = set(asked) <= set(bound)
        elif key in _SUPERSET_KEYS:
            ok = set(asked) >= set(bound)
        elif key == "model":
            ok = bound in asked   # a sweep for "clio" read every "clio v"
        else:
            ok = asked == bound
        if not ok:
            return False
    return True


# ------------------------------------------------------------------ request

@dataclass
class Request:
    """One `search` call, reduced to what the freshness rule looks at."""

    site: str
    kind: str
    area: Area
    scope: dict[str, Any]
    query: str
    page: int
    limit: int
    filters: SearchFilters

    @property
    def lease_key(self) -> str:
        return f"{self.site}|{self.kind}|{self.area.key}"

    @property
    def scope_json(self) -> str:
        return json.dumps(self.scope, sort_keys=True, ensure_ascii=False)


def request_of(site: str, query: Optional[str], sf: SearchFilters,
               page: int, limit: int) -> Optional[Request]:
    """A Request, or None when the search is not one the cache may answer:
    no kind, no location, or a filter the store cannot apply."""
    if not sf.kind:
        return None
    area = area_of(sf)
    if area is None:
        return None
    if set(sf.model_dump(exclude_none=True)) - _SUPPORTED:
        return None
    return Request(site=site, kind=sf.kind, area=area, scope=scope_of(sf),
                   query=fold(query), page=page, limit=limit, filters=sf)


def _sweep_area(row: dict) -> Area:
    if row["area_kind"] == "city":
        # Rows written before `town_key` hold the town as `fold` left it,
        # hyphens and ligature kept: the key of a key is itself, so both read.
        return Area("city", store.town_key(row["area_value"]))
    return Area(row["area_kind"], row["area_value"])


def covering_sweeps(req: Request, since: float) -> list[dict]:
    """Sweeps at or after `since` that read everything `req` can match."""
    out = []
    for row in store.sweeps_since(req.site, req.kind, since):
        if not _sweep_area(row).contains(req.area):
            continue
        if row["query"] and row["query"] != req.query:
            continue
        try:
            scope = json.loads(row["scope"])
        except ValueError:
            continue
        if covers(scope, req.scope):
            out.append(row)
    return out


# ------------------------------------------------------------------ store query

def _where(req: Request, since: float) -> tuple[str, list[Any]]:
    """WHERE body over `listings` for this request, seen at or after `since`.

    Same semantics as the live post-fetch matcher (`filters.matches`): a
    filtered field the ad does not carry excludes it.
    """
    sf = req.filters
    where = "site = ? AND kind = ? AND removed_at IS NULL AND last_seen_at >= ?"
    params: list[Any] = [req.site, req.kind, int(since)]

    area = req.area
    if area.kind == "department":
        where += " AND upper(department) = ?"
        params.append(area.value)
    elif area.kind == "zipcode":
        where += " AND zipcode = ?"
        params.append(area.value)
    elif area.kind == "city":
        # The label of the site, read under the key the area was asked in.
        # equivalent mutant: SQLite ignores the case of AND, of a function and of a column
        where += " AND town_key(city) = ?"
        params.append(area.value)
    else:
        # Bounding box first (indexable), then the equirectangular distance —
        # exact enough at a search radius, and plain arithmetic, which every
        # SQLite build has (pow() needs the optional math functions).
        lat, lng, radius = area.circle()
        k_lng = _M_PER_DEG_LAT * max(math.cos(math.radians(lat)), 0.01)
        dlat, dlng = radius / _M_PER_DEG_LAT, radius / k_lng
        where += (" AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?"
                  " AND ((lat - ?) * ?) * ((lat - ?) * ?)"
                  " + ((lng - ?) * ?) * ((lng - ?) * ?) <= ?")
        params += [lat - dlat, lat + dlat, lng - dlng, lng + dlng,
                   lat, _M_PER_DEG_LAT, lat, _M_PER_DEG_LAT,
                   lng, k_lng, lng, k_lng, radius * radius]
    if area.kind != "department" and sf.department:
        where += " AND upper(department) = ?"
        params.append(str(sf.department).strip().upper())

    for key, column in _COLUMN.items():
        value = getattr(sf, key)
        if value is not None:
            where += f" AND {column} {'>=' if key in _MIN_KEYS else '<='} ?"
            params.append(value)
    for key in _TEXT_EQ:
        value = getattr(sf, key)
        if value:
            where += f" AND fold({key}) = ?"
            params.append(fold(value))
    for key in _TEXT_PART:
        value = getattr(sf, key)
        if value:
            folded = car_fold if key in _CAR_NAMES else fold
            # instr, not LIKE: « % » and « _ » are letters. An ad that does not say is
            # out, even when nothing is left to look for once folded.
            where += f" AND coalesce({key}, '') <> '' AND instr({folded.__name__}({key}), ?) > 0"
            params.append(folded(value))
    if sf.furnished is not None:
        # NULL (the ad does not say) equals neither value.
        # equivalent mutant: SQL keywords and column names are case-insensitive
        where += " AND furnished = ?"
        params.append(int(sf.furnished))
    if sf.gearbox:
        # equivalent mutant: SQL keywords and function names are case-insensitive
        where += " AND instr(fold(gearbox), ?) > 0"
        params.append(gearbox_asked(sf.gearbox))
    if sf.model:
        # equivalent mutant: SQL keywords and function names are case-insensitive
        where += " AND instr(car_fold(model), ?) > 0"
        params.append(car_fold(sf.model))
    for key in ("dpe", "ges"):
        letters = sorted({str(x).upper() for x in (getattr(sf, key) or [])})
        if letters:
            where += f" AND upper({key}) IN ({','.join('?' * len(letters))})"
            params += letters
    # The cache has the title and description, without the live ad's attribute table.
    # equivalent mutant: SQLite resolves function and column names regardless of ASCII case
    contains = "instr(fold(coalesce(title,'') || ' ' || coalesce(description,'')), ?) > 0"
    for feature in sf.features or []:
        hints = FEATURE_HINTS.get(feature.lower(), (feature,))
        # equivalent mutant: SQLite accepts either case for AND and OR
        where += " AND (" + " OR ".join([contains] * len(hints)) + ")"
        params.extend(fold(hint) for hint in hints)
    for word in req.query.split():
        if len(word) >= 3:
            # equivalent mutant: SQLite ignores the case of the AND operator
            where += " AND " + contains
            params.append(word)
    return where, params


def stored(req: Request, since: float) -> tuple[int, list[dict]]:
    """(matches, rows of the page asked) from the store, newest ad first —
    leboncoin's own default order."""
    where, params = _where(req, since)
    offset = (req.page - 1) * req.limit
    # B608: `where` is built only from fixed fragments in `_where`, every value
    # is bound, and LIMIT/OFFSET are ints.
    count_sql = f"SELECT COUNT(*) FROM listings WHERE {where}"  # nosec B608
    order = f"ORDER BY first_seen_at DESC, id LIMIT {int(req.limit)} OFFSET {int(offset)}"
    page_sql = f"SELECT * FROM listings WHERE {where} {order}"  # nosec B608
    with store._connect(store._DEFAULT_PATH) as conn:
        total = conn.execute(count_sql, params).fetchone()[0]
        rows = [dict(r) for r in conn.execute(page_sql, params)]
    return int(total), rows


def _listing(row: dict) -> Listing:
    try:
        images = json.loads(row.get("images") or "[]")
    except ValueError:
        images = []
    attrs = {
        k: str(row[k]) for k in (
            "property_type", "surface", "rooms", "bedrooms", "dpe", "ges", "brand",
            "model", "year", "mileage_km", "fuel", "gearbox", "vehicle_type")
        if row.get(k) is not None
    }
    if row.get("furnished") is not None:
        attrs["furnished"] = "oui" if row["furnished"] else "non"
    return Listing(
        site=row["site"], id=row["id"], url=row.get("url") or "", title=row.get("title") or "",
        price=Money(amount=row["price"]) if row.get("price") is not None else None,
        description=row.get("description"),
        images=[u for u in images if isinstance(u, str)],
        location=Location(city=row.get("city"), zipcode=row.get("zipcode"),
                          lat=row.get("lat"), lng=row.get("lng")),
        seller=Seller(kind=row["seller_kind"]) if row.get("seller_kind") else None,
        attributes=attrs,
    )


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ decision

def lookup(req: Request, since: float, *, now: Optional[float] = None,
           refresh: bool = False) -> Optional[dict]:
    """The `search` answer from the store, or None when it must go live.

    `since` is the oldest sweep accepted: the freshness window, or — for a
    `refresh` — the moment the request arrived, so only a live search that
    finished while it waited for the area can answer it.
    """
    now = time.time() if now is None else now
    sweeps = covering_sweeps(req, since)
    if not sweeps:
        return None
    complete = [s for s in sweeps if s["complete"]]
    total, rows = stored(req, since)
    if not complete and total < req.page * req.limit:
        return None   # a partial sweep that cannot fill this page: scrape
    basis = (complete or sweeps)[0]
    result = SearchResult(
        site=req.site,
        query={"text": req.query or None,
               "filters": req.filters.model_dump(exclude_none=True), "page": req.page},
        total=total, page=req.page,
        listings=[_listing(r) for r in rows],
    ).model_dump()
    result["source"] = "cache"
    result["freshness"] = {
        "swept_at": _iso(basis["swept_at"]),
        "age_hours": round((now - basis["swept_at"]) / 3600, 1),
        "max_age_days": None if refresh else round((now - since) / DAY, 2),
        "area": f"{basis['area_kind']}:{basis['area_value']}",
        "complete": bool(basis["complete"]),
        "swept_by": basis["source"],
        "note": (
            "Recherche en direct faite pendant cette demande, par une autre "
            "demande sur la même zone : aucune requête payante en plus."
            if refresh else
            "Annonces déjà lues sur cette zone il y a moins de "
            f"{round((now - since) / DAY, 1):g} jours : aucune requête payante. "
            "Une annonce a pu partir ou changer de prix depuis ; "
            "refresh=true relance une recherche en direct."),
    }
    return result


def record(req: Request, result: SearchResult, *, source: str = "search") -> None:
    """Note what a live search read. A failed one (no ad, no count) is not
    evidence about the area and is not recorded."""
    if not result.listings and result.total is None:
        return
    complete = req.page == 1 and result.total is not None and (
        result.total == 0
        or (result.scanned is not None and result.scanned >= result.total))
    store.sweep_record(
        site=req.site, kind=req.kind, area_kind=req.area.kind, area_value=req.area.value,
        scope=req.scope_json, query=req.query, total=result.total,
        scanned=result.scanned, complete=complete, source=source,
    )


def record_department_sweep(*, site: str, kind: str, department: str,
                            announced: Optional[int], seen: Optional[int],
                            complete: bool) -> None:
    """The indexer's exhaustive department sweep, as an area sweep."""
    store.sweep_record(
        site=site, kind=kind, area_kind="department",
        area_value=str(department).strip().upper(), scope="{}", query="",
        total=announced, scanned=seen, complete=complete, source="indexer",
    )


@asynccontextmanager
async def area_lease(req: Request, wait_s: Optional[float] = None) -> AsyncIterator[bool]:
    """Hold the area while a live search runs; yields whether it was obtained.

    Waits at most `wait_s` for another request's search of the same area. On
    timeout it yields False and the caller searches anyway: a stuck search
    elsewhere must not block this one forever, and the lease of a dead
    process expires on its own.
    """
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + (wait_seconds() if wait_s is None else wait_s)
    held = False
    while True:
        held = await asyncio.to_thread(store.lease_acquire, req.lease_key, owner, LEASE_SECONDS)
        if held or time.monotonic() >= deadline:
            break
        await asyncio.sleep(POLL_SECONDS)
    if not held:
        log.warning("search lease %s still held after waiting — searching anyway",
                    req.lease_key)
    try:
        yield held
    finally:
        if held:
            await asyncio.to_thread(store.lease_release, req.lease_key, owner)
