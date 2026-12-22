"""`/api/v1/notifications` — what the alert worker found for you (lot 9).

Written by `arpent-worker`, read and marked read here. Like the rest of `/me`,
every query filters on the session's user: there is no way to name someone
else's notification (T4).
"""
from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.orm import Session

from ... import cars
from ...appdb.db import get_db
from ...appdb.models import Favorite, Notification, SavedSearch, User, now
from ..auth import current_user
from ..schemas import ApiError, NotificationOut, NotificationsOut, NotificationsRead

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"],
                   responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
SHOWN = 100


def _shown(db: Session, user_id: str) -> list[ColumnElement[bool]]:
    """This person's notifications, minus those about cars while they are switched off:
    from a car search, or about a car kept in the favourites. The rows stay, unread ones
    too, so a badge never counts something the page does not show."""
    shown: list[ColumnElement[bool]] = [Notification.user_id == user_id]
    if cars.enabled():
        return shown
    searches = [s.id for s in db.scalars(select(SavedSearch).where(SavedSearch.user_id == user_id))
                if cars.hidden_search(s.query)]
    if searches:
        shown.append(or_(Notification.search_id.is_(None), Notification.search_id.not_in(searches)))
    saved = [f.listing_id for f in db.scalars(select(Favorite).where(Favorite.user_id == user_id))
             if cars.hidden(json.loads(f.snapshot).get("kind"))]
    if saved:
        shown.append(Notification.listing_id.not_in(saved))
    return shown


def _unread(db: Session, shown: list[ColumnElement[bool]]) -> int:
    return db.scalar(select(func.count()).select_from(Notification).where(
        *shown, Notification.read_at.is_(None))) or 0


def out(n: Notification) -> NotificationOut:
    return NotificationOut(id=n.id, kind=n.kind,  # type: ignore[arg-type]
                           listing_id=n.listing_id, title=n.title, detail=n.detail,
                           search_id=n.search_id, search_name=n.search_name,
                           created_at=n.created_at, read=n.read_at is not None)


@router.get("", response_model=NotificationsOut)
def list_notifications(db: DB, user: CurrentUser,
                       unread_only: Annotated[bool, Query()] = False) -> Any:
    """Les 100 dernières, et le nombre de non lues (le badge de la barre latérale)."""
    shown = _shown(db, user.id)
    stmt = select(Notification).where(*shown)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = db.scalars(stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
                      .limit(SHOWN))
    return NotificationsOut(unread=_unread(db, shown), items=[out(n) for n in rows])


# 400 = a body that is not JSON at all, refused before validation.
@router.post("/read", response_model=NotificationsOut, responses={400: {"model": ApiError}})
def mark_read(body: NotificationsRead, db: DB, user: CurrentUser) -> Any:
    """Marque comme lues celles de `ids`, ou toutes."""
    stmt = update(Notification).where(*_shown(db, user.id), Notification.read_at.is_(None))
    if body.ids is not None:
        stmt = stmt.where(Notification.id.in_(body.ids))
    db.execute(stmt.values(read_at=now()))
    db.commit()
    return list_notifications(db, user)
