"""`/api/v1/schedules` — questions an agent answers at a fixed rhythm
(`assistant/schedules.py`).

A person sees their own schedules only; another person's id answers 404, as
for runs. A schedule is created, paused, resumed or deleted here. The answers
it made are read with `/schedules/{id}/runs`, and each run in `/runs` says
which schedule and occurrence it answers.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...appdb.db import get_db
from ...appdb.models import Agent, AgentRun, AgentSchedule, User
from ...assistant import agents, runs, schedules
from ..auth import current_user
from ..paywall import LOCKED, subscribers_only
from ..schemas import ApiError, RunOut, ScheduleIn, ScheduleOut, SchedulePatch
from .chats import assistant
from .runs import LIST_LIMIT, out as run_out

router = APIRouter(prefix="/api/v1", tags=["schedules"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
Id = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
_400: dict[int | str, dict[str, Any]] = {400: {"model": ApiError}}
_404: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}


def _out(sched: AgentSchedule, agent_name: str, last_run: RunOut | None = None) -> ScheduleOut:
    return ScheduleOut(
        id=sched.id, agent_id=sched.agent_id, agent_name=agent_name,
        question=sched.question, model=sched.model,
        days=[int(d) for d in sched.days.split(",")], time=sched.at_time, tz=sched.tz,
        active=sched.active, next_run_at=sched.next_run_at, last_fired_at=sched.last_fired_at,
        skipped=sched.skipped, last_run=last_run)


def _own(db: Session, user: User, schedule_id: str) -> AgentSchedule:
    sched = db.scalar(select(AgentSchedule).where(AgentSchedule.id == schedule_id,
                                                  AgentSchedule.user_id == user.id))
    if sched is None:
        raise HTTPException(status_code=404, detail="planification introuvable")
    return sched


@router.get("/schedules", response_model=list[ScheduleOut])
def list_schedules(db: DB, user: CurrentUser) -> Any:
    """Vos planifications, les plus récentes d'abord."""
    rows = db.execute(
        select(AgentSchedule, Agent.name, AgentRun)
        .outerjoin(Agent, Agent.id == AgentSchedule.agent_id)
        .outerjoin(AgentRun, AgentRun.id == AgentSchedule.last_run_id)
        .where(AgentSchedule.user_id == user.id)
        .order_by(AgentSchedule.created_at.desc(), AgentSchedule.id)).all()
    costs = runs.costs(db, [last for _, _, last in rows if last])
    return [_out(sched, name or "", run_out(last, costs.get(last.id)) if last else None)
            for sched, name, last in rows]


@router.post("/schedules", response_model=ScheduleOut, status_code=201,
             responses={**_400, **LOCKED, **_404})
def create_schedule(body: ScheduleIn, request: Request, db: DB, user: CurrentUser) -> Any:
    """Pose une question à un agent à heure fixe : chaque passage donne une réponse dans une nouvelle conversation."""
    subscribers_only(user, "schedules")
    agent = agents.get_visible(db, user.id, body.agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    if body.model and body.model not in assistant(request).config.model_ids():
        raise HTTPException(status_code=400, detail="modèle inconnu")
    try:
        sched = schedules.create(db, user, agent, body.question, body.model or None, body.days,
                                 body.time, body.tz)
    except schedules.ScheduleError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return _out(sched, agent.name)


@router.patch("/schedules/{schedule_id}", response_model=ScheduleOut,
              responses={**_400, **LOCKED, **_404})
def update_schedule(schedule_id: Id, body: SchedulePatch, db: DB, user: CurrentUser) -> Any:
    """Met en pause (`active: false`) ou reprend une planification. Reprendre ne rattrape pas les passages manqués."""
    sched = _own(db, user, schedule_id)
    if body.active:
        subscribers_only(user, "schedules")
    try:
        if body.active:
            schedules.resume(db, sched)
        else:
            schedules.pause(db, sched)
    except schedules.ScheduleError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    agent = db.get(Agent, sched.agent_id)
    last = db.get(AgentRun, sched.last_run_id) if sched.last_run_id else None
    last_out = run_out(last, runs.costs(db, [last]).get(last.id)) if last is not None else None
    return _out(sched, agent.name if agent else "", last_out)


@router.delete("/schedules/{schedule_id}", status_code=204, responses=_404)
def delete_schedule(schedule_id: Id, db: DB, user: CurrentUser) -> Response:
    """Supprime la planification ; les réponses déjà données restent."""
    schedules.delete(db, _own(db, user, schedule_id))
    return Response(status_code=204)


@router.get("/schedules/{schedule_id}/runs", response_model=list[RunOut], responses=_404)
def schedule_runs(schedule_id: Id, db: DB, user: CurrentUser) -> Any:
    """Les réponses que cette planification a produites, les plus récentes d'abord."""
    _own(db, user, schedule_id)
    rows = list(db.scalars(select(AgentRun).where(AgentRun.schedule_id == schedule_id,
                                                  AgentRun.user_id == user.id)
                           .order_by(AgentRun.scheduled_for.desc()).limit(LIST_LIMIT)))
    costs = runs.costs(db, rows)
    return [run_out(r, costs.get(r.id)) for r in rows]
