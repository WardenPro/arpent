"""`/api/v1/push` — the devices that receive this person's push notifications.

The browser subscribes with the push service (permission asked by the SPA),
then hands the subscription here; the worker sends to it (`worker/push.py`).
Every query filters on the session's user, and an endpoint must be HTTPS on a
known push service: the worker POSTs to it (THREAT_MODEL T27).
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ...appdb.db import get_db
from ...appdb.models import PushSubscription, User
from ...worker import push
from ..auth import current_user
from ..schemas import ApiError, PushKeyOut, PushSubscriptionIn, PushUnsubscribeIn

router = APIRouter(prefix="/api/v1/push", tags=["push"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
MAX_DEVICES = 10


@router.get("", response_model=PushKeyOut)
def key(user: CurrentUser) -> Any:
    """La clé publique VAPID à donner au navigateur ; null quand le push n'est pas configuré."""
    return PushKeyOut(public_key=push.public_key())


@router.post("/subscriptions", status_code=204,
             responses={400: {"model": ApiError}, 409: {"model": ApiError},
                        503: {"model": ApiError}})
def subscribe(body: PushSubscriptionIn, user: CurrentUser, db: DB) -> None:
    """Enregistre cet appareil (ou le reprend, s'il était à quelqu'un d'autre)."""
    if not push.configured():
        raise HTTPException(status_code=503, detail="notifications push non configurées")
    if not push.endpoint_allowed(body.endpoint):
        raise HTTPException(status_code=400, detail="service de notifications inconnu")
    row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if row is None:
        count = db.scalar(select(func.count()).select_from(PushSubscription)
                          .where(PushSubscription.user_id == user.id)) or 0
        if count >= MAX_DEVICES:
            raise HTTPException(status_code=409, detail=f"au plus {MAX_DEVICES} appareils")
        row = PushSubscription(endpoint=body.endpoint)
        db.add(row)
    row.user_id, row.p256dh, row.auth = user.id, body.keys.p256dh, body.keys.auth
    db.commit()


# 400 = a body that is not JSON at all, refused before validation.
@router.post("/unsubscribe", status_code=204, responses={400: {"model": ApiError}})
def unsubscribe(body: PushUnsubscribeIn, user: CurrentUser, db: DB) -> None:
    """Oublie cet appareil (le sien seulement)."""
    db.execute(delete(PushSubscription).where(PushSubscription.user_id == user.id,
                                               PushSubscription.endpoint == body.endpoint))
    db.commit()
