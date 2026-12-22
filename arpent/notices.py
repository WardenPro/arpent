"""Which notifications a person is shown while cars are switched off (arpent/cars.py).

One rule for the page, its badge, the e-mail digest and the push messages, so
none of them counts or sends what another one hides. The rows are never deleted.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Iterable

import duckdb
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from . import cars
from .appdb.models import Favorite, Notification, SavedSearch
from .tools import cache_search

log = logging.getLogger(__name__)

# Ads whose kind is looked up in listings.db, the latest first: far more than the page shows.
LOOKED_UP = 1000


def _car_ads(db: Session, user_id: str) -> set[str]:
    """The cars among the ads notified without a search: it was deleted since, or there
    was none. Only listings.db still knows; when it cannot be read, none is hidden."""
    latest = select(Notification.listing_id).where(
        Notification.user_id == user_id, Notification.search_id.is_(None),
    ).group_by(Notification.listing_id).order_by(func.max(Notification.id).desc()).limit(LOOKED_UP)
    ids = list(db.scalars(latest))
    try:
        return cache_search.car_ids(ids)
    except (OSError, RuntimeError, duckdb.Error) as e:
        log.warning("notifications: kinds of ads not read: %s", type(e).__name__)
        return set()


def shown(db: Session, user_id: str) -> list[ColumnElement[bool]]:
    """This person's notifications, minus those about cars while they are switched off:
    from a car search, about a car kept in the favourites, or about an ad listings.db
    says is a car. Unread ones stay unread, for the day cars come back."""
    out: list[ColumnElement[bool]] = [Notification.user_id == user_id]
    if cars.enabled():
        return out
    searches = [s.id for s in db.scalars(select(SavedSearch).where(SavedSearch.user_id == user_id))
                if cars.hidden_search(s.query)]
    if searches:
        out.append(or_(Notification.search_id.is_(None), Notification.search_id.not_in(searches)))
    ads = {f.listing_id for f in db.scalars(select(Favorite).where(Favorite.user_id == user_id))
           if cars.hidden(json.loads(f.snapshot).get("kind"))}
    ads |= _car_ads(db, user_id)
    if ads:
        out.append(Notification.listing_id.not_in(ads))
    return out


def to_send(db: Session, rows: Iterable[Notification], sent: str) -> dict[str, list[Notification]]:
    """The notifications to send, by person. One about a car while they are switched off
    is marked as `sent` (the column) without being sent: it must not go out late, in
    bulk, if cars come back. The caller's session is committed when that happens."""
    by_user: dict[str, list[Notification]] = defaultdict(list)
    for n in rows:
        by_user[n.user_id].append(n)
    if cars.enabled():
        return by_user
    kept: dict[str, list[Notification]] = {}
    dropped = 0
    for user_id, items in by_user.items():
        visible = set(db.scalars(select(Notification.id).where(
            # equivalent mutant: naming the rows only spares reading the others of this person
            *shown(db, user_id), Notification.id.in_([n.id for n in items]))))
        for n in items:
            if n.id not in visible:
                setattr(n, sent, True)
                dropped += 1
        if left := [n for n in items if n.id in visible]:
            kept[user_id] = left
    if dropped:
        db.commit()
        log.info("notifications: %d about cars left unsent (%s)", dropped, sent)
    return kept
