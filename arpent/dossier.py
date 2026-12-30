"""Everything this server knows about one place, in a single call.

The tools are composable, which is not the same as composed. Asked whether a
plot in Fessy is a good deal, a model with twenty tools calls two of them and
answers from those — never learning that the clay shrink-swell map, the flood
zone and the plot-versus-field split were one call away, and that on land those
are what the price *is*.

So this fans out instead: the DVF price on the right basis, the risk families
that actually move a value, the commune's DPE stock, the gross rental yield, a
few POI counts, the commune's living conditions (safety, hospitals, rank), and
whatever the local cache already holds nearby — all in parallel, all isolated. One source failing (Overpass down, no DVF file, a
commune outside ADEME) degrades its own block and nothing else; `sources` says
which answered, which failed and why.

**Nothing here scrapes** unless `scrape=True` is passed. Every other call is
either a local read or an open-data endpoint with no metered cost, which is
what makes a "just look at everything" tool affordable in the first place.

On a land, a point the caller gave exactly also unlocks the `parcel` block: the
cadastral parcel, the planning zone and a check of the announced area (see
`parcel.py`). A geocoded commune or a listing's blurred position never does.

The price block is bounded to the surface the caller gave, when they gave one.
The default surface only labels it (`surface_assumed`): filtering on that guess
would silently answer a different question from the one asked.
"""
from __future__ import annotations

import asyncio
import logging
import math
from typing import Any, Optional

from . import cars, living, market, parcel as parcel_mod, yields
from .geo import geocode as geo_geocode, pois as geo_pois
from .opendata import (
    dpe_aggregate,
    dpe_search,
    georisques as od_georisques,
    insee_from_postal,
    ods_market_stats,
)

log = logging.getLogger(__name__)

# The risk families worth six HTTP calls. `rga` is first on purpose: on land
# and on houses it is the one that turns into a five-figure foundation bill,
# and it is the one nobody thinks to look up.
RISK_KINDS = ("rga", "azi", "catnat", "sismicite", "radon", "icpe")

# POI presets that change a price rather than describing a lifestyle. Four
# calls, not fourteen: each one is an Overpass round-trip.
POI_KINDS = ("primary_school", "supermarket", "train_station", "doctor")

# Per-source timeout. An open-data endpoint that hangs must not hold the whole
# dossier: the block comes back as an error and the rest still ships.
TIMEOUT_S = 12.0

# Blocks that fan out into one call per family (risks, POI) already bound each
# family by TIMEOUT_S. Their own deadline must come strictly later, or a single
# hanging family expires the whole block first and loses the families that did
# answer. Read at call time, as a multiple, so a test that shortens TIMEOUT_S
# shortens both.
FANOUT_BLOCKS = frozenset({"risks", "pois"})
FANOUT_TIMEOUT_FACTOR = 2.0

# How far out to look for comparable sales, and for POIs. 1.5 km is a walkable
# neighbourhood in town and a hamlet's whole surroundings in the country.
DEFAULT_RADIUS_M = 1_500

# Typical surface to price a zone at when the caller gives none, per basis.
# A €/m² needs a size to be comparable at all: DVF's own bands are relative.
DEFAULT_SURFACE = {market.BUILT: 90.0, market.LAND: 700.0, market.UNIT: 0.0}

# Why the parcel block is not computed. The cadastre answers for whichever plot
# sits under the point it is given, so only the caller's own point qualifies.
PARCEL_SKIPPED_NO_EXACT_POINT = (
    "point non exact : sans lat/lng de la parcelle, la position vient d'une commune "
    "ou d'un code postal géocodé, ou du point flouté d'une annonce. Passer lat/lng "
    "pour lire le cadastre et le PLU."
)


