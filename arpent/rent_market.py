"""What homes like a rental ad let for: around it, in its commune, in its department.

The detail page of a rental used to show DVF: notarial *sales*, which say
nothing to someone looking for a place to rent. This is its counterpart, read
from the rental ads we hold, and in the unit a tenant reasons in: the monthly
rent of a dwelling of comparable size, never a price per m².

Comparable means the same type of property and, when the ad states its
surface, one within `market.DEFAULT_SURFACE_BAND` of it. Ads that left the
site still count for a year (`store.market_window_sql`), as they do in the
yields: they are rents someone asked for.

These are asking rents, with or without charges: the ads do not say it
reliably, so the page has to. A furnished home rents for more than the same one
empty: the headline figures are those of every rental, and `by_furnishing`
gives each side its own median. Many ads do not say which they are, and those
are counted in neither.
"""
from __future__ import annotations

import logging
import statistics
from typing import Any, Optional

from . import market, rents, yields
from .duck import as_bool, commune_key, commune_match, furnished_sql, query
from .store import market_window_sql

log = logging.getLogger(__name__)

# The circle around the ad widens until it holds enough rentals to read a
# median from; the widest is about a town and its suburbs.
RADII_M = (1_000, 2_000, 5_000)
ENOUGH = 5
# The rentals listed one by one, nearest first.
SHOWN = 15

HOMES = ("apartment", "house")


def _place(listing_id: str) -> Optional[str]:
    # equivalent mutant: SQL keywords and column names are case-insensitive
    rows = query("SELECT department FROM lbc.listings WHERE id = ?", (listing_id,))
    return rows[0]["department"] if rows else None


def _comparables(row: dict, department: Optional[str]) -> list[dict]:
    """The rentals like `row` in its department or its widest circle, nearest
    first; those without a position last."""
    # equivalent mutant: SQL keywords and column names are case-insensitive
    where = [f"kind IN {yields.RENTAL_KINDS}", market_window_sql(), "id <> ?", "price > 0"]
    params: list[Any] = [row["id"]]
    ptype, surface = row.get("property_type"), row.get("surface")
    if ptype:
        # equivalent mutant: SQL keywords and column names are case-insensitive
        where.append("property_type = ?")
        params.append(ptype)
    else:
        where.append(f"property_type IN {HOMES}")
    if surface:
        # equivalent mutant: SQL keywords and column names are case-insensitive
        where.append("surface BETWEEN ? AND ?")
        params.extend(market.surface_bounds(surface))
    if ptype is None or ptype in HOMES:
        # A nightly let priced by the month, or a parking filed as a flat.
        where.append(f"(surface IS NULL OR surface <= 0 OR price / surface "
                     f"BETWEEN {yields.RENT_PPSQM_MIN} AND {yields.RENT_PPSQM_MAX})")

    lat, lng = row.get("lat"), row.get("lng")
    # equivalent mutant: SQL keywords and column names are case-insensitive
    distance, near = "NULL::DOUBLE", "FALSE"
    near_params: list[Any] = []
    if lat is not None and lng is not None:
        distance = market.distance_sql(float(lat), float(lng))
        dlat, dlng = market.bbox_degrees(lat, RADII_M[-1])
        # equivalent mutant: SQL keywords and column names are case-insensitive
        near = "(d.latitude BETWEEN ? AND ? AND d.longitude BETWEEN ? AND ?)"
        near_params = [lat - dlat, lat + dlat, lng - dlng, lng + dlng]
    # equivalent mutant: no commune is named "XXXX", and an ad without a city has no commune line
    city = commune_key(row.get("city") or "")
    # equivalent mutant: SQL keywords and column names are case-insensitive
    same_city = commune_match("city")
    # equivalent mutant: SQL keywords and column names are case-insensitive
    like_it = " AND ".join(where)
    rows = query(
        f"""WITH d AS (
                SELECT id, price, surface, rooms, city, department, removed_at,
                       {furnished_sql()} AS furnished,
                       lat AS latitude, lng AS longitude
                FROM lbc.listings WHERE {like_it}
            )
            SELECT id, price, surface, rooms, city, removed_at, furnished, {distance} AS dist_m,
                   coalesce(department = ?, FALSE) AS in_department,
                   coalesce(department = ? AND {same_city}, FALSE) AS in_commune
            FROM d WHERE department = ? OR {near}
            ORDER BY dist_m NULLS LAST, id""",
        (*params, department, department, city, city, department, *near_params),
    )
    for r in rows:
        r["furnished"] = as_bool(r["furnished"])
    return rows


