"""Agent runs: chat turns in the API and questions queued for `arpent-worker`.

A chat turn starts in the API and outlives its SSE connection (`turns.py`).
The worker claims queued questions, including scheduled ones.

- **Queue = the app database.** No broker: a run is a row, `claim` takes it
  with a compare-and-set (`UPDATE … WHERE status = 'queued'`), which is
  atomic on SQLite and on Postgres alike, so several workers never take the
  same run.
- **The answer is a conversation.** `enqueue` creates the chat; the worker
  answers in it with `service.answer`, the very code of a chat turn — same
  tool ceiling, same paid-search rule, same usage and quota accounting.
- **Tried once.** A run cut short (process stopped, `RUN_TIMEOUT_S` passed)
  ends `error`: it may already have spent paid searches, so it is never
  replayed behind anyone's back. The person can send it again.
- **Alive or ended.** Whoever answers a run says so every `BEAT_S` (`alive_at`).
  A process killed mid-answer says nothing any more: within `DEAD_S`, `sweep` ends
  its runs, and the page tells the person instead of « réfléchit » for ever.
- **Stopped on demand.** `stop` marks a run `stopped` in the database; whoever
  answers it — this API process or a worker — sees it within `STOP_POLL_S`
  (`watch`) and cancels the turn, which keeps what was already written.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from ..appdb import db as appdb, quota
from ..appdb.models import Agent, AgentRun, Chat, Notification, Usage, User, now
from ..appdb.spend import USAGE_SUMS
from . import service

log = logging.getLogger(__name__)

RUN_TIMEOUT_S = 900
# Kept out of a turn's tool budget for the model to write its answer: past the
# budget the tools are refused (`loop.Turn.deadline`), past the timeout the
# turn is cut, answer or not.
ANSWER_MARGIN_S = 120
STOP_POLL_S = 1.0
BEAT_S = 10.0
DEAD_S = 60  # several beats missed, not one: a database busy for a moment is not a death
PENDING = ("queued", "running")
MAX_PENDING_PER_USER = 5
INTERRUPTED = "le site s'est arrêté pendant que cette réponse s'écrivait : renvoyez la question"


class TooManyRuns(Exception):
    pass


def pending(db: Session, user_id: str) -> int:
    return db.scalar(select(func.count()).select_from(AgentRun).where(
        AgentRun.user_id == user_id, AgentRun.status.in_(PENDING))) or 0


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
    """The run and the conversation its answer will be written in, asked by hand.
    Raises `quota.Exhausted` or `TooManyRuns`: both are counted while the person's
    row is held, so questions queued at the same instant do not all pass."""
    with quota.held(db, user.id):
        quota.require(db, user)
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
    stmt = (select(AgentRun.id, *USAGE_SUMS)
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
                           .values(status="running", started_at=at, alive_at=at))
        db.commit()
        if taken.rowcount == 1:  # type: ignore[attr-defined]
            return run_id
    return None


def sweep(db: Session, at: Optional[int] = None) -> int:
    """Runs left `running` by a process that died (no sign of life for `DEAD_S`),
    or past their timeout: ended."""
    at = now() if at is None else at
    done = db.execute(update(AgentRun).where(
        AgentRun.status == "running",
        or_(AgentRun.alive_at < at - DEAD_S, AgentRun.started_at < at - RUN_TIMEOUT_S - 60))
        .values(status="error", error=INTERRUPTED, finished_at=at))
    db.commit()
    return int(done.rowcount or 0)  # type: ignore[attr-defined]


def stop(db: Session, run_id: str, at: Optional[int] = None) -> bool:
    """Stop a queued or running run, at its owner's request. A queued one is never
    claimed; a running one is cancelled by `watch` in whichever process answers it.
    False when it had already ended."""
    done = db.execute(update(AgentRun).where(AgentRun.id == run_id,
                                             AgentRun.status.in_(PENDING))
                      .values(status="stopped", finished_at=now() if at is None else at))
    db.commit()
    return int(done.rowcount or 0) == 1  # type: ignore[attr-defined]


def _status(db: Session, run_id: str) -> str:
    return db.scalar(select(AgentRun.status).where(AgentRun.id == run_id)) or "gone"


def stopped(run_id: str) -> bool:
    """Was this run stopped by its owner? Read afresh, from any process."""
    with appdb.session() as db:
        return _status(db, run_id) == "stopped"


def answering(run_id: str) -> bool:
    """Is this run still queued or being answered? Read afresh, from any process."""
    with appdb.session() as db:
        return _status(db, run_id) in PENDING


def beat(run_id: str, at: Optional[int] = None) -> None:
    """Say that this run is still being answered."""
    with appdb.session() as db:
        db.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == "running")
                   .values(alive_at=now() if at is None else at))
        db.commit()


async def watch(run_id: str, task: asyncio.Task[Any], every: Optional[float] = None) -> None:
    """Cancel `task` once its run is stopped: the stop may be asked of another
    process than the one answering (the worker answers background runs). Until
    then, say every `BEAT_S` that the run is alive. A database busy or away for a
    moment is tried again: the stop button and the beats both hang on this loop."""
    beaten = time.monotonic()
    while True:
        try:
            if stopped(run_id):
                break
            # equivalent mutant: `>`, two readings of the clock are never exactly BEAT_S apart
            if time.monotonic() - beaten >= BEAT_S:
                # In a thread: the write may wait for another one's lock.
                await asyncio.to_thread(beat, run_id)
                beaten = time.monotonic()
        except Exception as e:  # noqa: BLE001 — any database error: the next look retries
            log.warning("run %s: not watched for a moment: %s", run_id, type(e).__name__)
        await asyncio.sleep(STOP_POLL_S if every is None else every)
    task.cancel()


def finish(db: Session, run_id: str, error: Optional[str]) -> Optional[str]:
    """Return the status we wrote, or None if a stop, timeout or deletion won."""
    db.rollback()  # Keep only committed messages, even after a failed answer.
    status = "error" if error else "done"
    # Checking before the UPDATE would let a concurrent stop slip between the two.
    result = db.execute(update(AgentRun).where(
        AgentRun.id == run_id, AgentRun.status.in_(PENDING))
        .values(status=status, error=error[:300] if error else None, finished_at=now()))
    db.commit()
    return status if result.rowcount == 1 else None  # type: ignore[attr-defined]


async def execute(assistant: service.Assistant, run_id: str,
                  timeout: float = RUN_TIMEOUT_S) -> str:
    """Answer one claimed run; returns its final status."""
    with appdb.session() as db:
        run = db.get(AgentRun, run_id)
        if run is None:
            return "gone"
        if run.status not in PENDING:
            return run.status
        chat = db.get(Chat, run.chat_id) if run.chat_id else None
        user = db.get(User, run.user_id)
        if chat is None or user is None or user.disabled:
            return finish(db, run_id, "conversation ou compte supprimé") or _status(db, run_id)
        # Checked when the run starts, like a chat turn: a queue that waited
        # past the end of the month's quota does not spend beyond it.
        month = quota.month(db, user, besides=run_id)
        if month.exhausted:
            return finish(db, run_id, quota.refusal(month)) or _status(db, run_id)
        error: Optional[str] = None
        routine = service.Routine(routine_since(db, run)) if run.schedule_id else None
        shown: list[str] = []
        current = asyncio.current_task()
        watcher = asyncio.create_task(watch(run_id, current)) if current else None
        try:
            async with asyncio.timeout(timeout):
                async for ev in service.answer(assistant, db, chat, run.question, run.model,
                                               routine=routine,
                                               budget=max(timeout - ANSWER_MARGIN_S, 0)):
                    if ev.type == "error":
                        error = str(ev.data.get("message") or "échec")
                    elif ev.type == "ui_block" and ev.data.get("type") == "listings":
                        shown += [str(i) for i in ev.data.get("listing_ids") or []]
        except TimeoutError:
            error = f"délai dépassé ({timeout:.0f} s)"
        except (KeyError, StopIteration):
            error = "modèle inconnu ou assistant non configuré"
        except asyncio.CancelledError:
            if current is None or not stopped(run_id):
                raise  # the worker itself is stopping
            current.uncancel()
        except Exception as e:  # noqa: BLE001 — one failed run never stops the worker
            log.warning("run %s failed: %s", run_id, type(e).__name__)
            error = f"échec : {type(e).__name__}"
        finally:
            if watcher is not None:
                watcher.cancel()
        status = finish(db, run_id, error)
        if status is None:
            return _status(db, run_id)
        if status == "done" and routine is not None and shown:
            try:
                notify_picks(db, run, chat.title, shown, routine.since)
            except Exception as e:  # noqa: BLE001 — the answer stands without its notifications
                db.rollback()
                log.warning("run %s: picks not notified: %s", run_id, type(e).__name__)
        return status


ROUTINE_FIRST_S = 7 * 86400  # a schedule's first occurrence looks back a week
PICKS = 3


def routine_since(db: Session, run: AgentRun) -> int:
    """When the previous occurrence of this run's schedule was due."""
    at = run.scheduled_for or run.created_at
    before = db.scalar(select(func.max(AgentRun.scheduled_for)).where(
        AgentRun.schedule_id == run.schedule_id, AgentRun.id != run.id,
        AgentRun.scheduled_for < at))
    return int(before) if before else at - ROUTINE_FIRST_S


def notify_picks(db: Session, run: AgentRun, label: str, ids: list[str], since: int) -> int:
    """The first `PICKS` ads a scheduled run showed, as « Sélection IA »
    notifications (and pushes): only ads first seen since the previous
    occurrence, each once per appearance."""
    from ..tools import cache_search
    from ..worker.alerts import euros

    added = 0
    for card in cache_search.cards(list(dict.fromkeys(ids))[:PICKS]):
        first_seen = int(card.get("first_seen_at") or 0)
        if first_seen < since:
            continue  # an old ad shown again is not news
        seen = db.scalar(select(Notification.id).where(
            Notification.user_id == run.user_id, Notification.kind == "ai_pick",
            Notification.listing_id == card["id"], Notification.event_at == first_seen))
        if seen is not None:
            continue
        place = f" · {card['city']}" if card.get("city") else ""
        price = euros(card["price"]) if card.get("price") else "Prix non indiqué"
        db.add(Notification(user_id=run.user_id, search_id=None, kind="ai_pick",
                            listing_id=card["id"], event_at=first_seen,
                            title=str(card.get("title") or "Annonce")[:200],
                            detail=f"{price}{place}"[:300], search_name=label[:120]))
        added += 1
    db.commit()
    return added
