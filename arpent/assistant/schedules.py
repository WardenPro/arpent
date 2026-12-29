"""Agent schedules: « chaque lundi, refais le point sur Nancy ».

A schedule is a question an agent answers at a fixed rhythm: some weekdays at
one local time (`Europe/Paris` by default). The worker does not answer it
itself: each occurrence becomes an ordinary queued run (`runs.open_run`), which
the same worker answers like any other, with the same tools, paid-search rule,
monthly quota and queue limit as a question asked by hand.

- **A plain rhythm, at most once a day.** ISO weekdays and one time, no cron:
  a schedule cannot ask for a run every minute, and a week of Mondays is seven
  conversations a person can read.
- **One occurrence, one run.** `fire_due` moves `next_run_at` on to the next
  occurrence by compare-and-set, in the same transaction as the run it makes.
  Two workers racing for one occurrence: one UPDATE matches, the other finds
  the row moved. A restarted worker finds it moved too. The unique index on
  `(schedule_id, scheduled_for)` is the last line of defence.
- **No catch-up.** A worker stopped for a week fires the occurrence that fell
  due, once, late, then resumes the rhythm: the next one is the first after now.
- **The quota decides, out loud.** An occurrence a person could not ask by hand
  (monthly quota used up, too many questions waiting, account disabled), or whose
  agent is no longer theirs to use or is switched off (`cars.py`), or whose model is
  no longer configured, makes no run. The schedule keeps the reason in `skipped` and waits for the next one.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ..appdb import quota
from ..appdb.models import Agent, AgentRun, AgentSchedule, User, now
from . import agents, runs

log = logging.getLogger(__name__)

DEFAULT_TZ = "Europe/Paris"
MAX_ACTIVE = 5  # per person; paused schedules do not count
MAX_SCHEDULES = 20  # per person, paused ones included: the table does not grow without end
FIRES_PER_PASS = 20  # occurrences turned into runs by one worker poll
SKIP_DISABLED = "compte désactivé"
SKIP_AGENT = "agent plus accessible"
SKIP_CARS = "la recherche de voitures est désactivée"
SKIP_MODEL = "modèle indisponible"
SKIP_QUOTA = "quota du mois atteint"
SKIP_QUEUE = "trop de questions déjà en attente"

_CLOCK = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
_ZONE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")


class ScheduleError(Exception):
    """A schedule the rules do not allow. The message is shown to the person as is."""


def parse_days(days: Iterable[int]) -> str:
    """The weekdays as stored: sorted, without repeats, « 1,3,5 »."""
    chosen = sorted(set(days))
    if not chosen or chosen[0] < 1 or chosen[-1] > 7:
        raise ScheduleError("Choisissez au moins un jour, du lundi (1) au dimanche (7).")
    return ",".join(str(d) for d in chosen)


def parse_clock(value: str) -> str:
    if not _CLOCK.fullmatch(value):
        raise ScheduleError("L'heure s'écrit HH:MM, sur 24 heures.")
    return value


def zone(name: str) -> ZoneInfo:
    """The IANA zone called `name`; anything else is refused, not guessed."""
    if len(name) > 64 or not _ZONE.fullmatch(name):
        raise ScheduleError(f"Fuseau inconnu : {name[:64]}")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ScheduleError(f"Fuseau inconnu : {name[:64]}") from None


def next_occurrence(days: str, clock: str, tz: str, after: int) -> Optional[int]:
    """The first occurrence strictly after `after` (epoch seconds).

    The arithmetic is on wall-clock time in `tz`, converted at the end. A time
    the clocks skip (spring change: 02:30 does not exist) comes out an hour
    later, at 03:30. A time that happens twice (autumn change) takes its first
    instance. Either way a day holds at most one occurrence, so none fires twice.
    """
    wanted = {int(d) for d in days.split(",")}
    hour, minute = (int(part) for part in clock.split(":"))
    zi = zone(tz)
    first = datetime.fromtimestamp(after, zi).date()
    for offset in range(8):  # a week always holds each weekday once: 0 (today) to 7
        day = first + timedelta(days=offset)
        if day.isoweekday() in wanted:
            epoch = int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=zi).timestamp())
            if epoch > after:
                return epoch
    return None


def _count(db: Session, *where: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(AgentSchedule).where(*where)) or 0)


def active_count(db: Session, user_id: str) -> int:
    return _count(db, AgentSchedule.user_id == user_id, AgentSchedule.active.is_(True))


def _too_many_active() -> ScheduleError:
    return ScheduleError(f"{MAX_ACTIVE} planifications actives au plus : mettez-en une en pause "
                         "ou supprimez-en une.")


def create(db: Session, user: User, agent: Agent, question: str, model: Optional[str],
           days: Iterable[int], clock: str, tz: str, at: Optional[int] = None) -> AgentSchedule:
    """A new active schedule, whose first occurrence is the next one after now."""
    at = now() if at is None else at
    text = question.strip()
    if not text:
        raise ScheduleError("La question est vide.")
    if _count(db, AgentSchedule.user_id == user.id) >= MAX_SCHEDULES:
        raise ScheduleError(f"{MAX_SCHEDULES} planifications au plus : supprimez-en une d'abord.")
    if active_count(db, user.id) >= MAX_ACTIVE:
        raise _too_many_active()
    rhythm = parse_days(days)
    clock = parse_clock(clock)
    zone(tz)  # an unknown zone is refused before it is stored
    sched = AgentSchedule(user_id=user.id, agent_id=agent.id, question=text, model=model,
                          days=rhythm, at_time=clock, tz=tz, active=True, created_at=at,
                          next_run_at=next_occurrence(rhythm, clock, tz, at))
    db.add(sched)
    db.commit()
    return sched


def pause(db: Session, sched: AgentSchedule) -> None:
    sched.active = False
    sched.next_run_at = None
    db.commit()


def resume(db: Session, sched: AgentSchedule, at: Optional[int] = None) -> None:
    """Back on the rhythm from now: the occurrences missed while paused are not made up."""
    if sched.active:
        return
    if active_count(db, sched.user_id) >= MAX_ACTIVE:
        raise _too_many_active()
    at = now() if at is None else at
    sched.active = True
    sched.next_run_at = next_occurrence(sched.days, sched.at_time, sched.tz, at)
    db.commit()


def delete(db: Session, sched: AgentSchedule) -> None:
    """The answers it made stay, readable; they simply belong to no schedule any more."""
    db.delete(sched)
    db.commit()


@dataclass(frozen=True)
class Due:
    """An occurrence due to fire, as read from the table."""

    id: str
    user_id: str
    agent_id: str
    question: str
    model: Optional[str]
    days: str
    clock: str
    tz: str
    occurrence: int


def _refusal(db: Session, user: Optional[User], agent: Optional[Agent], model: Optional[str],
             offered: Callable[[], Collection[str]], at: int) -> Optional[str]:
    """Why this occurrence may not make a run. The first rules are the ones a question
    asked by hand meets; the agent and the model are the schedule's own — either may
    have gone since it was made."""
    if user is None or user.disabled:
        return SKIP_DISABLED
    if agent is None:
        return SKIP_AGENT
    if agents.hidden(agent):  # comes back by itself when cars are switched on again
        return SKIP_CARS
    if model and model not in offered():  # the configuration is read only for a named model
        return SKIP_MODEL
    if quota.month(db, user, at).exhausted:
        return SKIP_QUOTA
    if runs.pending(db, user.id) >= runs.MAX_PENDING_PER_USER:
        return SKIP_QUEUE
    return None


def _fire(db: Session, due: Due, at: int, offered: Callable[[], Collection[str]]) -> Optional[str]:
    """One occurrence: move the schedule on, and make its run unless a rule says no.

    The compare-and-set comes first, so the transaction takes the row before
    anything else is read or written (but the person's row, which `fire_due`
    holds). A worker that finds `next_run_at` already moved (or the schedule
    paused) makes nothing. Nothing below may commit: the transaction must hold
    the move and the run together.
    """
    moved = db.execute(update(AgentSchedule).where(
        AgentSchedule.id == due.id, AgentSchedule.active.is_(True),
        AgentSchedule.next_run_at == due.occurrence)
        .values(next_run_at=next_occurrence(due.days, due.clock, due.tz, at), last_fired_at=at))
    if moved.rowcount != 1:  # type: ignore[attr-defined]
        db.rollback()
        return None
    user = db.get(User, due.user_id)
    agent = agents.reachable(db, due.user_id, due.agent_id)
    refusal = _refusal(db, user, agent, due.model, offered, at)
    run: Optional[AgentRun] = None
    if user is not None and agent is not None and refusal is None:
        run = runs.open_run(db, user, agent, due.question, due.model,
                            schedule_id=due.id, scheduled_for=due.occurrence)
    changes: dict[str, Any] = ({"skipped": refusal} if run is None
                               else {"skipped": None, "last_run_id": run.id})
    db.execute(update(AgentSchedule).where(AgentSchedule.id == due.id).values(**changes))
    db.commit()
    return run.id if run is not None else None


def fire_due(db: Session, at: Optional[int] = None, *,
             offered_models: Callable[[], Collection[str]]) -> list[str]:
    """Turn the occurrences now due into queued runs; returns their run ids.

    The worker calls it on every poll, before it claims queued runs, so a run
    made here is answered in the same pass. `offered_models` gives the model ids
    the worker can run; it is called only for a due occurrence that names a model.
    """
    at = now() if at is None else at
    rows = db.execute(select(AgentSchedule.id, AgentSchedule.user_id, AgentSchedule.agent_id,
                             AgentSchedule.question, AgentSchedule.model, AgentSchedule.days,
                             AgentSchedule.at_time, AgentSchedule.tz, AgentSchedule.next_run_at)
                      .where(AgentSchedule.active.is_(True), AgentSchedule.next_run_at <= at)
                      .order_by(AgentSchedule.next_run_at, AgentSchedule.id)
                      .limit(FIRES_PER_PASS)).all()
    made: list[str] = []
    for row in rows:
        # `next_run_at` is never NULL in these rows (the query asks for due ones);
        # `or 0` only makes a stray NULL match nothing, instead of anything.
        due = Due(id=row.id, user_id=row.user_id, agent_id=row.agent_id, question=row.question,
                  model=row.model, days=row.days, clock=row.at_time, tz=row.tz,
                  occurrence=row.next_run_at or 0)
        try:
            # Held: no question of theirs slips in from the API while the quota and
            # the queue are counted and the run written.
            with quota.held(db, due.user_id):
                run_id = _fire(db, due, at, offered_models)
        except (IntegrityError, OperationalError) as e:  # a lost race, or a busy database
            db.rollback()
            log.warning("schedule %s: occurrence left to the next pass (%s)", row.id,
                        type(e).__name__)
            continue
        if run_id is not None:
            made.append(run_id)
    return made
