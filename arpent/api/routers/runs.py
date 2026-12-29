"""`/api/v1/agents/{id}/runs` and `/api/v1/runs` — questions an agent answers
in the background (`assistant/runs.py`).

The answer is written into a new conversation (`chat_id`), read with the
chats endpoints. A person sees their own runs only; another person's id
answers 404, as for chats.
"""
from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...appdb import quota
from ...appdb.db import get_db
from ...appdb.models import AgentRun, User
from ...assistant import agents, runs
from ..auth import current_user
from ..paywall import LOCKED, a_question_left, out_of_questions
from ..ratelimit import CHAT
from ..schemas import ApiError, RunIn, RunOut
from .chats import assistant

router = APIRouter(prefix="/api/v1", tags=["runs"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
Id = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
LIST_LIMIT = 50


def out(run: AgentRun, cost: Optional[float] = None) -> RunOut:
    return RunOut(id=run.id, agent_id=run.agent_id, chat_id=run.chat_id, question=run.question,
                  status=run.status, error=run.error, created_at=run.created_at,
                  started_at=run.started_at, finished_at=run.finished_at,
                  schedule_id=run.schedule_id, scheduled_for=run.scheduled_for, cost_usd=cost)


@router.post("/agents/{agent_id}/runs", response_model=RunOut, status_code=202,
             responses={400: {"model": ApiError}, **LOCKED, 404: {"model": ApiError},
                        429: {"model": ApiError}})
def create_run(agent_id: Id, body: RunIn, request: Request, db: DB, user: CurrentUser) -> Any:
    """Pose une question à un agent ; il répond en arrière-plan dans une nouvelle conversation."""
    agent = agents.get_visible(db, user.id, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    attempt = CHAT.take(user.id)
    if attempt is None:
        raise HTTPException(status_code=429, detail="trop de messages, réessayez dans quelques minutes")
    try:
        a_question_left(db, user)
        if body.model and body.model not in assistant(request).config.model_ids():
            raise HTTPException(status_code=400, detail="modèle inconnu")
    except HTTPException:
        CHAT.give_back(attempt, user.id)  # refused before it cost anything: not a message
        raise
    try:
        return out(runs.enqueue(db, user, agent, body.question, body.model))
    except runs.TooManyRuns as e:
        raise HTTPException(status_code=429, detail=str(e)) from None
    except quota.Exhausted as e:  # its last question went to a request arriving with this one
        CHAT.give_back(attempt, user.id)  # not a message either, as when found out above
        raise out_of_questions(e) from None


@router.get("/runs", response_model=list[RunOut])
def list_runs(db: DB, user: CurrentUser) -> Any:
    """Vos questions en arrière-plan, les plus récentes d'abord."""
    rows = list(db.scalars(select(AgentRun).where(AgentRun.user_id == user.id)
                           .order_by(AgentRun.created_at.desc(), AgentRun.id).limit(LIST_LIMIT)))
    costs = runs.costs(db, rows)
    return [out(r, costs.get(r.id)) for r in rows]


@router.get("/runs/{run_id}", response_model=RunOut, responses={404: {"model": ApiError}})
def get_run(run_id: Id, db: DB, user: CurrentUser) -> Any:
    run = db.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user.id))
    if run is None:
        raise HTTPException(status_code=404, detail="question introuvable")
    return out(run, runs.costs(db, [run]).get(run.id))
