"""The map's « Gares et écoles » layer: the reference the proximity search uses.

The points are the stations and schools `docker/dvf/build_pois.py` wrote into
the DVF file — the very ones each ad's stored distance was measured to, so
what the map shows and what the filter counted agree. A DVF file built before
that step has neither table: the answer says `available: false`.
"""
from __future__ import annotations

import logging
from typing import Any

import duckdb

from ..duck import query

log = logging.getLogger(__name__)

# A town's worth: past this the box holds thousands of schools, unreadable as
# pins at that zoom and heavy to ship.
MAX_SPAN_DEG = 0.3
LIMIT = 1500

# One pin per school, its levels together: a primary school is one building
# with a maternelle and an élémentaire, stored as two rows.
_SQL = """
SELECT 'station' AS kind, name, lat, lng, []::VARCHAR[] AS levels, NULL::BOOLEAN AS public
FROM ref_stations
WHERE lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
UNION ALL
SELECT 'school' AS kind, any_value(name) AS name, any_value(lat) AS lat,
       any_value(lng) AS lng, list(DISTINCT level ORDER BY level) AS levels,
       any_value(public) AS public
FROM ref_schools
WHERE lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
GROUP BY coalesce(uai, concat(name, lat, lng))
ORDER BY kind DESC, name
LIMIT ?
"""


def pois(bbox: tuple[float, float, float, float]) -> dict[str, Any]:
    """Stations first, then schools, in the box; `truncated` past `LIMIT`."""
    w, s, e, n = bbox
    out: dict[str, Any] = {"places": [], "too_wide": False, "truncated": False,
                           "available": True}
    if e - w > MAX_SPAN_DEG or n - s > MAX_SPAN_DEG:
        return {**out, "too_wide": True}
    try:
        rows = query(_SQL, (s, n, w, e, s, n, w, e, LIMIT + 1))
    except duckdb.CatalogException as exc:
        log.info("map pois unavailable: %s", exc)
        return {**out, "available": False}
    places = [{"kind": r["kind"], "name": r["name"] or "", "lat": float(r["lat"]),
               "lng": float(r["lng"]), "levels": list(r["levels"] or []),
               "public": r["public"]} for r in rows[:LIMIT]]
    return {**out, "places": places, "truncated": len(rows) > LIMIT}
