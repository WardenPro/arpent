"""« Annonce retirée » : the ads people kept in their favourites that left the site.

Read after each liveness pass (arpent/liveness.py), but it does not care who
removed the ad: the photo check, the refresh's sweep or anything else that sets
`removed_at`. No watermark: every pass looks back `LOOKBACK_DAYS`, and the
notification's uniqueness `(user, kind, listing, event_at = removed_at)` keeps
a second look from notifying twice. An ad put in the favourites after it was
removed is not news to its owner, and is skipped.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import cars, store
from ..appdb.models import Favorite, Notification
from .alerts import euros

log = logging.getLogger(__name__)

KIND = "gone"
SEARCH_NAME = "Favoris"
LOOKBACK_DAYS = 7
DAY_S = 86400
_CHUNK = 500  # ids per IN (...): far under SQLite's bound on parameters
_REMOVED_SQL = ("SELECT id, title, price, city, posted_at, first_seen_at, removed_at "
                "FROM listings WHERE removed_at >= ? AND id IN ({ph})")


def favourite_ids(db: Session) -> list[str]:
    """Every listing someone has in their favourites: the photo check's priority."""
    return list(db.scalars(select(Favorite.listing_id).distinct()))


def _removed(ids: list[str], since: int) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    with store._connect(store._DEFAULT_PATH) as conn:
        # equivalent mutant: a step of 1 reads overlapping chunks into the same dict
        for i in range(0, len(ids), _CHUNK):
            chunk = ids[i:i + _CHUNK]
            sql = _REMOVED_SQL.format(ph=",".join("?" * len(chunk))) + cars.sql()
            for row in map(dict, conn.execute(sql, (since, *chunk))):
                out[row["id"]] = row
    return out


def detail(row: dict[str, Any]) -> str:
    """« Retirée après 34 jours en ligne · 320 000 € · Annecy »."""
    parts = []
    days = store.days_online(row)
    if days is not None:
        n = round(days)
        parts.append(f"Retirée après {n} jour{'s' if n > 1 else ''} en ligne")
    else:
        parts.append("Retirée du site")
    if row.get("price"):
        parts.append(f"dernier prix {euros(row['price'])}")
    if row.get("city"):
        parts.append(str(row["city"]))
    return " · ".join(parts)[:300]


def notify_gone(db: Session, now: Optional[int] = None) -> int:
    """One notification per person and removed favourite; returns how many."""
    t = now if now is not None else int(time.time())
    favs = db.execute(select(Favorite.user_id, Favorite.listing_id, Favorite.created_at)).all()
    if not favs:
        return 0
    removed = _removed(sorted({f.listing_id for f in favs}), t - LOOKBACK_DAYS * DAY_S)
    if not removed:
        return 0
    seen = {(u, lid, at) for u, lid, at in db.execute(
        select(Notification.user_id, Notification.listing_id, Notification.event_at).where(
            # equivalent mutant: without the IN, the read is wider but the set it is tested against
            # is the same
            Notification.kind == KIND, Notification.listing_id.in_(removed)))}
    added = 0
    for f in favs:
        row = removed.get(f.listing_id)
        if row is None or f.created_at >= row["removed_at"]:
            continue
        key = (f.user_id, f.listing_id, int(row["removed_at"]))
        if key in seen:
            continue
        db.add(Notification(user_id=f.user_id, kind=KIND,
                            listing_id=f.listing_id, event_at=int(row["removed_at"]),
                            title=str(row.get("title") or "")[:200], detail=detail(row),
                            search_name=SEARCH_NAME))
        added += 1
    db.commit()
    return added
