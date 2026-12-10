"""The map's finest choropleth: sale prices by cadastral section.

« 33063000HT » is INSEE 33063, prefix 000, section HT. Each section in the
visible box is drawn with its real outline (Etalab cadastre) and coloured by
the median €/m² of the dwellings sold inside it, in six quantile classes like
the commune map.

Both halves — the medians and the outlines — are built offline by
`docker/dvf/build_sections.py`, next to the H3 grid; nothing here downloads.
A DVF file built before that step has neither table: the answer then says
`available: false` instead of failing, and the page keeps its commune map.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import duckdb

from ..duck import query
from ..web import data

log = logging.getLogger(__name__)

# A section is a few dozen hectares in a city: past ~half a degree the box
# holds thousands of them, unreadable at that zoom and heavy to ship.
MAX_SPAN_DEG = 0.6
SECTION_LIMIT = 3000

KINDS = ("all", "apartment", "house")

_SECTIONS_SQL = """
SELECT s.code, s.code_commune, s.prefixe, s.section, s.geometry, s.lat, s.lng,
       a.commune, a.n, a.p25_ppsqm, a.median_ppsqm, a.p75_ppsqm, a.last_year
FROM cadastre_sections s
JOIN dvf_sections a ON a.code = s.code AND a.kind = ?
WHERE s.e >= ? AND s.w <= ? AND s.n >= ? AND s.s <= ?
ORDER BY a.n DESC, s.code
LIMIT ?
"""


def _empty(kind: str, *, too_wide: bool = False, available: bool = True) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": [], "breaks": [], "kind": kind,
            "too_wide": too_wide, "truncated": False, "available": available,
            "value_kind": "section_median"}


def sections(bbox: tuple[float, float, float, float], kind: str = "all") -> dict[str, Any]:
    """FeatureCollection of the sections in the box, with the legend's breaks.

    `value` is the section's median €/m² for `kind`; P25/P75 and the number of
    sales ride along so a tooltip can say how much the median rests on.
    """
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    w, s, e, n = bbox
    if e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
        return _empty(kind, too_wide=True)
    try:
        rows = query(_SECTIONS_SQL, (kind, w, e, s, n, SECTION_LIMIT))
    except duckdb.CatalogException as exc:
        # Tables absent: the DVF file predates build_sections.py.
        log.info("map sections unavailable: %s", exc)
        return _empty(kind, available=False)
    features = [_feature(r) for r in rows]
    return {
        "type": "FeatureCollection", "features": features,
        "breaks": data.quantile_breaks([f["properties"]["value"] for f in features]),
        "kind": kind, "too_wide": False, "truncated": len(features) >= SECTION_LIMIT,
        "available": True, "value_kind": "section_median",
    }


def _feature(r: dict) -> dict[str, Any]:
    return {
        "type": "Feature", "id": r["code"],
        "geometry": json.loads(r["geometry"]),
        "properties": {
            "code": r["code"], "code_commune": r["code_commune"], "commune": r["commune"],
            "prefixe": r["prefixe"], "section": r["section"],
            "label": section_label(r["commune"], r["section"], r["prefixe"]),
            "value": _round(r["median_ppsqm"]), "p25": _round(r["p25_ppsqm"]),
            "p75": _round(r["p75_ppsqm"]), "sales": int(r["n"]),
            "last_year": r["last_year"], "lat": r["lat"], "lng": r["lng"],
        },
    }


def section_label(commune: Optional[str], section: Optional[str], prefixe: Optional[str]) -> str:
    """« Bordeaux · section HT », with the prefix when it is not the usual 000
    (a commune merged into another keeps its old sections under a prefix)."""
    name = commune or "Commune inconnue"
    sec = section or "?"
    if prefixe and prefixe != "000":
        return f"{name} · section {prefixe} {sec}"
    return f"{name} · section {sec}"


def _round(v: Optional[float]) -> Optional[float]:
    return round(v) if v is not None else None
