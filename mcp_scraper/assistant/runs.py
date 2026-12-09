"""Agent runs: a question answered in the background by `lbc-worker`.

A chat turn lives inside one HTTP request, bounded to a few minutes. A run
is for what does not fit there — a dossier on twenty listings, the general
agent consulting its specialists — and for answers nobody waits on.

- **Queue = the app database.** No broker: a run is a row, `claim` takes it
  with a compare-and-set (`UPDATE … WHERE status = 'queued'`), which is
  atomic on SQLite and on Postgres alike, so several workers never take the
  same run.
- **The answer is a conversation.** `enqueue` creates the chat; the worker
  answers in it with `service.answer`, the very code of a chat turn — same
  tool ceiling, same paid-search rule, same usage and quota accounting.
- **Tried once.** A run cut short (worker stopped, `RUN_TIMEOUT_S` passed)
  ends `error`: it may already have spent paid searches, so it is never
  replayed behind anyone's back. The person can send it again.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from ..appdb import db as appdb, quota
from ..appdb.models import Agent, AgentRun, Chat, Usage, User, now
from . import service

log = logging.getLogger(__name__)

RUN_TIMEOUT_S = 900
MAX_PENDING_PER_USER = 5  # queued + running
INTERRUPTED = "interrompu : le worker s'est arrêté pendant la réponse, renvoyez la question"


class TooManyRuns(Exception):
    pass


def pending(db: Session, user_id: str) -> int:
    return db.scalar(select(func.count()).select_from(AgentRun).where(
        AgentRun.user_id == user_id, AgentRun.status.in_(("queued", "running")))) or 0


def open_run(db: Session, user: User, agent: Optional[Agent], question: str,
             model: Optional[str] = None, *, schedule_id: Optional[str] = None,
             scheduled_for: Optional[int] = None) -> AgentRun:
    """A queued run and the conversation its answer will be written in. Not
    committed: the caller decides what else belongs to the same transaction."""
    chat = Chat(user_id=user.id, agent_id=agent.id if agent else None, model=model,
                title=" ".join(question.split())[:60] or "Question en arrière-plan")
    db.add(chat)
    db.flush()
    run = AgentRun(user_id=user.id, agent_id=chat.agent_id, chat_id=chat.id,
                   question=question, model=model, schedule_id=schedule_id,
                   scheduled_for=scheduled_for)
    db.add(run)
    db.flush()
    return run


def enqueue(db: Session, user: User, agent: Optional[Agent], question: str,
            model: Optional[str] = None) -> AgentRun:
    """The run and the conversation its answer will be written in, asked by hand."""
    if pending(db, user.id) >= MAX_PENDING_PER_USER:
        raise TooManyRuns(f"{MAX_PENDING_PER_USER} questions déjà en attente : "
                          "attendez qu'une réponse arrive")
    run = open_run(db, user, agent, question, model)
    db.commit()
    return run


@dataclass(frozen=True)
class Spend:
    """What one run used: the model calls made in its conversation up to the run's end."""

    calls: int
    input_tokens: int  # every token the model read, cached or not
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float


def spend(db: Session, rows: Sequence[AgentRun]) -> dict[str, Spend]:
    """What each run used, by run id, in one query. A run's calls are the ones made
    in its conversation up to the run's end: a follow-up written later in that same
    conversation is not part of the run. A run that made no call (still queued,
    refused) has no entry. This is the one definition of a run's figures: its cost
    (`costs`), the admin's table and the run's own page all read it."""
    ids = [r.id for r in rows if r.chat_id]
    if not ids:
        return {}
    within_run = or_(AgentRun.finished_at.is_(None), Usage.at <= AgentRun.finished_at)
    stmt = (select(AgentRun.id, func.count(Usage.id),
                   func.coalesce(func.sum(Usage.input_tokens), 0),
                   func.coalesce(func.sum(Usage.cache_read_tokens), 0),
                   func.coalesce(func.sum(Usage.cache_write_tokens), 0),
                   func.coalesce(func.sum(Usage.output_tokens), 0),
                   func.coalesce(func.sum(Usage.cost_usd), 0.0))
            .join(Usage, and_(Usage.chat_id == AgentRun.chat_id,
                              Usage.user_id == AgentRun.user_id,
                              within_run))
            .where(AgentRun.id.in_(ids))
            .group_by(AgentRun.id))
    return {run_id: Spend(int(calls), int(tokens_in), int(read), int(write), int(out), float(cost))
            for run_id, calls, tokens_in, read, write, out, cost in db.execute(stmt)}


def costs(db: Session, rows: Sequence[AgentRun]) -> dict[str, float]:
    """What each run cost in dollars, by run id (see `spend`)."""
    return {run_id: s.cost_usd for run_id, s in spend(db, rows).items()}


def claim(db: Session, at: Optional[int] = None) -> Optional[str]:
    """Take the oldest queued run; None when there is none. Two workers
    racing for one run: the UPDATE matches for one of them only."""
    at = now() if at is None else at
    for run_id in db.scalars(select(AgentRun.id).where(AgentRun.status == "queued")
                             .order_by(AgentRun.created_at, AgentRun.id).limit(5)).all():
        taken = db.execute(update(AgentRun).where(AgentRun.id == run_id,
                                                  AgentRun.status == "queued")
                           .values(status="running", started_at=at))
        db.commit()
        if taken.rowcount == 1:  # type: ignore[attr-defined]
            return run_id
    return None


def sweep(db: Session, at: Optional[int] = None) -> int:
    """Runs left `running` past their timeout by a worker that died: ended."""
    at = now() if at is None else at
    done = db.execute(update(AgentRun).where(
        AgentRun.status == "running", AgentRun.started_at < at - RUN_TIMEOUT_S - 60)
        .values(status="error", error=INTERRUPTED, finished_at=at))
    db.commit()
    return int(done.rowcount or 0)  # type: ignore[attr-defined]


def finish(db: Session, run: AgentRun, error: Optional[str]) -> None:
    run.status = "error" if error else "done"
    run.error = error[:300] if error else None
    run.finished_at = now()
    db.commit()


async def execute(assistant: service.Assistant, run_id: str,
                  timeout: float = RUN_TIMEOUT_S) -> str:
    """Answer one claimed run; returns its final status."""
    with appdb.session() as db:
        run = db.get(AgentRun, run_id)
        if run is None:
            return "gone"
        chat = db.get(Chat, run.chat_id) if run.chat_id else None
        user = db.get(User, run.user_id)
        if chat is None or user is None or user.disabled:
            finish(db, run, "conversation ou compte supprimé")
            return run.status
        # Checked when the run starts, like a chat turn: a queue that waited
        # past the end of the month's quota does not spend beyond it.
        month = quota.month(db, user)
        if month.exhausted:
            finish(db, run, quota.refusal(month))
            return run.status
        error: Optional[str] = None
        try:
            async with asyncio.timeout(timeout):
                async for ev in service.answer(assistant, db, chat, run.question, run.model):
                    if ev.type == "error":
                        error = str(ev.data.get("message") or "échec")
        except TimeoutError:
            error = f"délai dépassé ({timeout:.0f} s)"
        except (KeyError, StopIteration):
            error = "modèle inconnu ou assistant non configuré"
        except Exception as e:  # noqa: BLE001 — one failed run never stops the worker
            log.warning("run %s failed: %s", run_id, type(e).__name__)
            error = f"échec : {type(e).__name__}"
        db.rollback()  # whatever the turn left half-written; its saved rows are committed
        run = db.get(AgentRun, run_id) or run
        finish(db, run, error)
        return run.status
