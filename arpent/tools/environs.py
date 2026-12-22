"""What is around one cached listing: Géorisques risks, transport, schools,
health and shops — the « Environs » blocks of the detail page.

Built from the pieces `dossier` already fans out (`risk_query` for the
Géorisques families, `_guard` for the per-source timeout and isolation), plus
the places around the ad, read from the reference tables of the DVF file
(`local_places`): stations and schools (docker/dvf/build_pois.py), shops,
health and public-transport stops (docker/dvf/build_places.py). A few
milliseconds, where Overpass took 15 to 60 s when it answered. A DVF file
built before those tables still asks Overpass for what it lacks, in one
round-trip for every category (`geo.pois_many`).

The page loads this apart from the listing itself, so a slow source never
holds the photos and the price. Every source answers or fails on its own and
`sources` says which did what; a failed source is never cached, an answered
one is kept `CACHE_TTL_S` in memory (the listings database is read-only here,
so the disk tier of `TTLCache` is off).

Nothing here interprets more than Géorisques says: each family reads the
fields its endpoint actually returns (recorded in the tests), and anything
else is left out rather than guessed.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import date, datetime
from typing import Any, Optional

import duckdb

from .. import cars, dossier, geo
from ..cache import TTLCache
from ..duck import query

log = logging.getLogger(__name__)

# Géorisques' point-based families (argiles, ICPE) look this far around the
# listing. The position is blurred by the site anyway (see NOTES).
RISK_RADIUS_M = 1_000
# Risk zoning and the OSM map move over months, not visits.
CACHE_TTL_S = 24 * 3600
# The places block, when it still falls back to Overpass: each mirror gets a
# little more than the 12 to 16 s a busy public mirror took for the whole
# query, the block a little more than two of them, so a busy first mirror
# still leaves time for the next one.
POI_MIRROR_TIMEOUT_S = 18.0
POI_TIMEOUT_S = 2.25 * POI_MIRROR_TIMEOUT_S
# How many of the nearest places each category lists by name.
NEAREST = 3
# A CatNat decree younger than this makes the family worth a look.
RECENT_CATNAT_YEARS = 10

RISK_LABELS = {
    "rga": "Retrait-gonflement des argiles",
    "azi": "Atlas des zones inondables",
    "catnat": "Arrêtés de catastrophe naturelle",
    "sismicite": "Zone sismique",
    "radon": "Potentiel radon",
    "icpe": "Installations classées (ICPE)",
}

# The IRSN categories behind Géorisques' `classe_potentiel`.
RADON_CLASSES = {
    "1": "Catégorie 1 (potentiel faible)",
    "2": "Catégorie 2 (faible, facteurs géologiques aggravants)",
    "3": "Catégorie 3 (potentiel significatif)",
}

# group → [(geo preset, label, radius in metres)]. The radius grows with how
# far one usually goes for it: a bus stop is a walk, a lycée a ride.
POI_GROUPS: dict[str, list[tuple[str, str, int]]] = {
    "transports": [
        ("rail_station", "Gare", 3_000),
        ("metro_station", "Métro", 1_000),
        ("tram_stop", "Tramway", 1_000),
        ("bus_stop", "Arrêt de bus", 500),
    ],
    "schools": [
        ("nursery_school", "École maternelle", 1_500),
        ("primary_school", "École primaire ou élémentaire", 1_500),
        ("middle_school", "Collège", 2_000),
        ("high_school", "Lycée", 3_000),
    ],
    "health": [
        ("doctor", "Médecin", 1_000),
        ("pharmacy", "Pharmacie", 1_000),
    ],
    "shops": [
        ("supermarket", "Supermarché", 1_000),
        ("bakery", "Boulangerie", 1_000),
    ],
}

NOTES = [
    "La position d'une annonce est floutée par le site : les distances, les argiles "
    "et les installations classées sont mesurées depuis un point approximatif, à "
    "quelques centaines de mètres près.",
    "Zone sismique, radon, atlas des zones inondables et arrêtés CatNat sont des "
    "données communales : ils ne disent pas si le bien lui-même est exposé.",
    "Les écoles viennent de l'annuaire de l'Éducation nationale, les gares de la "
    "SNCF, les commerces et la santé de la base des équipements de l'Insee, les "
    "arrêts de bus, de tramway et de métro d'OpenStreetMap : un lieu absent de "
    "ces sources n'apparaît pas.",
]

# category → (reference table, the value of its kind column). The schools'
# levels are build_pois.py's; the other kinds build_places.py's.
LOCAL_SOURCES: dict[str, tuple[str, Optional[str]]] = {
    "rail_station": ("ref_stations", None),
    "metro_station": ("ref_places", "metro_station"),
    "tram_stop": ("ref_places", "tram_stop"),
    "bus_stop": ("ref_places", "bus_stop"),
    "nursery_school": ("ref_schools", "maternelle"),
    "primary_school": ("ref_schools", "elementaire"),
    "middle_school": ("ref_schools", "college"),
    "high_school": ("ref_schools", "lycee"),
    "doctor": ("ref_places", "doctor"),
    "pharmacy": ("ref_places", "pharmacy"),
    "supermarket": ("ref_places", "supermarket"),
    "bakery": ("ref_places", "bakery"),
}
# The column each table files its kinds under (none: one kind per table).
_KIND_COLUMN = {"ref_stations": None, "ref_schools": "level", "ref_places": "kind"}

_cache = TTLCache(ttl_seconds=CACHE_TTL_S, max_entries=1024, persist=False)


# ------------------------------------------------------------ risk summaries

def _records(payload: Any) -> tuple[list[dict], int]:
    """A paginated Géorisques answer → (records of this page, total count).

    `results` is the total across pages, `data` this page only.
    """
    if not isinstance(payload, dict):
        return [], 0
    data = payload.get("data")
    items = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    total = payload.get("results")
    return items, total if isinstance(total, int) else len(items)


def _int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_fr_date(value: Any) -> Optional[date]:
    """« 14/09/2006 » → date; anything else → None."""
    try:
        return datetime.strptime(str(value), "%d/%m/%Y").date()
    except ValueError:
        return None


def _item(kind: str, status: str, level: Optional[str] = None,
          count: Optional[int] = None, details: Optional[list[str]] = None,
          error: Optional[str] = None) -> dict:
    return {
        "kind": kind,
        "label": RISK_LABELS.get(kind, kind),
        "scope": "point" if kind in dossier.RISK_BY_POINT else "commune",
        "status": status,
        "level": level,
        "count": count,
        "details": details or [],
        "error": error,
    }


def _sismicite(payload: Any) -> dict:
    items, _ = _records(payload)
    if not items:
        return _item("sismicite", "unknown")
    zone = _int(items[0].get("code_zone"))
    level = items[0].get("zone_sismicite") or (f"Zone {zone}" if zone else None)
    # Zones 1-2 (très faible, faible); 3-5 call for paraseismic rules on houses.
    status = "unknown" if zone is None else "high" if zone >= 3 else "low"
    return _item("sismicite", status, level=level)


def _radon(payload: Any) -> dict:
    items, _ = _records(payload)
    cls = str(items[0].get("classe_potentiel") or "").strip() if items else ""
    if cls not in RADON_CLASSES:
        return _item("radon", "unknown")
    return _item("radon", "high" if cls == "3" else "low", level=RADON_CLASSES[cls])


def _rga(payload: Any) -> dict:
    # Not paginated: one object for the point, {codeExposition, exposition}.
    if not isinstance(payload, dict):
        return _item("rga", "unknown")
    code = _int(payload.get("codeExposition"))
    level = payload.get("exposition")
    if code is None:
        return _item("rga", "unknown", level=level)
    status = "high" if code >= 2 else "low" if code == 1 else "none"
    return _item("rga", status, level=level)


def _azi(payload: Any) -> dict:
    items, total = _records(payload)
    if total == 0:
        return _item("azi", "none", count=0)
    names = list(dict.fromkeys(str(r["libelle_azi"]) for r in items if r.get("libelle_azi")))
    return _item("azi", "high", level="Commune couverte par un atlas des zones inondables",
                 count=total, details=names[:NEAREST])


def _catnat(payload: Any, today: Optional[date] = None) -> dict:
    items, total = _records(payload)
    if total == 0:
        return _item("catnat", "none", count=0)
    dated = sorted(
        ((parse_fr_date(r.get("date_debut_evt")), r) for r in items),
        key=lambda pair: pair[0] or date.min, reverse=True,
    )
    details = [
        f"{r.get('libelle_risque_jo') or 'Événement'} ({r['date_debut_evt']})"
        if when else str(r.get("libelle_risque_jo") or "Événement")
        for when, r in dated[:NEAREST]
    ]
    last = dated[0][0] if dated else None
    today = today or date.today()
    recent = last is not None and (today - last).days < RECENT_CATNAT_YEARS * 365.25
    level = f"{total} arrêté{'s' if total > 1 else ''}"
    if last:
        level += f", le dernier pour un événement de {last.year}"
    return _item("catnat", "high" if recent else "low", level=level, count=total,
                 details=details)


def _icpe(payload: Any, lat: Optional[float] = None, lng: Optional[float] = None) -> dict:
    items, total = _records(payload)
    if total == 0:
        return _item("icpe", "none", count=0)

    def distance(r: dict) -> Optional[float]:
        if lat is None or lng is None:
            return None
        try:
            return geo.haversine_m(lat, lng, float(r["latitude"]), float(r["longitude"]))
        except (KeyError, TypeError, ValueError):
            return None

    placed = sorted(((distance(r), r) for r in items),
                    key=lambda pair: pair[0] if pair[0] is not None else math.inf)
    details = []
    for d, r in placed[:NEAREST]:
        parts = [str(r[k]) for k in ("regime",) if r.get(k)]
        seveso = r.get("statutSeveso")
        if seveso and "non seveso" not in str(seveso).lower():
            parts.append(str(seveso))
        if d is not None:
            parts.append(f"à {round(d / 10) * 10:.0f} m")
        name = str(r.get("raisonSociale") or "Installation sans nom")
        details.append(f"{name} — {', '.join(parts)}" if parts else name)
    seveso_n = sum(1 for r in items if "non seveso" not in str(r.get("statutSeveso") or "non seveso").lower())
    level = f"{total} dans un rayon de {RISK_RADIUS_M / 1000:g} km"
    if seveso_n:
        level += f", dont {seveso_n} Seveso"
    return _item("icpe", "high" if seveso_n else "low", level=level, count=total,
                 details=details)


def summarize_risk(kind: str, payload: Any, *, lat: Optional[float] = None,
                   lng: Optional[float] = None, today: Optional[date] = None) -> dict:
    """One Géorisques answer → the page's line for its family.

    `status`: `high` (worth a look), `low`, `none` (Géorisques lists nothing),
    `unknown` (it answered without the field that says).
    """
    if kind == "sismicite":
        return _sismicite(payload)
    if kind == "radon":
        return _radon(payload)
    if kind == "rga":
        return _rga(payload)
    if kind == "azi":
        return _azi(payload)
    if kind == "catnat":
        return _catnat(payload, today)
    if kind == "icpe":
        return _icpe(payload, lat, lng)
    items, total = _records(payload)
    return _item(kind, "high" if total else "none", count=total)


# ------------------------------------------------------------ POI summaries

def summarize_pois(pois: list[geo.POI], limit: int = NEAREST) -> dict:
    """Places of one category → how many, and the nearest few by name.

    OSM often maps one place twice (a bus stop per direction, a school as a
    point and as its grounds): places sharing a name count once, at the
    nearest of them. Unnamed ones count each.
    """
    seen: dict[str, geo.POI] = {}
    unnamed = 0
    for p in sorted(pois, key=lambda p: p.distance_m):
        name = (p.name or "").strip()
        if not name:
            unnamed += 1
            continue
        seen.setdefault(name.casefold(), p)
    nearest = sorted(seen.values(), key=lambda p: p.distance_m)[:limit]
    return {
        "count": len(seen) + unnamed,
        "nearest": [{"name": p.name, "distance_m": round(p.distance_m)} for p in nearest],
    }


# ------------------------------------------------------------ fetching

def _key_point(lat: float, lng: float) -> str:
    return f"{lat:.5f},{lng:.5f}"


async def _risk(kind: str, insee: Optional[str], lat: Optional[float],
                lng: Optional[float]) -> dict:
    """One family, cached per commune (or per point for argiles / ICPE)."""
    if kind in dossier.RISK_BY_POINT:
        if lat is None or lng is None:
            raise ValueError(f"{kind} : annonce sans coordonnées")
        key = f"risk:{kind}:{_key_point(lat, lng)}:{RISK_RADIUS_M}"
    else:
        key = f"risk:{kind}:{insee}"

    async def fetch() -> Any:
        return await dossier.risk_query(kind, insee, lat or 0.0, lng or 0.0,
                                        RISK_RADIUS_M, limit=100)

    payload = await _cache.get_or_set(key, fetch)
    return summarize_risk(kind, payload, lat=lat, lng=lng)


def local_places(categories: dict[str, int], lat: float,
                 lng: float) -> dict[str, list[geo.POI]]:
    """{category: radius_m} → {category: places within the radius, nearest
    first}, read from the DVF file's reference tables. A category whose table
    the file lacks (built before it, or no file at all) is left out: the
    caller asks Overpass for it."""
    by_table: dict[str, dict[str, int]] = {}
    for cat, radius in categories.items():
        if cat in LOCAL_SOURCES:
            by_table.setdefault(LOCAL_SOURCES[cat][0], {})[cat] = radius
    out: dict[str, list[geo.POI]] = {}
    for table, cats in by_table.items():
        column = _KIND_COLUMN[table]
        s, w, n, e = geo.box(lat, lng, max(cats.values()))
        kinds = [LOCAL_SOURCES[c][1] for c in cats] if column else []
        # equivalent mutant: SQL keywords are case-insensitive
        sql = f"SELECT {column or 'NULL'} AS kind, name, lat, lng FROM {table} WHERE "  # nosec B608
        if column:
            sql += f"{column} IN ({', '.join('?' * len(kinds))}) AND "
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        sql += "lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?"
        try:
            rows = query(sql, (*kinds, s, n, w, e))
        except (duckdb.Error, OSError) as exc:
            log.info("environs: %s unavailable (%s), Overpass instead", table, exc)
            continue
        for cat, radius in cats.items():
            kind = LOCAL_SOURCES[cat][1]
            found = []
            for r in rows:
                if column and r["kind"] != kind:
                    continue
                d = geo.haversine_m(lat, lng, float(r["lat"]), float(r["lng"]))
                if d <= radius:
                    found.append(geo.POI(name=r["name"], lat=float(r["lat"]),
                                         lng=float(r["lng"]), distance_m=d))
            out[cat] = sorted(found, key=lambda p: p.distance_m)
    return out


async def _pois(lat: float, lng: float) -> dict:
    """Every category, from the reference tables and, for what they lack, one
    Overpass query; summarised, cached per point."""
    radii = {cat: radius for group in POI_GROUPS.values() for cat, _, radius in group}

    async def fetch() -> dict:
        found = await asyncio.to_thread(local_places, radii, lat, lng)
        missing = {cat: radius for cat, radius in radii.items() if cat not in found}
        if missing:
            found.update(await geo.pois_many(missing, lat, lng,
                                             timeout_s=POI_MIRROR_TIMEOUT_S))
        return {cat: summarize_pois(found.get(cat, [])) for cat in radii}

    summary: dict = await _cache.get_or_set(f"pois:{_key_point(lat, lng)}", fetch)
    return {
        group: [
            {"key": cat, "label": label, "radius_m": radius, **summary[cat]}
            for cat, label, radius in entries
        ]
        for group, entries in POI_GROUPS.items()
    }


def locate(listing_id: str) -> Optional[dict]:
    """The listing's position and commune, or None when it is not cached."""
    rows = query(
        f"SELECT id, lat, lng, insee_code, city FROM lbc.listings WHERE id = ?{cars.sql()}",  # nosec B608 — fixed fragment
        (listing_id,),
    )
    return rows[0] if rows else None