async def _guard(name: str, coro,
                 timeout_s: Optional[float] = None) -> tuple[str, Any, Optional[str]]:
    """Run one source, never let it take the others down.

    `timeout_s` defaults to TIMEOUT_S as it is *now*, not at import time.
    """
    if timeout_s is None:
        timeout_s = TIMEOUT_S
    try:
        return name, await asyncio.wait_for(coro, timeout=timeout_s), None
    except asyncio.TimeoutError:
        return name, None, f"timeout after {timeout_s:.0f}s"
    except Exception as e:  # noqa: BLE001 — a missing dataset is a normal state
        log.info("dossier: %s unavailable (%s: %s)", name, type(e).__name__, e)
        return name, None, f"{type(e).__name__}: {e}"


# Families Géorisques locates by a point and a radius. Every other one is a
# commune-level table read by INSEE code: sent both, `zonage_sismique`, `radon`,
# `gaspar/catnat`, `gaspar/azi` and `installations_classees` answer 400 — so
# the dossier used to show four of its six families as failed.
RISK_BY_POINT = frozenset({"rga", "icpe"})


async def risk_query(kind: str, insee: Optional[str], lat: float, lng: float,
                     radius_m: int, limit: int = 20) -> dict:
    """One Géorisques family, asked with the one locator it accepts."""
    if kind in RISK_BY_POINT:
        return await od_georisques(kind, lat=lat, lng=lng, rayon_m=radius_m, limit=limit)
    if not insee:
        raise ValueError(f"{kind} : code INSEE inconnu, Géorisques ne répond que par commune")
    return await od_georisques(kind, code_insee=insee, limit=limit)


async def _risks(insee: Optional[str], lat: float, lng: float,
                 radius_m: int) -> dict:
    """One entry per risk family, summarised to what a decision needs."""
    async def one(kind: str):
        return kind, await risk_query(kind, insee, lat, lng, radius_m)

    results = await asyncio.gather(
        *(_guard(k, one(k)) for k in RISK_KINDS), return_exceptions=False,
    )
    out: dict[str, Any] = {}
    for name, payload, error in results:
        if error:
            out[name] = {"error": error}
            continue
        _, data = payload
        items = (data or {}).get("data") or (data or {}).get("results") or []
        items = items if isinstance(items, list) else []
        if (not items and isinstance(data, dict) and data
                and "data" not in data and "results" not in data):
            # /rga ne pagine pas : un seul objet pour le point, {codeExposition,
            # exposition}. Lu comme une liste, il donnait n=0 et le bloc
            # argiles, le premier de la liste, restait muet.
            items = [data]
        out[name] = {
            "n": len(items),
            # The first record verbatim: the field names differ per family and
            # summarising them here would be inventing a schema Géorisques
            # does not have.
            "first": items[0] if items else None,
        }
    return out


# The veille (worker/watch.py) ranks its shortlist on the same summary.
risks = _risks


async def _pois(lat: float, lng: float, radius_m: int) -> dict:
    async def one(kind: str):
        return kind, await geo_pois(kind, lat, lng, radius_m, limit=30)

    results = await asyncio.gather(*(_guard(k, one(k)) for k in POI_KINDS))
    out: dict[str, Any] = {}
    for name, payload, error in results:
        if error:
            out[name] = {"error": error}
            continue
        _, items = payload
        nearest = min((p.distance_m for p in items if p.distance_m), default=None)
        out[name] = {"n": len(items),
                     "nearest_m": round(nearest) if nearest else None}
    return out


async def _dpe(commune: Optional[str], code_postal: Optional[str]) -> dict:
    records = await dpe_search(commune=commune, code_postal=code_postal, limit=200)
    return dpe_aggregate(records)


