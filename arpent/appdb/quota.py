"""« Votre mois » : the monthly assistant quota (lot 10).

Two measures, because a self-hosted model costs nothing: the estimated cost
(from the per-model prices of providers.yaml) and the token count. Each has a
site default (`ARPENT_QUOTA_USD`, `ARPENT_QUOTA_TOKENS`) the admin can override per
person; 0 means no limit on that measure. The month is the calendar month in
UTC, so everybody's gauge goes back to zero at the same instant.

The block is soft: a message is refused once the gauge reaches 100 %, but a
turn already running is never cut, so a month can end a little over.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Usage, User, now

MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre")


def default_usd() -> float:
    return max(0.0, float(os.getenv("ARPENT_QUOTA_USD", "5")))


def default_tokens() -> int:
    return max(0, int(os.getenv("ARPENT_QUOTA_TOKENS", "2000000")))


def month_bounds(at: int) -> tuple[int, int]:
    """First second of the UTC month holding `at`, and of the next one."""
    day = datetime.fromtimestamp(at, timezone.utc)
    start = datetime(day.year, day.month, 1, tzinfo=timezone.utc)
    nxt = datetime(day.year + day.month // 12, day.month % 12 + 1, 1, tzinfo=timezone.utc)
    return int(start.timestamp()), int(nxt.timestamp())


@dataclass(frozen=True)
class Month:
    spent_usd: float
    tokens: int
    limit_usd: float
    limit_tokens: int
    resets_at: int

    @property
    def percent(self) -> float:
        """The fuller of the two measures; 0 when neither is limited."""
        shares = [self.spent_usd / self.limit_usd if self.limit_usd else 0.0,
                  self.tokens / self.limit_tokens if self.limit_tokens else 0.0]
        return round(100 * max(shares), 1)

    @property
    def exhausted(self) -> bool:
        return self.percent >= 100


def limits(user: User) -> tuple[float, int]:
    usd = default_usd() if user.quota_usd is None else user.quota_usd
    tokens = default_tokens() if user.quota_tokens is None else user.quota_tokens
    return usd, tokens


def month(db: Session, user: User, at: Optional[int] = None) -> Month:
    start, end = month_bounds(now() if at is None else at)
    cost, tokens = db.execute(
        select(func.coalesce(func.sum(Usage.cost_usd), 0.0),
               func.coalesce(func.sum(Usage.input_tokens + Usage.output_tokens), 0))
        .where(Usage.user_id == user.id, Usage.at >= start, Usage.at < end)).one()
    usd, tok = limits(user)
    return Month(spent_usd=float(cost), tokens=int(tokens), limit_usd=usd, limit_tokens=tok,
                 resets_at=end)


def refusal(m: Month) -> str:
    """The message shown when the month is used up, with the reset date."""
    day = datetime.fromtimestamp(m.resets_at, timezone.utc)
    return (f"Votre quota du mois est atteint : l'assistant repart le 1er {MONTHS_FR[day.month - 1]}."
            " L'administrateur peut le relever.")
