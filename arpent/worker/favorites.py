"""« Annonce retirée », « Baisse de prix » : the news of the ads people kept in
their favourites.

**Removed** (`notify_gone`): read after each liveness pass (arpent/liveness.py),
but it does not care who removed the ad: the photo check, the refresh's sweep or
anything else that sets `removed_at`.

**Cheaper** (`notify_drops`): read after the saved searches' alerts, from the same
`price_cuts` view, whoever re-read the price (worker/prices.py, the indexer, a
search). Only an ad's latest move counts, and only when it is a drop: a drop
already followed by a raise is no longer true. A raise is not notified, nor a
price of 1 €: it stands for no price at all.

No watermark: every pass looks back `LOOKBACK_DAYS`, and the notification's
uniqueness `(user, kind, listing, event_at)` keeps a second look from notifying
twice. A drop the person already heard of from a saved search or the veille IA
is not told again. What happened before the ad was put in the favourites is not
news to its owner, and is skipped.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import cars, store
from ..appdb.models import Favorite, Notification
from ..scoring import SYMBOLIC_PRICE
from .alerts import SETTLE_S, euros, percent

log = logging.getLogger(__name__)

KIND = "gone"
DROP = "price_drop"
SEARCH_NAME = "Favoris"
LOOKBACK_DAYS = 7
DAY_S = 86400
_CHUNK = 500  # ids per IN (...): far under SQLite's bound on parameters
_REMOVED_SQL = ("SELECT id, title, price, city, posted_at, first_seen_at, removed_at "
                "FROM listings WHERE removed_at >= ? AND id IN ({ph})")
_MOVES_SQL = ("SELECT c.listing_id, l.title, l.city, c.old_price, c.new_price, c.cut_abs, c.cut_pct, "
              "c.new_price_first_seen_at AS cut_at "
              "FROM price_cuts c JOIN listings l ON l.id = c.listing_id "
              "WHERE l.removed_at IS NULL AND c.listing_id IN ({ph}) "
              "AND c.new_price_first_seen_at <= ?")


def whose(items: list[Notification]) -> str:
    """What a digest says its news are about: « vos favoris », « vos recherches »…"""
    kept = {n.search_id is None and n.search_name == SEARCH_NAME for n in items}
    if kept == {True}:
        return "vos favoris"
    return "vos favoris et vos recherches" if True in kept else "vos recherches"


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


def _drops(ids: list[str], since: int, until: int) -> dict[str, dict[str, Any]]:
    """id → its latest price move, when that is a drop inside the window."""
    out: dict[str, dict[str, Any]] = {}
    with store._connect(store._DEFAULT_PATH) as conn:
        # equivalent mutant: a step of 1 reads overlapping chunks into the same dict
        for i in range(0, len(ids), _CHUNK):
            chunk = ids[i:i + _CHUNK]
            # equivalent mutant: SQL keywords and column names are case-insensitive
            sql = _MOVES_SQL.format(ph=",".join("?" * len(chunk))) + cars.sql() + " ORDER BY cut_at"
            # Oldest first: the last one read for an ad is its latest.
            for row in map(dict, conn.execute(sql, (*chunk, until))):
                out[row["listing_id"]] = row
    return {lid: r for lid, r in out.items()
            # equivalent mutant: the view only holds moves, none of them of 0 €
            if r["cut_abs"] > 0 and r["new_price"] > SYMBOLIC_PRICE and r["cut_at"] >= since}


def drop_detail(row: dict[str, Any]) -> str:
    """« −5,2 % : 289 000 € → 274 000 € · Annecy », as a saved search says it."""
    place = f" · {row['city']}" if row.get("city") else ""
    return (f"−{percent(row['cut_pct'])} % : {euros(row['old_price'])} → "
            f"{euros(row['new_price'])}{place}")[:300]


def notify_drops(db: Session, now: Optional[int] = None) -> int:
    """One notification per person and favourite that got cheaper; returns how
    many. The window ends `SETTLE_S` ago, like the saved searches' own: a search
    matching the ad is then the one that tells it, by e-mail if so asked."""
    t = now if now is not None else int(time.time())
    favs = db.execute(select(Favorite.user_id, Favorite.listing_id, Favorite.created_at)).all()
    if not favs:
        return 0
    drops = _drops(sorted({f.listing_id for f in favs}), t - LOOKBACK_DAYS * DAY_S, t - SETTLE_S)
    if not drops:
        return 0
    seen = {(u, lid, at) for u, lid, at in db.execute(
        select(Notification.user_id, Notification.listing_id, Notification.event_at).where(
            # equivalent mutant: naming the ads only spares reading the other notifications
            Notification.kind.in_((DROP, "ai_pick")), Notification.listing_id.in_(drops)))}
    added = 0
    for f in favs:
        row = drops.get(f.listing_id)
        if row is None or f.created_at >= row["cut_at"]:
            continue
        if (f.user_id, f.listing_id, int(row["cut_at"])) in seen:
            continue
        db.add(Notification(user_id=f.user_id, kind=DROP,
                            listing_id=f.listing_id, event_at=int(row["cut_at"]),
                            title=str(row.get("title") or "")[:200], detail=drop_detail(row),
                            search_name=SEARCH_NAME))
        added += 1
    db.commit()
    return added
