"""The building under a point: Référentiel national des bâtiments + BDNB.

Two open APIs, no key:

* **RNB** (`rnb-api.beta.gouv.fr`) — the national building register: an id
  (« HVGQ9N7XQHN5 »), the outline, the BAN addresses of its doors, and the
  ids other databases give the same building. It says nothing about how many
  dwellings or floors it has.
* **BDNB** (`api.bdnb.io`, open tier: ~120 requests a minute, no key) — the
  CSTB's building database, which does: `nb_log` (dwellings), `nb_niveau`
  (levels) and `annee_construction`. It is reached through the BDNB id the
  RNB lists, or the RNB id itself when BDNB carries it.

Either can be down; the callers isolate each one (see tools/map_building.py).
Nothing is estimated here: a field BDNB does not fill stays None.
"""
from __future__ import annotations

import os
from typing import Any, Optional

import httpx

from .opendata import with_retry

RNB_BASE = os.getenv("ARPENT_RNB_BASE", "https://rnb-api.beta.gouv.fr/api/alpha").rstrip("/")
BDNB_BASE = os.getenv("ARPENT_BDNB_BASE", "https://api.bdnb.io/v1/bdnb/donnees").rstrip("/")
_UA = "arpent/0.1 (+buildings)"
_TIMEOUT = httpx.Timeout(15.0, connect=8.0)

# The DPE's own construction periods (`periode_construction`), so the
# building sheet speaks the same language as the certificates under it.
PERIODS: list[tuple[int, str]] = [
    (1947, "avant 1948"),
    (1974, "1948-1974"),
    (1977, "1975-1977"),
    (1982, "1978-1982"),
    (1988, "1983-1988"),
    (2000, "1989-2000"),
    (2005, "2001-2005"),
    (2012, "2006-2012"),
    (2021, "2013-2021"),
]


def construction_period(year: Optional[int]) -> Optional[str]:
    if year is None or year <= 0:
        return None
    for last, label in PERIODS:
        if year <= last:
            return label
    return "après 2021"


async def _get(url: str, params: dict[str, Any]) -> Any:
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(url, params=params)
        r.raise_for_status()
        return r.json()


@with_retry
async def rnb_closest(lat: float, lng: float, radius_m: int = 25) -> Optional[dict]:
    """The constructed building nearest to the point within `radius_m`, or None."""
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError(f"point out of range: lat={lat}, lng={lng}")
    data = await _get(f"{RNB_BASE}/buildings/closest/",
                      {"point": f"{lat:.6f},{lng:.6f}", "radius": int(radius_m)})
    results = (data or {}).get("results") or []
    if not results:
        return None
    b = results[0]
    addresses = []
    for a in b.get("addresses") or []:
        label = " ".join(str(x) for x in (a.get("street_number"), a.get("street_rep"),
                                           a.get("street")) if x)
        city = " ".join(str(x) for x in (a.get("city_zipcode"), a.get("city_name")) if x)
        addresses.append({
            "ban_id": a.get("id"),
            "label": ", ".join(x for x in (label, city) if x) or None,
            "insee": a.get("city_insee_code"),
        })
    return {
        "rnb_id": b.get("rnb_id"),
        "status": b.get("status"),
        "distance_m": b.get("distance"),
        "addresses": addresses,
        "bdnb_ids": [e["id"] for e in b.get("ext_ids") or []
                     if e.get("source") == "bdnb" and e.get("id")],
    }


@with_retry
async def bdnb_building(*, rnb_id: Optional[str] = None,
                        bdnb_ids: Optional[list[str]] = None) -> Optional[dict]:
    """Dwellings, levels and construction year of the BDNB building group that
    contains the building, or None when BDNB does not know it."""
    ids = [i for i in (bdnb_ids or []) if i.startswith("bdnb-bc-")]
    group: Optional[str] = None
    if ids:
        rows = await _get(f"{BDNB_BASE}/batiment_construction", {
            "batiment_construction_id": f"in.({','.join(ids[:10])})",
            "select": "batiment_groupe_id", "limit": 1})
        group = (rows[0] or {}).get("batiment_groupe_id") if rows else None
    if group is None and rnb_id:
        rows = await _get(f"{BDNB_BASE}/batiment_construction", {
            "rnb_id": f"eq.{rnb_id}", "select": "batiment_groupe_id", "limit": 1})
        group = (rows[0] or {}).get("batiment_groupe_id") if rows else None
    if group is None:
        return None
    rows = await _get(f"{BDNB_BASE}/batiment_groupe_complet", {
        "batiment_groupe_id": f"eq.{group}",
        "select": "batiment_groupe_id,nb_log,nb_niveau,annee_construction,"
                  "usage_principal_bdnb_open,l_parcelle_id",
        "limit": 1})
    if not rows:
        return None
    row = rows[0] or {}
    year = _int(row.get("annee_construction"))
    return {
        "batiment_groupe_id": group,
        "logements": _int(row.get("nb_log")),
        "niveaux": _int(row.get("nb_niveau")),
        "annee_construction": year,
        "periode": construction_period(year),
        "usage": row.get("usage_principal_bdnb_open") or None,
        "parcelles": list(row.get("l_parcelle_id") or []),
    }


def _int(v: Any) -> Optional[int]:
    try:
        return int(float(v)) if v is not None else None
    except (TypeError, ValueError, OverflowError):
        return None