def _coords(row: dict) -> tuple[Optional[float], Optional[float]]:
    try:
        lat, lng = float(row["lat"]), float(row["lng"])
    except (KeyError, TypeError, ValueError):
        return None, None
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90
            and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None, None
    return lat, lng


async def build(row: dict) -> dict:
    """The « Environs » payload for one listing row from `locate`."""
    lat, lng = _coords(row)
    insee = row.get("insee_code") or None
    out: dict[str, Any] = {
        "listing_id": row["id"],
        "location": {"lat": lat, "lng": lng, "insee_code": insee,
                     "city": row.get("city"), "blurred": True},
        "risks": [],
        **{group: [] for group in POI_GROUPS},
        "sources": [],
        "notes": list(NOTES),
    }
    jobs: list[tuple[str, Any, float]] = []
    for kind in dossier.RISK_KINDS:
        if kind in dossier.RISK_BY_POINT and lat is None:
            out["sources"].append({"name": kind, "ok": False,
                                   "error": "annonce sans coordonnées"})
        elif kind not in dossier.RISK_BY_POINT and not insee:
            out["sources"].append({"name": kind, "ok": False,
                                   "error": "code INSEE de la commune inconnu"})
        else:
            jobs.append((kind, _risk(kind, insee, lat, lng), dossier.TIMEOUT_S))
    if lat is not None and lng is not None:
        jobs.append(("places", _pois(lat, lng), POI_TIMEOUT_S))
    else:
        out["sources"].append({"name": "places", "ok": False,
                               "error": "annonce sans coordonnées"})

    settled = await asyncio.gather(*(dossier._guard(name, coro, timeout)
                                     for name, coro, timeout in jobs))
    for name, payload, error in settled:
        out["sources"].append({"name": name, "ok": error is None, "error": error})
        if name == "places":
            if payload:
                out.update(payload)
        elif error:
            out["risks"].append(_item(name, "error", error=error))
        else:
            out["risks"].append(payload)
    order = {k: i for i, k in enumerate(dossier.RISK_KINDS)}
    out["risks"].sort(key=lambda r: order.get(r["kind"], len(order)))
    names = [*dossier.RISK_KINDS, "places"]
    out["sources"].sort(key=lambda s: names.index(s["name"]))
    return out