def _cached_listings(
    lat: float, lng: float, radius_m: int,
    property_type: Optional[str], kind: Optional[str], limit: int,
    furnished: Optional[bool] = None,
) -> dict:
    """What the local cache already holds around the point — free, no scrape.

    Read through `duck` rather than the map's module: the same joined read
    model, without importing the web package into the MCP server.
    """
    from .duck import as_bool, comparable_sql, furnished_sql, query
    from .yields import furnished_where

    dlat = radius_m / market.M_PER_DEG_LAT
    dlng = dlat / max(abs(math.cos(math.radians(lat))), 0.01)
    where = ["removed_at IS NULL", "lat BETWEEN ? AND ?", "lng BETWEEN ? AND ?"]
    params: list[Any] = [lat - dlat, lat + dlat, lng - dlng, lng + dlng]
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if property_type:
        where.append("property_type = ?")
        params.append(property_type)
    # equivalent mutant: every condition is joined by AND, so any of them can carry this
    # one, and it says nothing more once `kind` is set to something else than a car
    where[-1] += cars.sql(kind)
    only = furnished_where(furnished) if kind == "for_rent" else ""
    # equivalent mutant: SQL keywords and column names are case-insensitive
    conditions = " AND ".join(where)
    rows = query(
        f"""SELECT id, kind, property_type, title, price, surface, rooms, dpe,
                   city, url, first_seen_at, last_seen_at, {furnished_sql()} AS furnished,
                   {comparable_sql()} AS comparable
            FROM lbc.listings WHERE {conditions}{only}
            ORDER BY last_seen_at DESC, id LIMIT {int(limit)}""",
        tuple(params),
    )
    for r in rows:
        r["furnished"] = as_bool(r["furnished"])
    # `pop` first: the column is for the median, not for the ads listed.
    prices = [r["price"] for r in rows if r.pop("comparable") and r.get("price")]
    return {
        "n": len(rows),
        "median_price": round(sorted(prices)[len(prices) // 2]) if prices else None,
        "items": rows,
        # Only within one kind: a median over sales, rents and cars is no price.
        "asking_12m": (_asking_12m(where[1:], params, kind=kind, furnished=furnished,
                                   housing=property_type not in ("land", "parking"))
                       if kind else None),
    }


def _asking_12m(where: list[str], params: list[Any], *, kind: Optional[str] = None,
                furnished: Optional[bool] = None, housing: bool = True) -> dict:
    """Asking prices over the last twelve months, the removed ads included.

    The ads' answer to DVF: what sellers asked around here this year, active or
    gone, where DVF says what buyers paid, a year or more ago. A removed ad's
    last price is an asking price, not a sale; `removed_median_days` says how
    fast they went, from the site's publication date when it is known. A sale whose
    price compares with no other (`duck.comparable_sql`) is counted, not priced.

    Rentals come with `by_furnishing`, or are kept to the side asked for, and
    those of homes within the €/m² band of the yields: a holiday let priced by
    the night is no monthly rent there either. `housing=False` for a garage or
    a plot, which that band does not describe.
    """
    from . import yields
    from .duck import comparable_sql, has_listing_column, query, started_at_sql
    from .store import NO_PHOTO, market_window_sql

    started = started_at_sql()
    comparable = comparable_sql()
    # An ad taken off for want of a photo: its price counts, how fast it went is unknown.
    # equivalent mutant: SQL keywords and column names are case-insensitive
    left = "removed_at IS NOT NULL" + (f" AND check_status IS DISTINCT FROM '{NO_PHOTO}'"
                                       if has_listing_column("check_status") else "")
    # equivalent mutant: SQL keywords are case-insensitive
    conditions = " AND ".join(where)
    rental = kind == "for_rent"
    if rental:
        conditions += yields.furnished_where(furnished)
        if housing:
            # equivalent mutant: SQL keywords and column names are case-insensitive
            conditions += (" AND surface > 0 AND price / surface BETWEEN "
                           f"{yields.RENT_PPSQM_MIN} AND {yields.RENT_PPSQM_MAX}")
    # equivalent mutant: SQL keywords and column names are case-insensitive
    split = ", " + yields.split_columns("CASE WHEN surface > 0 THEN price / surface END") if rental else ""
    # B608: `where` is the fixed fragments of `_cached_listings`, the window and
    # the start column come from module code; every value is bound.
    row = query(
        f"""SELECT count(*) FILTER (WHERE removed_at IS NULL) AS n_active,
                   count(*) FILTER (WHERE removed_at IS NOT NULL) AS n_removed,
                   median(price) FILTER (WHERE {comparable}) AS median_price,
                   median(price / surface) FILTER (WHERE surface > 0 AND {comparable}) AS median_ppsqm,
                   median((removed_at - {started}) / 86400.0)
                       FILTER (WHERE {left}) AS removed_median_days
                   {split}
            FROM lbc.listings
            WHERE {market_window_sql()} AND price > 0 AND {conditions}""",  # nosec B608
        tuple(params),
    )[0]
    if rental:
        row["by_furnishing"] = yields.by_furnishing(row, keep=furnished is None)
        caveat = yields.furnishing_caveat(row["n_active"] + row["n_removed"],
                                          row["by_furnishing"], furnished)
        row["caveats"] = [caveat] if caveat else []
    for k in ("median_price", "median_ppsqm"):
        row[k] = round(row[k]) if row.get(k) is not None else None
    days = row.get("removed_median_days")
    row["removed_median_days"] = round(days, 1) if days is not None else None
    row["basis"] = "asking prices, active ads and ads removed within 12 months"
    return row


async def _resolve_place(
    place: Optional[str], lat: Optional[float], lng: Optional[float],
    insee: Optional[str],
) -> dict:
    """Coordinates, commune name and INSEE code from whatever the caller gave.

    A postal code goes through INSEE rather than the geocoder: "74890" resolves
    to several communes and picking the first silently would answer about the
    wrong village.
    """
    out: dict[str, Any] = {"lat": lat, "lng": lng, "insee": insee,
                           "commune": None, "postal_code": None, "source": None}
    if place and place.strip().isdigit() and len(place.strip()) == 5:
        out["postal_code"] = place.strip()
        communes = await insee_from_postal(place.strip())
        if communes:
            out["insee"] = out["insee"] or communes[0].get("code_insee")
            out["commune"] = communes[0].get("nom_commune")
            out["source"] = "insee_from_postal"
            out["also_matching"] = [c.get("nom_commune") for c in communes[1:]]
        place = out["commune"] or place
    if (lat is None or lng is None) and place:
        gp = await geo_geocode(place)
        if gp:
            out.update(lat=gp.lat, lng=gp.lng,
                       commune=out["commune"] or gp.display_name,
                       source=out["source"] or "geocode")
    return out


async def build(
    *,
    place: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    insee: Optional[str] = None,
    property_type: str = "house",
    surface: Optional[float] = None,
    radius_m: int = DEFAULT_RADIUS_M,
    kind: Optional[str] = "for_sale",
    scrape: bool = False,
    limit: int = 20,
    furnished: Optional[bool] = None,
) -> dict:
    """Assemble the dossier. See the module docstring for the contract.

    `furnished` narrows what is about rents: the yield, and the ads when `kind`
    is `for_rent`. A sale and its DVF prices know no such side."""
    where = await _resolve_place(place, lat, lng, insee)
    if where["lat"] is None or where["lng"] is None:
        return {
            "error": f"could not locate {place!r}",
            "hint": "pass lat/lng, or a commune name the geocoder knows",
        }

    basis = market.basis_for(property_type)
    # The surface the caller said, before the default below replaces it. It is
    # what bounds the sales and what the cadastre check compares; the default
    # (90 m² built, 700 m² land) only labels the answer (see the module docstring).
    asked_surface = surface if surface and surface > 0 else None
    surface = surface or DEFAULT_SURFACE[basis]
    lat_f, lng_f = float(where["lat"]), float(where["lng"])

    jobs = {
        "prices": asyncio.to_thread(
            market.zone_prices, lat_f, lng_f,
            property_type=property_type, radius_m=float(radius_m),
            surface=asked_surface,
        ),
        "risks": _risks(where.get("insee"), lat_f, lng_f, radius_m),
        "pois": _pois(lat_f, lng_f, radius_m),
        "dpe": _dpe(where.get("commune"), where.get("postal_code")),
        "market_stats": ods_market_stats(
            commune=where.get("commune"), property_type=property_type,
        ),
        "cached_listings": asyncio.to_thread(
            _cached_listings, lat_f, lng_f, radius_m,
            property_type if basis != market.BUILT else None, kind, limit, furnished,
        ),
    }
    if where.get("insee"):
        jobs["yield"] = asyncio.to_thread(
            yields.commune_yield, insee=where["insee"], furnished=furnished,
        )
        # From the point of the dossier, not the middle of the commune.
        jobs["living"] = asyncio.to_thread(living.commune, where["insee"], lat_f, lng_f)
    if scrape:
        # The only paid branch, and only on request: ~0.0015 $/page.
        jobs["live_listings"] = _live_search(
            where, property_type, kind, limit,
            furnished=furnished if kind == "for_rent" else None,
        )

    parcel_skipped = None
    if basis == market.LAND:
        if lat is not None and lng is not None:
            jobs["parcel"] = parcel_mod.land_report(
                lat_f, lng_f, insee=where.get("insee"), surface=asked_surface,
            )
        else:
            parcel_skipped = PARCEL_SKIPPED_NO_EXACT_POINT

    settled = await asyncio.gather(*(
        _guard(k, c, TIMEOUT_S * FANOUT_TIMEOUT_FACTOR if k in FANOUT_BLOCKS else None)
        for k, c in jobs.items()))

    prices = next((p for name, p, err in settled
                   if name == "prices" and err is None), None) or {}
    # A band that was asked for and then dropped for lack of sales is said aloud.
    dropped = None
    if asked_surface and prices.get("surface_target") and not prices.get("surface_filtered"):
        dropped = market.surface_bounds(asked_surface)

    out: dict[str, Any] = {
        "location": where,
        "property_type": property_type,
        "basis": basis,
        "unit": market.UNIT_LABEL[basis],
        "radius_m": radius_m,
        "surface_assumed": surface or None,
        # The surface the sales were bounded on, or None when they were not.
        "prices_bounded_on_m2": (prices.get("surface_target")
                                 if prices.get("surface_filtered") else None),
        # Filled in once the blocks are known; declared here to keep the key order.
        "read_this_first": [],
        "sources": {},
    }
    for name, payload, error in settled:
        if error:
            out["sources"][name] = {"ok": False, "error": error}
            continue
        out["sources"][name] = {"ok": True}
        out[name] = payload.model_dump() if hasattr(payload, "model_dump") else payload
    if parcel_skipped:
        out["parcel"] = {"skipped": parcel_skipped}
    out["read_this_first"] = _notes(basis, where, parcel=out.get("parcel"),
                                 band_dropped=dropped)
    out["cost"] = ("1 fetch leboncoin (~0,0015 $)" if scrape
                   else "0 — aucune requête payante")
    return out


async def _live_search(where: dict, property_type: str, kind: Optional[str],
                       limit: int, furnished: Optional[bool] = None) -> dict:
    """One paid page of leboncoin for this zone, indexed on the way in."""
    from . import search_index
    from .adapters import registry

    filters: dict[str, Any] = {"kind": kind or "for_sale",
                              "property_type": property_type}
    if furnished is not None:
        filters["furnished"] = furnished
    if where.get("postal_code"):
        filters["zipcode"] = where["postal_code"]
    elif where.get("commune"):
        filters["city"] = where["commune"]
    sr = await registry.get("leboncoin").search(filters=filters, limit=limit)
    await search_index.index(sr, filters)
    return {
        "n": len(sr.listings),
        "items": [
            {"title": lst.title, "url": lst.url,
             "price": lst.price.amount if lst.price else None}
            for lst in sr.listings
        ],
    }


# What the zoning cannot settle, said once for every answered land. The
# certificat d'urbanisme stays the last word in the note.
_CU_CAVEAT = (
    "Le certificat d'urbanisme reste le seul document qui engage la mairie : le PLU "
    "peut être en révision, la parcelle peut être grevée de servitudes, et une zone U "
    "n'est pas une garantie de viabilisation."
)


def _fr_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{day}/{month}/{year}"


def _zoning_sentence(zoning: dict) -> str:
    """What the zoning says at the point, in one French sentence, then the caveat."""
    if zoning.get("document") is None:
        why = zoning.get("explanation", "")
        head = "constructibilité NON vérifiée : " + why[:1].lower() + why[1:]
    else:
        source = [zoning["document"]]
        if zoning.get("zone"):
            source.append(f"zone {zoning['zone']}")
        if zoning.get("approved"):
            source.append("approuvé le " + _fr_date(zoning["approved"]))
        head = (f"constructibilité : {zoning['constructibility']} ({', '.join(source)}). "
                f"{zoning.get('explanation', '')}")
    return f"{head} {_CU_CAVEAT}"


def _land_notes(parcel: Optional[dict]) -> list[str]:
    """The two land caveats, worded for what the cadastre and the zoning answered.

    `parcel` is the dossier's `parcel` block. Without an answer (not asked because
    the point is not exact, or the source failed), constructibility stays
    unverified and the surface is the ad's, as before this lookup existed.
    """
    if not parcel or "zoning" not in parcel:
        return [
            "constructibilité NON vérifiée : le PLU et la carte communale ne sont lus "
            "que sur un point exact (lat/lng de la parcelle). Le certificat "
            "d'urbanisme de la mairie est la seule source qui tranche.",
            "la surface d'un terrain vient de l'annonce, jamais du cadastre.",
        ]
    cadastre = parcel.get("parcel")
    notes = [_zoning_sentence(parcel["zoning"])]
    if "surface_check" in parcel:
        notes.append("la surface vient de l'annonce, pas du cadastre. "
                     + parcel["surface_check"]["explanation"])
    elif cadastre and cadastre.get("contenance_m2"):
        notes.append("la surface vient de l'annonce, pas du cadastre : la parcelle "
                     f"{cadastre.get('idu')} fait {cadastre['contenance_m2']} m² au cadastre. "
                     "Rien n'a été comparé : passer `surface` pour contrôler l'annonce.")
    else:
        notes.append("la surface vient de l'annonce, jamais du cadastre : aucune "
                     "contenance cadastrale à ce point.")
    return notes


def _notes(basis: str, where: dict, parcel: Optional[dict] = None,
           band_dropped: Optional[tuple[float, float]] = None) -> list[str]:
    """What this dossier cannot tell you. First, because it is what gets
    forgotten once there are numbers on the screen."""
    notes = []
    if basis == market.LAND:
        notes += _land_notes(parcel)
        notes.append("viabilisation, servitudes et bornage ne sont dans aucune donnée "
                     "ouverte ici.")
    if basis == market.UNIT:
        notes.append("un garage se compare au prix entier : le €/m² d'un box "
                     "de 12 m² n'est pas un prix négociable.")
    if band_dropped:
        lo, hi = band_dropped
        notes.append(f"trop peu de ventes entre {lo:.0f} et {hi:.0f} m² : "
                     "prix sur toutes surfaces.")
    notes.append("les prix DVF sont des ventes signées (2 à 5 ans d'historique "
                 "selon la base locale) ; les annonces sont des prix demandés.")
    if where.get("also_matching"):
        notes.append("ce code postal couvre plusieurs communes ("
                     + ", ".join(str(c) for c in where["also_matching"][:4])
                     + ") : le dossier porte sur la première.")
    return notes
