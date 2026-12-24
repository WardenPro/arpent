"""What an account may use: the free offer, or the subscription (lot 2 of founder/PLAN-OFFRE.md).

The free offer is the site itself (ads, map, market gap, proof that a city is
followed, favourites, alerts) with `FREE_QUESTIONS` to the agents, once, and the
suggested offer price of one ad. The subscription opens the rest. An admin opens
it by hand on /admin: no payment goes through the site. An admin has everything.

The rule is held by the server, here: a route asks `full` or `may_see_offer`
before it works, and the page only says in advance what it would answer. Closing
a subscription (`close`) switches off what only a subscriber may have running, so
the workers never have to ask.
"""
from __future__ import annotations

import os
from typing import Literal

from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from .models import AgentSchedule, SavedSearch, User

# What the page « Tarifs » announces, in euros a month.
PRICE_EUR = 5
# Offered once, not every month: a question costs the site real money.
FREE_QUESTIONS = 3

Feature = Literal["documents", "schedules", "watch", "offer", "cashflow"]
LOCKED: dict[Feature, str] = {
    "documents": "Faire lire vos documents à l'assistant est réservé aux abonnés.",
    "schedules": "Les planifications sont réservées aux abonnés.",
    "watch": "La veille IA est réservée aux abonnés.",
    "offer": "Le prix d'offre conseillé de tous les biens est réservé aux abonnés.",
    "cashflow": "Refaire le cash-flow avec vos chiffres est réservé aux abonnés.",
}


def month_questions() -> int:
    """The questions a subscription gives each month; 0 = no limit."""
    return max(0, int(os.getenv("ARPENT_QUOTA_QUESTIONS", "30")))


def full(user: User) -> bool:
    """Whether everything is open to this account."""
    return user.is_admin or user.subscribed


def may_see_offer(user: User, listing_id: str) -> bool:
    """A subscriber sees every suggested offer price, a free account that of its one ad."""
    return full(user) or user.offer_listing_id == listing_id


def take_offer(db: Session, user_id: str, listing_id: str) -> bool:
    """Spend the free account's one suggested offer price on this ad; False when it
    went to another one. In one statement, so that two pages opened at once do not
    both get theirs. Not committed: the caller does."""
    done = db.execute(update(User).where(User.id == user_id, or_(
        User.offer_listing_id.is_(None), User.offer_listing_id == listing_id))
                      .values(offer_listing_id=listing_id))
    return int(done.rowcount or 0) == 1  # type: ignore[attr-defined]


def close(db: Session, user: User) -> None:
    """The subscription ended: pause the schedules and switch the « veille IA » off.
    The searches keep their plain alerts, and nothing is deleted. Not committed."""
    db.execute(update(AgentSchedule).where(AgentSchedule.user_id == user.id)
               .values(active=False, next_run_at=None))
    db.execute(update(SavedSearch).where(SavedSearch.user_id == user.id).values(watch=False))
