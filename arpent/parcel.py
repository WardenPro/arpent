"""Cadastral parcel and planning zone at one exact point (API Carto, IGN).

Free, no key, GeoJSON. Four endpoints: the cadastre (`cadastre/parcelle`), and
the Géoportail de l'urbanisme: `gpu/zone-urba` for PLU, PLUi and POS,
`gpu/secteur-cc` for the carte communale, `gpu/municipality` for the RNU check.

Two constraints decide what this module may do:

* **The point must be exact.** A leboncoin ad's position is blurred: the centre
  of its commune, or a point shifted by several hundred metres. The cadastre
  answers for whichever plot lies under the point it is given, usually a
  neighbour's, so comparing that area with the ad's would raise false alarms in
  series. Nothing here looks a point up on anyone's behalf: the coordinates come
  from the caller, and `dossier` passes them on only when it received them.
* **Zoning reports, it does not decide.** It says what the planning document
  says at that point. The certificat d'urbanisme of the mairie is the only
  answer that binds the commune: a PLU can be under revision, and a parcel can
  carry easements that no zone layer shows.

The strings a user reads (`explanation`, notes) are French. Comments and
docstrings are English, like the rest of the package.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
from collections.abc import Awaitable
from typing import Any, Optional, TypeVar

import httpx

from .opendata import with_retry

APICARTO_BASE = os.getenv("ARPENT_APICARTO_BASE", "https://apicarto.ign.fr/api").rstrip("/")
_UA = "arpent/0.1 (+parcel)"
_TIMEOUT = httpx.Timeout(20.0, connect=10.0)

_PARCEL = "/cadastre/parcelle"
_ZONE_URBA = "/gpu/zone-urba"
_SECTEUR_CC = "/gpu/secteur-cc"
_MUNICIPALITY = "/gpu/municipality"

# Hypothesis, not a measurement. Listing areas are typed by hand and rounded, and
# a lot sold out of a division does not have to match the parcel it came from
# exactly. ±15 % is the starting bar, to be tuned on real cases.
SURFACE_TOLERANCE = 0.15

# Carte communale sectors, keyed by the API's `typesect` (CNIG standard for
# cartes communales). Checked against a live answer: a field in the Beauce comes
# back as typesect "03", libelong "Secteur non ouvert à la construction, sauf
# exceptions prévue par la loi". "02" is the sector reserved for activities.
_CC_SECTORS = {
    "01": ("constructible", "Secteur ouvert à la construction de la carte communale."),
    "02": ("constructible",
           "Secteur de carte communale réservé aux activités : le logement n'y est pas "
           "admis en principe, à vérifier."),
    "03": ("non constructible",
           "Secteur non ouvert à la construction de la carte communale : la construction "
           "y est interdite, sauf exceptions prévues par la loi (extension, réfection, "
           "équipements collectifs, exploitation agricole)."),
}


def _geom(lat: float, lng: float) -> str:
    """The point as a GeoJSON Point, longitude first, for the `geom` parameter.

    The API does not reject an inverted pair: it answers for some other place on
    Earth. The bounds are checked here rather than trusted downstream.
    """
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):  # also False for NaN
        raise ValueError(f"point out of range: lat={lat}, lng={lng}")
    return json.dumps({"type": "Point", "coordinates": [lng, lat]}, separators=(",", ":"))


@with_retry
async def _features(path: str, params: dict[str, str]) -> list[dict]:
    """The features of one API Carto call.

    Transport and HTTP errors are raised after `with_retry`'s attempts. The
    caller decides what a failed lookup means; `dossier._guard` turns it into
    one degraded block.
    """
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(f"{APICARTO_BASE}{path}", params=params)
        r.raise_for_status()
        data = r.json()
    return list((data or {}).get("features") or [])


def _area_m2(raw: Any) -> Optional[int]:
    """Cadastral area in m². Absent and 0 both mean "no area": never a divisor."""
    try:
        value = int(float(raw))
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def _approval_date(props: dict) -> Optional[str]:
    """When the planning document was approved, as an ISO date, or None.

    `datappro` is the field meant for it, and in live answers it is mostly null.
    The document id `idurba` ends with the same date by the CNIG convention
    ("75056_PLU_20260616", "28176_CC_20080115"), so it is the fallback.
    """
    direct = _iso_date(props.get("datappro"))
    if direct:
        return direct
    tail = str(props.get("idurba") or "").rsplit("_", 1)[-1]
    return _iso_date(tail)


def _iso_date(raw: Any) -> Optional[str]:
    """`datappro` is "AAAAMMJJ". Anything that is not a real date becomes None."""
    s = str(raw or "")
    if len(s) != 8 or not s.isdigit():
        return None
    try:
        return dt.date(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat()
    except ValueError:
        return None


async def parcel_at(lat: float, lng: float) -> Optional[dict]:
    """The cadastral parcel that contains this exact point, or None.

    None means no parcel there: public domain, water, or outside the cadastre's
    coverage. On a boundary the API can return two parcels; the first is kept.
    """
    features = await _features(_PARCEL, {"geom": _geom(lat, lng)})
    if not features:
        return None
    props = features[0].get("properties") or {}
    return {
        "idu": props.get("idu"),
        "code_insee": props.get("code_insee"),
        "commune": props.get("nom_com"),
        "section": props.get("section"),
        "numero": props.get("numero"),
        "contenance_m2": _area_m2(props.get("contenance")),
    }


async def zoning_at(lat: float, lng: float, insee: Optional[str] = None) -> dict:
    """The planning zone at this exact point.

    Order of evidence: a PLU/PLUi/POS zone, else a carte communale sector, else,
    when the commune is known, the RNU (a commune with neither). Nothing at all
    is "inconnue", never "non constructible": a missing document is not a ban.
    """
    return await _zone_layers(lat, lng) or await _no_plan_reading(insee)


_T = TypeVar("_T")


async def _both(first: Awaitable[_T], second: Awaitable[_T]) -> tuple[_T, _T]:
    """Wait for both sources, then report errors in request order."""
    left, right = await asyncio.gather(first, second, return_exceptions=True)
    if isinstance(left, BaseException):
        raise left
    if isinstance(right, BaseException):
        raise right
    return left, right


async def _zone_layers(lat: float, lng: float) -> Optional[dict]:
    """The PLU zone or carte communale sector under the point, or None.

    Both endpoints are asked at once. A failure in either one raises: an empty
    answer from the working one must not pass for "no plan" while the other
    endpoint, which may hold the plan, is down.
    """
    geom = {"geom": _geom(lat, lng)}
    zone_answer, sector_answer = await _both(
        _features(_ZONE_URBA, geom), _features(_SECTEUR_CC, geom),
    )
    if zone_answer:
        return _plu_reading(zone_answer[0].get("properties") or {})
    if sector_answer:
        return _cc_reading(sector_answer[0].get("properties") or {})
    return None


async def _no_plan_reading(insee: Optional[str]) -> dict:
    """No zone at the point: RNU when the commune says so, else unknown."""
    if insee and await _is_rnu(insee):
        return _rnu_reading()
    return _unknown_reading(insee)


async def _is_rnu(insee: str) -> bool:
    features = await _features(_MUNICIPALITY, {"insee": insee})
    props = (features[0].get("properties") or {}) if features else {}
    return props.get("is_rnu") is True


def _zoning(*, document: Optional[str], zone: Optional[str], zone_type: Optional[str],
            label_long: Optional[str], approved: Optional[str],
            constructibility: str, explanation: str) -> dict:
    return {
        "document": document,
        "zone": zone,
        "zone_type": zone_type,
        "label_long": label_long,
        "approved": approved,
        "constructibility": constructibility,
        "explanation": explanation,
    }


def _plu_reading(props: dict) -> dict:
    """PLU, PLUi and POS come through one endpoint and are all reported as "PLU"."""
    zone_type = str(props.get("typezone") or "").strip() or None
    constructibility, explanation = _plu_constructibility(zone_type)
    return _zoning(
        document="PLU", zone=props.get("libelle"), zone_type=zone_type,
        label_long=props.get("libelong"), approved=_approval_date(props),
        constructibility=constructibility, explanation=explanation,
    )


def _plu_constructibility(zone_type: Optional[str]) -> tuple[str, str]:
    """Matched by prefix, because the API also returns variants (Ah, Nh, AUi...).

    "AU" is tested before "A": "AUc" starts with "A" and is not a farm zone.
    """
    if not zone_type:
        return "inconnue", "Zone sans type : lire le règlement de la zone."
    t = zone_type.upper()
    if t.startswith("AU"):
        sub = zone_type[2:3].lower()  # "c" ouverte, "s" fermée
        if sub == "c":
            return "à urbaniser", ("Zone à urbaniser ouverte (AUc) : constructible sous "
                                   "conditions d'aménagement (opération d'ensemble, réseaux).")
        if sub == "s":
            return "à urbaniser", ("Zone à urbaniser fermée (AUs) : il faut une modification "
                                   "ou une révision du PLU avant de construire.")
        return "à urbaniser", ("Zone à urbaniser (AU) : son régime, ouvert ou fermé, dépend du "
                               "règlement, à vérifier.")
    if t.startswith("U"):
        return "constructible", ("Zone urbaine (U) : en principe constructible, sous réserve "
                                 "du règlement de la zone et des réseaux.")
    if t.startswith(("A", "N")):
        return "non constructible", ("Zone agricole ou naturelle (A ou N) : non constructible "
                                     "en principe ; des exceptions existent (STECAL, annexes, "
                                     "extensions), à vérifier au règlement.")
    return "inconnue", f"Zone « {zone_type} » : type non reconnu, lire le règlement."


def _cc_reading(props: dict) -> dict:
    raw = props.get("typesect")
    sector = None if raw in (None, "") else str(raw).strip().zfill(2)
    constructibility, explanation = _CC_SECTORS.get(
        sector or "",
        ("inconnue", "Secteur de carte communale sans type reconnu : lire le document."),
    )
    return _zoning(
        document="CC", zone=props.get("libelle"), zone_type=sector,
        label_long=props.get("libelong"), approved=_approval_date(props),
        constructibility=constructibility, explanation=explanation,
    )


def _rnu_reading() -> dict:
    return _zoning(
        document="RNU", zone=None, zone_type=None, label_long=None, approved=None,
        constructibility="limitée (RNU)",
        explanation=("Commune au règlement national d'urbanisme : ni PLU ni carte "
                     "communale. On ne construit, en principe, que dans les parties "
                     "déjà urbanisées."),
    )


def _unknown_reading(insee: Optional[str]) -> dict:
    # Without an INSEE code the RNU was never looked at, and the sentence says so.
    if insee:
        why = ("Aucun PLU ni carte communale renvoyé à ce point (le document n'est peut-être "
               "pas numérisé), et la commune n'est pas signalée au RNU.")
    else:
        why = ("Aucun PLU ni carte communale renvoyé à ce point ; le RNU n'a pas été vérifié "
               "faute de code INSEE.")
    return _zoning(
        document=None, zone=None, zone_type=None, label_long=None, approved=None,
        constructibility="inconnue", explanation=why,
    )


def surface_check(announced_m2: Optional[float], cadastral_m2: Optional[float]) -> dict:
    """Announced area against the cadastral one: a signal to verify, never a verdict on the ad.

    A missing or zero area on either side gives "inconnue", and no ratio is
    computed. Within ±SURFACE_TOLERANCE the two agree. Below it the ad shows less
    than the parcel: a floor area typed in place of the land, or a lot cut from a
    larger parcel. Above it: several contiguous parcels sold together, of which
    the ad shows one.
    """
    base: dict[str, Any] = {"announced_m2": announced_m2, "cadastral_m2": cadastral_m2,
                            "ratio": None}
    if not announced_m2 or announced_m2 <= 0:
        return {**base, "verdict": "inconnue",
                "explanation": "Surface annoncée absente : rien à comparer."}
    if not cadastral_m2 or cadastral_m2 <= 0:
        return {**base, "verdict": "inconnue",
                "explanation": "Contenance cadastrale absente ou nulle : contrôle impossible."}

    ratio = announced_m2 / cadastral_m2
    a, c = f"{announced_m2:.0f}", f"{cadastral_m2:.0f}"
    share = f"{round(ratio * 100)} %"
    if abs(ratio - 1) <= SURFACE_TOLERANCE:
        verdict = "cohérente"
        why = (f"L'annonce affiche {a} m², soit {share} de la parcelle ({c} m²) : écart "
               f"dans la tolérance de {SURFACE_TOLERANCE:.0%}.")
    elif ratio < 1:
        verdict = "annonce plus petite que la parcelle"
        why = (f"L'annonce affiche {a} m², soit {share} de la parcelle ({c} m²). Deux causes "
               "typiques : une surface de plancher affichée à la place du terrain, ou un lot "
               "détaché d'une grande parcelle. Signal à vérifier, pas une preuve.")
    else:
        verdict = "annonce plus grande que la parcelle"
        why = (f"L'annonce affiche {a} m², soit {share} de la parcelle ({c} m²). Cause typique : "
               "plusieurs parcelles contiguës vendues ensemble, dont une seule est visible ici. "
               "Signal à vérifier, pas une preuve.")
    return {**base, "ratio": round(ratio, 3), "verdict": verdict, "explanation": why}


async def land_report(lat: float, lng: float, *, insee: Optional[str] = None,
                      surface: Optional[float] = None) -> dict:
    """Parcel, zoning and, when an area is announced, the surface check.

    One exact point in, one block out. It is what `dossier` runs on a land and
    what the `parcel` tool returns. The parcel's own INSEE code feeds the RNU
    check when the caller gave none: the cadastre knows the commune of the point.
    """
    # The parcel and the zone layers do not depend on each other, so they go
    # out together: in series, with retries, they could outlast the dossier's
    # per-source timeout. Only the RNU check needs the parcel's commune, and it
    # is asked only when no zone answered.
    parcel, layers = await _both(parcel_at(lat, lng), _zone_layers(lat, lng))
    zoning = layers or await _no_plan_reading(
        (parcel or {}).get("code_insee") or insee)
    report: dict[str, Any] = {"parcel": parcel, "zoning": zoning}
    if surface is not None:
        report["surface_check"] = surface_check(surface, (parcel or {}).get("contenance_m2"))
    return report