def _side(rows: list[dict], furnished: bool) -> dict:
    """The rentals of `rows` announced as `furnished`: their count, and their
    median rent from `yields.MIN_RENTS` ads up."""
    asked = [r["price"] for r in rows if r["furnished"] is furnished]
    enough = len(asked) >= yields.MIN_RENTS
    return {"n": len(asked), "median": round(statistics.median(asked)) if enough else None}


def _summary(scope: str, rows: list[dict], **place: Any) -> dict:
    """One line of the table: how many rentals, their median rent and the
    range half of them sit in — neither under `yields.MIN_RENTS` ads — then
    the furnished and the unfurnished ones apart."""
    asked = [r["price"] for r in rows]
    out: dict[str, Any] = {"scope": scope, "n": len(asked), "median": None,
                           "p25": None, "p75": None, **place,
                           "by_furnishing": {"furnished": _side(rows, True),
                                             "unfurnished": _side(rows, False)}}
    if len(asked) >= yields.MIN_RENTS:
        p25, median, p75 = statistics.quantiles(asked, method="inclusive")
        out.update(median=round(median), p25=round(p25), p75=round(p75))
    return out


def _reference(row: dict, department: Optional[str]) -> Optional[dict]:
    """The « Carte des loyers » estimate for this very dwelling, or None: it
    covers homes of a known surface, and a DVF file may be built without it.

    A furnished ad is set beside a furnished rent (the model's, raised by the
    premium, without interval); any other beside the model's unfurnished one."""
    ptype, surface = row.get("property_type"), row.get("surface")
    if ptype not in HOMES or not surface:
        return None
    furnished = row.get("furnished") is True
    try:
        found = rents.estimate(insee=row.get("insee_code"), city=row.get("city"),
                               department=department, property_type=ptype,
                               rooms=row.get("rooms"), surface=surface, furnished=furnished)
    except Exception as e:  # noqa: BLE001 — an optional reference, never a crash
        log.warning("rents reference failed: %s: %s", type(e).__name__, e)
        return None
    estimate = found.get("estimate")
    if estimate is None:
        return None
    return {"commune": found["commune"], "year": found["year"],
            "rent": estimate["rent_monthly"], "low": estimate["low"], "high": estimate["high"],
            "furnished": furnished,
            "premium_pct": found["premium"]["pct"] if furnished else None}


def around(row: dict) -> dict:
    """The rents to set beside the rental ad `row` (a `lbc.listings` row, its
    `furnished` read as true, false or None)."""
    department = _place(row["id"])
    found = _comparables(row, department)
    summaries = []
    nearby: list[dict] = []
    if row.get("lat") is not None and row.get("lng") is not None:
        for radius in RADII_M:
            # equivalent mutant: a computed distance is never exactly the radius
            nearby = [r for r in found if r["dist_m"] is not None and r["dist_m"] <= radius]
            if len(nearby) >= ENOUGH:
                break
        summaries.append(_summary("nearby", nearby, radius_m=radius))
    if row.get("city"):
        summaries.append(_summary("commune", [r for r in found if r["in_commune"]],
                                  name=row["city"]))
    if department:
        summaries.append(_summary("department", [r for r in found if r["in_department"]],
                                  name=department))
    surface = row.get("surface")
    return {
        "furnished": row.get("furnished"),
        "surface_band": [round(b) for b in market.surface_bounds(surface)] if surface else None,
        "summaries": summaries,
        "nearby": [{k: r[k] for k in ("id", "price", "surface", "rooms", "city",
                                      "furnished", "removed_at", "dist_m")} for r in nearby[:SHOWN]],
        "reference": _reference(row, department),
    }
