"""The refusals of the free offer, as the API says them (`appdb/plan.py` holds the rule).

402 means « a subscriber may do this »: the page answers it with a padlock, where
429 (the month is used up) says when to come back.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..appdb import plan, quota
from ..appdb.models import User
from .schemas import ApiError, Plan

LOCKED: dict[int | str, dict[str, Any]] = {
    402: {"model": ApiError, "description": "Réservé aux abonnés"}}


def subscribers_only(user: User, feature: plan.Feature) -> None:
    if not plan.full(user):
        raise HTTPException(status_code=402, detail=plan.LOCKED[feature])


def a_question_left(db: Session, user: User) -> None:
    """Soft block (lot 10): checked before a turn starts, never during one."""
    try:
        quota.require(db, user)
    except quota.Exhausted as e:
        raise out_of_questions(e) from None


def out_of_questions(e: quota.Exhausted) -> HTTPException:
    """The refusal as the API says it, wherever it was found out: before the turn
    (`a_question_left`), or when its run was written (`quota.held`)."""
    spent = e.month.once and e.month.no_question_left
    return HTTPException(status_code=402 if spent else 429, detail=str(e))


def plan_out(user: User) -> Plan:
    return Plan(subscriber=plan.full(user), price_eur=plan.PRICE_EUR,
                free_questions=plan.FREE_QUESTIONS, month_questions=plan.month_questions(),
                offer_listing_id=user.offer_listing_id)
