"""Optional e-mail digest of new notifications (lot 9).

Off unless `ARPENT_SMTP_HOST` is set, and only for the saved searches, and the
favourites, whose owner ticked « par e-mail ». One message per person per pass, with links back
to the site; nothing from the ad but its title and price goes in it. The
SMTP password, like every secret, comes from the environment only.
"""
from __future__ import annotations

import logging
import os
import smtplib
from collections.abc import Callable
from email.message import EmailMessage
from typing import Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .. import notices
from ..appdb.models import Notification, SavedSearch, User
from . import favorites

log = logging.getLogger(__name__)

MAX_LINES = 20
FRESH_S = 86_400  # never mail a backlog: only what appeared in the last day

Sender = Callable[[EmailMessage], None]


def configured() -> bool:
    return bool(os.getenv("ARPENT_SMTP_HOST"))


def smtp_send(msg: EmailMessage) -> None:
    host = os.environ["ARPENT_SMTP_HOST"]
    port = int(os.getenv("ARPENT_SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        if os.getenv("ARPENT_SMTP_STARTTLS", "1") != "0":
            smtp.starttls()
        if user := os.getenv("ARPENT_SMTP_USER"):
            smtp.login(user, os.getenv("ARPENT_SMTP_PASSWORD", ""))
        smtp.send_message(msg)


def _site() -> str:
    return os.getenv("ARPENT_PUBLIC_URL", "http://127.0.0.1:8003").rstrip("/")


def message(user: User, items: list[Notification]) -> EmailMessage:
    lines = [f"- {n.title} — {n.detail}\n  {_site()}/annonces/{n.listing_id}"
             for n in items[:MAX_LINES]]
    more = len(items) - MAX_LINES
    if more > 0:
        lines.append(f"… et {more} autre{'s' if more > 1 else ''}.")
    msg = EmailMessage()
    # equivalent mutant: the names of the headers are case-insensitive
    msg["Subject"] = (f"{len(items)} nouveauté{'s' if len(items) > 1 else ''} "
                      f"sur {favorites.whose(items)}")
    msg["From"] = os.getenv("ARPENT_SMTP_FROM", "arpent@localhost")
    msg["To"] = user.email
    msg.set_content(f"Bonjour {user.name},\n\n" + "\n".join(lines)
                    + f"\n\nToutes vos alertes : {_site()}/notifications\n")
    return msg


def send_digests(db: Session, now: int, send: Optional[Sender] = None) -> int:
    """Mail each person their unmailed, recent, e-mail-enabled notifications;
    returns how many messages went out. A failed send is retried next pass."""
    if send is None:
        if not configured():
            return 0
        send = smtp_send
    rows = db.scalars(
        # equivalent mutant: with no condition, the one foreign key between the two gives this one
        select(Notification).join(User, User.id == Notification.user_id)
        # equivalent mutant: with no condition, the one foreign key between the two gives this one
        .outerjoin(SavedSearch, SavedSearch.id == Notification.search_id)
        .where(or_(SavedSearch.alert_email,
                   # A deleted search leaves its notifications without a search too:
                   # only its name tells them from the favourites'.
                   and_(User.favorites_email, Notification.search_id.is_(None),
                        Notification.search_name == favorites.SEARCH_NAME)),
               Notification.emailed.is_(False),
               Notification.read_at.is_(None), Notification.created_at >= now - FRESH_S)
        # equivalent mutant: SQLite reads them in this order anyway; Postgres promises none
        .order_by(Notification.id)).all()
    sent = 0
    for user_id, items in notices.to_send(db, rows, "emailed").items():
        user = db.get(User, user_id)
        if user is None or user.disabled:
            continue
        try:
            send(message(user, items))
        except (OSError, smtplib.SMTPException) as e:
            log.warning("alerts: mail to a user failed: %s", type(e).__name__)
            continue
        for n in items:
            n.emailed = True
        db.commit()
        sent += 1
    return sent
