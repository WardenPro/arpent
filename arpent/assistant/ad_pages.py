"""What members' questions may spend reading the own page of an ad stored in part.

An admin's conversations read these pages under the site's ceiling alone
(`budget`). A member's do under two limits more, both held in app.db, so that a
restart gives nothing back (docs/THREAT_MODEL.md, T2):

- `ARPENT_AD_PAGES_USD_PER_DAY`: what all the members together may spend in a
  UTC day (0.10 $ by default, some 65 pages; 0 = off);
- `ARPENT_AD_PAGES_PER_USER`: how many pages one of them may have read in it.

The most a page may cost is booked before it leaves, and stays booked if it
fails: the server may still finish, and pay for, a page nobody waits for.
"""
from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from .. import budget
from ..appdb.models import AdPageDay

log = logging.getLogger(__name__)

KEEP_DAYS = 60
DAY_S = 86400


def ceiling_usd() -> float:
    """The members' daily ceiling; 0, off, when it is no number: a typo must not spend."""
    raw = os.getenv("ARPENT_AD_PAGES_USD_PER_DAY", "").strip() or "0.10"
    try:
        value = float(raw)
    except ValueError:
        return 0.0
    return value if math.isfinite(value) and value >= 0 else 0.0


def per_user() -> int:
    try:
        return max(0, int(os.getenv("ARPENT_AD_PAGES_PER_USER", "").strip() or "20"))
    except ValueError:
        return 0


def _day(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y-%m-%d")


def book(db: Session, user_id: str, backend: str) -> bool:
    """Take one page from the member's day; False when a limit is reached, or when
    another process (the worker's runs) is booking at the same instant: the card
    then says what is left to check, and the answer goes on."""
    try:
        # A savepoint: a conflict must not undo what the answer has recorded.
        with db.begin_nested():
            fits = _book(db, user_id, budget.page_usd(backend), time.time())
    except (IntegrityError, OperationalError) as e:
        log.warning("an ad's page could not be booked: %s", type(e).__name__)
        return False
    db.commit()
    return fits


def _book(db: Session, user_id: str, most: float, at: float) -> bool:
    day = _day(at)
    # Written first: it makes SQLite's other writers wait. Postgres's wait on the rows.
    db.execute(delete(AdPageDay).where(AdPageDay.day < _day(at - KEEP_DAYS * DAY_S)))
    rows = {r.user_id: r for r in db.scalars(
        select(AdPageDay).where(AdPageDay.day == day).with_for_update()
        .execution_options(populate_existing=True))}
    mine = rows.get(user_id) or AdPageDay(day=day, user_id=user_id, pages=0, usd=0.0)
    spent = sum(r.usd for r in rows.values())
    if spent + most > ceiling_usd() + 1e-9 or mine.pages >= per_user():
        return False
    mine.pages += 1
    mine.usd += most
    db.add(mine)
    return True


def member(db: Session, user_id: str) -> Callable[[str], bool]:
    """`mcp_bridge.ToolPolicy.claim` for this member's questions."""
    return lambda backend: book(db, user_id, backend)
