"""« Prix d'offre conseillé » of one ad: reads what `arpent.offer` needs.

The ad, its asking prices and the sales around it come from the local files:
free, offline, nothing scraped. The method is in `arpent/offer.py`.
"""
from __future__ import annotations

import time
from typing import Any, Optional

from .. import cars, market, offer, store
from ..duck import has_listing_column, query
from .cache_search import price_levels

_COLUMNS = """id, kind, property_type, surface, price, dpe, seller_kind, title, description,
              lat, lng, first_seen_at, removed_at"""


def locate(listing_id: str) -> Optional[dict]:
    """The listing's own fields, or None when it is not cached."""
    posted = "posted_at" if has_listing_column("posted_at") else "NULL AS posted_at"
    rows = query(f"SELECT {_COLUMNS}, {posted} FROM lbc.listings WHERE id = ?{cars.sql()}",  # nosec B608 — fixed fragments
                 (listing_id,))
    return rows[0] if rows else None


def build(row: dict, works: Optional[float] = None, now: Optional[float] = None) -> dict[str, Any]:
    """The offer for one row from `locate`, or the reason there is none.

    The sales are read directly rather than through `web.ranking`, which turns a
    failed read into « no market »: the page would then blame too few sales,
    which is a different and false answer.
    """
    now = time.time() if now is None else now
    local = None
    if offer.unsupported(row) is None:
        spot = market.Candidate(row["id"], row["lat"], row["lng"], row.get("surface") or 0.0)
        local = market.local_markets_sync(
            [spot], property_type=row.get("property_type")).get(row["id"])
    return {"listing_id": row["id"], **offer.advise(
        row, local, levels=price_levels(row["id"]),
        days_online=store.days_online(row, now), works=works, now=now)}


def find(listing_id: str, works: Optional[float] = None) -> Optional[dict[str, Any]]:
    """`build` for a listing id; None when it is not cached."""
    row = locate(listing_id)
    return None if row is None else build(row, works)
