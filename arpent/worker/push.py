"""Push notifications (Web Push, VAPID) of what the alerts and the veille found.

Off unless `ARPENT_VAPID_PRIVATE_KEY` is set: one raw P-256 key, base64url, that
`python -m arpent.worker.push --keys` prints. The public key the browsers
subscribe with is derived from it, so the two can never disagree. The claim's
`sub` is `ARPENT_VAPID_SUBJECT`, else the site's address (`ARPENT_PUBLIC_URL`).

Each pass sends every person one message about their notifications not yet
pushed (and less than `FRESH_S` old: a push is news, never a backlog), to each
device they opted in on. A device the push service says is gone (404 / 410) is
forgotten; any other failure is retried at the next pass.

The worker POSTs to the URL a browser gave, so an endpoint must be HTTPS on a
known push service (`endpoint_allowed`): a subscription cannot point the worker
at the internal network (THREAT_MODEL T27).
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import os
from collections import defaultdict
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Optional
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..appdb.models import Notification, PushSubscription, User
from . import favorites

log = logging.getLogger(__name__)

FRESH_S = 3600
TTL_S = 12 * 3600  # how long a push service keeps a message for an offline device
MAX_TITLES = 3
# Push services of the browsers (Chrome/Edge/Opera via FCM, Firefox, Safari and
# Apple devices, Windows), matched on the host or a parent domain.
PUSH_HOSTS = ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com",
              "notify.windows.com")

KIND_TITLE = {"ai_pick": "Sélection IA", "new_listing": "Nouvelle annonce",
              "price_drop": "Baisse de prix", "gone": "Annonce retirée"}


class Gone(Exception):
    """The push service no longer knows this device: forget it."""


Sender = Callable[[PushSubscription, dict[str, Any]], None]


def configured() -> bool:
    return bool(os.getenv("ARPENT_VAPID_PRIVATE_KEY"))


def endpoint_allowed(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and parts.port in (None, 443)
            and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS))


@lru_cache(maxsize=4)
def _public_key(private_key: str) -> str:
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    point = Vapid.from_string(private_key).public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(point).rstrip(b"=").decode()


def public_key() -> Optional[str]:
    """The applicationServerKey browsers subscribe with; None when push is off."""
    key = os.getenv("ARPENT_VAPID_PRIVATE_KEY")
    return _public_key(key) if key else None


def _subject() -> str:
    if subject := os.getenv("ARPENT_VAPID_SUBJECT"):
        return subject
    return os.getenv("ARPENT_PUBLIC_URL", "https://localhost").rstrip("/")


def webpush_send(sub: PushSubscription, data: dict[str, Any]) -> None:
    from pywebpush import WebPushException, webpush

    try:
        webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=json.dumps(data, ensure_ascii=False),
                vapid_private_key=os.environ["ARPENT_VAPID_PRIVATE_KEY"],
                vapid_claims={"sub": _subject()}, ttl=TTL_S, timeout=15)
    except WebPushException as e:
        if e.response is not None and e.response.status_code in (404, 410):
            raise Gone from e
        raise


def message(items: list[Notification]) -> dict[str, Any]:
    """Title, body and where a tap leads: the ad when there is one, else the list."""
    kinds = {n.kind for n in items}
    searches = {n.search_name for n in items if n.search_name}
    if len(items) == 1:
        n = items[0]
        title = f"{KIND_TITLE.get(n.kind, 'Alerte')} · {n.search_name}".rstrip(" ·")
        return {"title": title, "body": f"{n.title} — {n.detail}"[:240],
                "url": f"/annonces/{n.listing_id}", "tag": f"arpent-{n.id}"}
    if kinds == {"ai_pick"} and len(searches) == 1:
        title = f"Sélection IA · {next(iter(searches))} : {len(items)} biens retenus"
    else:
        title = f"{len(items)} nouveautés sur {favorites.whose(items)}"
    body = " · ".join(n.title for n in items[:MAX_TITLES])
    if len(items) > MAX_TITLES:
        body += f" et {len(items) - MAX_TITLES} autre{'s' if len(items) - MAX_TITLES > 1 else ''}"
    return {"title": title, "body": body[:240], "url": "/notifications", "tag": "arpent-digest"}


def send_pending(db: Session, now: int, send: Optional[Sender] = None) -> int:
    """Push each person their fresh, unpushed notifications; returns the
    devices reached. Nothing is marked pushed for a person none of whose
    devices took the message, so the next pass tries again."""
    if send is None:
        if not configured():
            return 0
        send = webpush_send
    rows = db.scalars(select(Notification).where(
        Notification.pushed.is_(False), Notification.read_at.is_(None),
        Notification.created_at >= now - FRESH_S).order_by(Notification.id)).all()
    by_user: dict[str, list[Notification]] = defaultdict(list)
    for n in rows:
        by_user[n.user_id].append(n)
    reached = 0
    for user_id, items in by_user.items():
        user = db.get(User, user_id)
        devices = db.scalars(select(PushSubscription).where(
            PushSubscription.user_id == user_id)).all()
        if user is None or user.disabled or not devices:
            continue
        data = message(items)
        delivered = False
        for device in devices:
            try:
                send(device, data)
            except Gone:
                db.delete(device)
                continue
            except Exception as e:  # noqa: BLE001 — network, push service down: next pass
                log.warning("push: a device failed: %s", type(e).__name__)
                continue
            delivered = True
            reached += 1
        if delivered:
            for n in items:
                n.pushed = True
        db.commit()
    return reached


def generate_key() -> str:
    """A new VAPID private key, raw and base64url, for ARPENT_VAPID_PRIVATE_KEY."""
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    raw = key.private_numbers().private_value.to_bytes(32, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m arpent.worker.push",
                                     description="Clés VAPID des notifications push.")
    parser.add_argument("--keys", action="store_true", help="générer une clé privée VAPID")
    args = parser.parse_args(argv)
    if not args.keys:
        parser.print_help()
        return 2
    key = generate_key()
    print(f"ARPENT_VAPID_PRIVATE_KEY={key}")
    print(f"# clé publique (déduite, rien à configurer) : {_public_key(key)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
