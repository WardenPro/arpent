"""« Votre mois » : the monthly assistant quota (lot 10).

What a person counts is their questions: a message, a background run and a
schedule's occurrence are one each, and one that failed is not counted. A
subscriber gets some every month, a free account a few once and for all
(`appdb/plan.py`), an admin has no limit.

Two more measures guard the site's bill, whatever a question costs: the
estimated cost (from the per-model prices of providers.yaml) and the token
count, for a self-hosted model costs nothing. Each has a site default
(`ARPENT_QUOTA_QUESTIONS`, `ARPENT_QUOTA_USD`, `ARPENT_QUOTA_TOKENS`) the admin
can override per person; 0 means no limit on that measure. The month is the
calendar month in UTC, so everybody's gauge goes back to zero at the same instant.

The block is soft: a message is refused once the gauge reaches 100 %, but a
turn already running is never cut, so a month can end a little over its cost
or its tokens. The questions are counted to the last one: whoever adds one
holds the person's row while it counts and writes (`held`), so questions asked
at the same instant, from any process, are counted one after the other.
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import plan
from .models import AgentRun, Usage, User, now

MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
             "septembre", "octobre", "novembre", "décembre")


def default_usd() -> float:
    return max(0.0, float(os.getenv("ARPENT_QUOTA_USD", "5")))


def default_tokens() -> int:
    # Thirty questions to the general agent and three specialists read some 4 million.
    return max(0, int(os.getenv("ARPENT_QUOTA_TOKENS", "5000000")))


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
    questions: int = 0
    limit_questions: int = 0
    # A free account: its questions are counted since the account exists, and never come back.
    once: bool = False

    @property
    def percent(self) -> float:
        """The fullest of the three measures; 0 when none is limited."""
        shares = [self.spent_usd / self.limit_usd if self.limit_usd else 0.0,
                  self.tokens / self.limit_tokens if self.limit_tokens else 0.0,
                  self.questions / self.limit_questions if self.limit_questions else 0.0]
        return round(100 * max(shares), 1)

    @property
    def exhausted(self) -> bool:
        return self.percent >= 100

    @property
    def over_budget(self) -> bool:
        """The cost or the tokens are used up, whatever is left of the questions."""
        return replace(self, limit_questions=0).exhausted

    @property
    def no_question_left(self) -> bool:
        return 0 < self.limit_questions <= self.questions


def limits(user: User) -> tuple[float, int]:
    usd = default_usd() if user.quota_usd is None else user.quota_usd
    tokens = default_tokens() if user.quota_tokens is None else user.quota_tokens
    return usd, tokens


def question_limit(user: User) -> int:
    if user.quota_questions is not None:
        return user.quota_questions
    if user.is_admin:
        return 0
    return plan.month_questions() if user.subscribed else plan.FREE_QUESTIONS


def month(db: Session, user: User, at: Optional[int] = None, *,
          besides: Optional[str] = None) -> Month:
    """`besides`: a run already recorded but not started, which its own count must
    not stop (the last question of the month)."""
    start, end = month_bounds(now() if at is None else at)
    once = not plan.full(user)
    asked = select(func.count()).select_from(AgentRun).where(
        AgentRun.user_id == user.id, AgentRun.status != "error")
    if not once:
        asked = asked.where(AgentRun.created_at >= start, AgentRun.created_at < end)
    if besides is not None:
        asked = asked.where(AgentRun.id != besides)
    cost, tokens = db.execute(
        select(func.coalesce(func.sum(Usage.cost_usd), 0.0),
               func.coalesce(func.sum(Usage.input_tokens + Usage.output_tokens), 0))
        .where(Usage.user_id == user.id, Usage.at >= start, Usage.at < end)).one()
    usd, tok = limits(user)
    return Month(spent_usd=float(cost), tokens=int(tokens), limit_usd=usd, limit_tokens=tok,
                 resets_at=end, questions=int(db.scalar(asked) or 0),
                 limit_questions=question_limit(user), once=once)


class Exhausted(Exception):
    """Nothing is left of this person's questions, or of their month."""

    def __init__(self, month: Month) -> None:
        super().__init__(refusal(month))
        self.month = month


def require(db: Session, user: User) -> None:
    """Raise `Exhausted` unless this person may ask one more question."""
    state = month(db, user)
    if state.exhausted:
        raise Exhausted(state)


@contextmanager
def held(db: Session, user_id: str) -> Iterator[None]:
    """One at a time per person, in whichever process: inside, this session counts
    the person's questions and adds its own, and another one doing the same waits
    for this transaction to end, then counts ours in. Without it two requests
    arriving together each counted before the other wrote, and both passed.

    Taken with an UPDATE that changes nothing: the one statement that takes the row
    on PostgreSQL and the write lock on SQLite alike (`SELECT … FOR UPDATE` takes
    nothing on SQLite). Of a column no key is made of, so that on PostgreSQL the
    rows pointing at the person are written meanwhile as usual. The commit inside
    lets go of it; so does a refusal raised inside, which is rolled back here
    rather than when the request ends."""
    db.execute(update(User).where(User.id == user_id).values(disabled=User.disabled))
    try:
        yield
    except BaseException:
        db.rollback()
        raise


def refusal(m: Month) -> str:
    """The message shown when nothing is left: what the subscription gives, or the reset date."""
    if m.once and m.no_question_left:
        given = plan.month_questions()
        return ("Vos questions offertes sont utilisées. L'abonnement en donne "
                + (f"{given} par mois." if given else "sans limite."))
    day = datetime.fromtimestamp(m.resets_at, timezone.utc)
    spent = (f"Vos {m.limit_questions} questions du mois sont utilisées" if m.no_question_left
             else "Votre quota du mois est atteint")
    return (f"{spent} : l'assistant repart le 1er {MONTHS_FR[day.month - 1]}."
            " L'administrateur peut le relever.")
