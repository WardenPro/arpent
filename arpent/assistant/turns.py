"""A chat turn runs on its own: leaving the page does not stop it.

The turn used to live inside the HTTP request and stopped when the browser
went away, so a person who asked a long question and closed the tab lost
the answer. Now:

- the turn is an `asyncio` task of the API process, kept in `Turns`; the SSE
  response only *follows* it, and dropping that response leaves it running;
- an `agent_runs` row (status `running`) marks the conversation as being
  answered, with `started_at`: a person who comes back sees « l'agent
  réfléchit depuis 1 min 12 s », then the answer, read from the database
  where the turn writes every step as it goes;
- one turn at a time per conversation; its tools get `CHAT_BUDGET_S` in all,
  after which the model answers with what it has (a person is waiting: three
  live `get_listing` of 180 s each made an 11-minute turn), and the turn is cut
  at `CHAT_TIMEOUT_S`; one left `running` by a stopped API is ended by
  `runs.sweep`, never replayed (it may have spent paid searches);
- the person can stop it (`stop`): the run is marked `stopped`, the task is
  cancelled — at once when it runs here, else by `runs.watch` — and what was
  already written stays, closed as an interrupted answer (`service.answer`).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..appdb import db as appdb
from ..appdb.models import AgentRun, Chat, Document, now
from . import loop, runs, service

CHAT_BUDGET_S = 600.0
CHAT_TIMEOUT_S = CHAT_BUDGET_S + runs.ANSWER_MARGIN_S

log = logging.getLogger(__name__)

PENDING = ("queued", "running")


def pending(db: Session, chat_id: str) -> Optional[AgentRun]:
    """The run answering this conversation now, if any."""
    return db.scalar(select(AgentRun).where(AgentRun.chat_id == chat_id,
                                            AgentRun.status.in_(PENDING))
                     .order_by(AgentRun.created_at.desc()).limit(1))


def pending_chats(db: Session, chat_ids: list[str]) -> set[str]:
    if not chat_ids:
        return set()
    return set(db.scalars(select(AgentRun.chat_id).where(
        AgentRun.chat_id.in_(chat_ids), AgentRun.status.in_(PENDING))))


def stop(db: Session, pool: Turns, chat_id: str) -> bool:
    """Stop the answer being written in this conversation; False when none was."""
    run = pending(db, chat_id)
    if run is None or not runs.stop(db, run.id):
        return False
    pool.cancel(run.id)
    return True


class Busy(Exception):
    """This conversation is already being answered."""


def begin(db: Session, chat: Chat, text: str, model: Optional[str],
          council: Optional[str] = None) -> AgentRun:
    """Mark the conversation as being answered, or refuse a second turn. `council` is the
    specialists' model the person chose: None keeps the conversation's, "" goes back to the
    default (`service._specialists_model`). Stored only once the turn is accepted."""
    runs.sweep(db)
    if pending(db, chat.id) is not None:
        raise Busy("une réponse est déjà en cours dans cette conversation")
    if council is not None:
        chat.council_model = council or None
    run = AgentRun(user_id=chat.user_id, agent_id=chat.agent_id, chat_id=chat.id,
                   question=text, model=model, status="running", started_at=now())
    db.add(run)
    db.commit()
    return run


@dataclass
class Follower:
    """What one SSE response reads; closed when the browser goes away."""

    queue: asyncio.Queue[Optional[loop.LoopEvent]] = field(default_factory=asyncio.Queue)
    closed: bool = False

    def put(self, ev: Optional[loop.LoopEvent]) -> None:
        if not self.closed:  # nobody reads it any more: drop, the database has it
            self.queue.put_nowait(ev)

    async def events(self) -> AsyncIterator[loop.LoopEvent]:
        try:
            while (ev := await self.queue.get()) is not None:
                yield ev
        finally:
            self.closed = True


@dataclass
class Turns:
    """The turns running in this API process (held on `app.state`)."""

    timeout: float = CHAT_TIMEOUT_S
    budget: float = CHAT_BUDGET_S
    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    by_run: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    poll: Optional[float] = None  # `runs.STOP_POLL_S`

    def cancel(self, run_id: str) -> None:
        """Cancel the turn answering `run_id`, if this process runs it."""
        task = self.by_run.get(run_id)
        if task is not None:
            task.cancel()

    def start(self, helper: service.Assistant, run_id: str, user_id: str, chat_id: str,
              text: str, model: Optional[str], document_ids: list[str],
              form: Optional[dict[str, Any]] = None) -> Follower:
        """`form`: the criteria of a message sent from the search form."""
        follower = Follower()
        task = asyncio.create_task(self._run(helper, run_id, user_id, chat_id, text, model,
                                             document_ids, follower, form))
        self.tasks.add(task)  # a task nobody references can be collected mid-run
        self.by_run[run_id] = task
        task.add_done_callback(self.tasks.discard)
        task.add_done_callback(lambda _: self.by_run.pop(run_id, None))
        # The stream ends with the turn, even one that broke before saying so.
        task.add_done_callback(lambda _: follower.put(None))
        return follower

    async def _run(self, helper: service.Assistant, run_id: str, user_id: str, chat_id: str,
                   text: str, model: Optional[str], document_ids: list[str],
                   follower: Follower, form: Optional[dict[str, Any]] = None) -> None:
        error: Optional[str] = None
        current = asyncio.current_task()
        watcher = asyncio.create_task(runs.watch(run_id, current, self.poll)) if current else None
        with appdb.session() as db:
            try:
                chat = db.scalar(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id))
                if chat is None:  # deleted between the request and the task
                    error = "conversation introuvable"
                    follower.put(loop.LoopEvent("error", {"message": error}))
                else:
                    docs = _own_documents(db, user_id, document_ids)
                    async with asyncio.timeout(self.timeout):
                        async for ev in service.answer(helper, db, chat, text, model,
                                                       documents=docs, budget=self.budget,
                                                       form=form):
                            if ev.type == "error":
                                error = str(ev.data.get("message") or "échec")
                            follower.put(ev)
            except TimeoutError:
                error = f"délai dépassé ({self.timeout:.0f} s)"
                follower.put(loop.LoopEvent("error", {"message": error}))
            except asyncio.CancelledError:
                if not runs.stopped(run_id):
                    raise  # the API is shutting down
                current.uncancel()  # type: ignore[union-attr]
                follower.put(loop.LoopEvent("stopped", {}))
            except Exception as e:  # noqa: BLE001 — the run must end, whatever broke
                log.warning("turn %s failed: %s", run_id, type(e).__name__)
                error = f"échec : {type(e).__name__}"
                follower.put(loop.LoopEvent("error", {"message": error}))
            finally:
                if watcher is not None:
                    watcher.cancel()
                db.rollback()
                db.expire_all()  # read the run afresh: it may have been stopped meanwhile
                run = db.get(AgentRun, run_id)
                if run is not None and run.status == "running":
                    runs.finish(db, run, error)
                # Last: the page refetches when the stream ends, and must not
                # find the conversation still marked as being answered.
                follower.put(None)


def _own_documents(db: Session, user_id: str, ids: list[str]) -> tuple[Document, ...]:
    if not ids:
        return ()
    rows = {d.id: d for d in db.scalars(select(Document).where(
        Document.id.in_(ids), Document.user_id == user_id))}
    return tuple(rows[i] for i in ids if i in rows)
