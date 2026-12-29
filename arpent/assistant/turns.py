"""A chat turn runs on its own: leaving the page does not stop it.

The turn used to live inside the HTTP request and stopped when the browser
went away, so a person who asked a long question and closed the tab lost
the answer. Now:

- the turn is an `asyncio` task of the API process, kept in `Turns`; the SSE
  response only *follows* it, and dropping that response leaves it running;
- what it said so far is kept with it (`Live`), and anyone may follow it again
  from its first word: a page reloaded, a connection that dropped, a second tab
  (`GET /chats/{id}/stream`); with several API processes the request may land
  on another one, which reads the copy the turn keeps in Redis (`relay.py`);
- an `agent_runs` row (status `running`) marks the conversation as being
  answered, with `started_at`: a person who comes back sees « l'agent
  réfléchit depuis 1 min 12 s », then the answer, read from the database
  where the turn writes every step as it goes;
- one turn at a time per conversation; its tools get `CHAT_BUDGET_S` in all,
  after which the model answers with what it has (a person is waiting: three
  live `get_listing` of 180 s each made an 11-minute turn), and the turn is cut
  at `CHAT_TIMEOUT_S`; one left `running` by an API that died gives no sign of
  life any more and is ended by `runs.sweep`, never replayed (it may have spent
  paid searches);
- the person can stop it (`stop`): the run is marked `stopped`, the task is
  cancelled — at once when it runs here, else by `runs.watch` — and what was
  already written stays, closed as an interrupted answer (`service.answer`).
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..appdb import db as appdb, models, quota
from ..appdb.models import AgentRun, Chat, ChatMessage, Document, now
from . import loop, relay, runs, service
from .runs import PENDING

CHAT_BUDGET_S = 600.0
CHAT_TIMEOUT_S = CHAT_BUDGET_S + runs.ANSWER_MARGIN_S
CLOSE_S = 3.0  # what is left of docker's 10 s once the open requests had theirs

log = logging.getLogger(__name__)

# The messages the page draws: the person's words and the assistant's answers.
# The tool plumbing between them stays in the database.
SHOWN = or_(ChatMessage.role == "user",
            and_(ChatMessage.role == "assistant",
                 or_(ChatMessage.content != "", ChatMessage.meta.is_not(None))))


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


def failure(db: Session, chat_id: str) -> Optional[str]:
    """Why the last question of this conversation has no whole answer, or None: its
    process stopped, its time ran out, its first model call was refused. The page used
    to show the question and nothing else. A model that failed later on is told by the
    answer itself (`loop.MODEL_FAILED`)."""
    run = db.scalar(select(AgentRun).where(AgentRun.chat_id == chat_id)
                    .order_by(AgentRun.created_at.desc(), AgentRun.started_at.desc())
                    .limit(1))  # equivalent mutant: `scalar` reads the first row only
    if run is None or run.status != "error":
        return None
    last = db.execute(select(ChatMessage.role, ChatMessage.meta)
                      .where(ChatMessage.chat_id == chat_id).order_by(ChatMessage.id.desc())
                      .limit(1)).first()  # equivalent mutant: `first` reads one row only
    # Only the message that closes an answer has a `meta` (`Recorder.save_new`).
    if last is not None and last.role == "assistant" and last.meta is not None:
        return run.error if json.loads(last.meta).get("stopped") else None
    return run.error


class Busy(Exception):
    """This conversation is already being answered."""


BUSY = "une réponse est déjà en cours dans cette conversation"


def begin(db: Session, chat: Chat, text: str, model: Optional[str],
          council: Optional[str] = None) -> AgentRun:
    """Mark the conversation as being answered, or refuse a second turn (`Busy`) or
    one the person has no question left for (`quota.Exhausted`). `council` is the
    specialists' model the person chose: None keeps the conversation's, "" goes back to the
    default (`service._specialists_model`). Stored only once the turn is accepted."""
    runs.sweep(db)
    chat_id, user_id, agent_id = chat.id, chat.user_id, chat.agent_id

    def write() -> AgentRun:
        # Held: the person's other requests, in any process, look and count after us.
        with quota.held(db, user_id):
            if pending(db, chat_id) is not None:
                raise Busy(BUSY)
            quota.require(db, db.scalars(
                select(models.User).where(models.User.id == user_id)).one())
            if council is not None:
                chat.council_model = council or None
            run = AgentRun(user_id=user_id, agent_id=agent_id, chat_id=chat_id,
                           question=text, model=model, status="running", started_at=now(),
                           alive_at=now())
            db.add(run)
            db.commit()
            return run

    try:
        return write()
    except IntegrityError:
        # A run was written in this conversation by a request that held nothing (an API
        # of the version before, during a deployment), and the database lets one be
        # pending per conversation (`uq_agent_runs_chat_pending`). Looked at again, the
        # conversation is busy, or free once more if that answer has already ended.
        # What the database refuses twice is something else (a conversation deleted
        # meanwhile), and not ours to rename.
        return write()


@dataclass
class Follower:
    """What one SSE response reads; closed when the browser goes away."""

    queue: asyncio.Queue[Optional[loop.LoopEvent]] = field(default_factory=asyncio.Queue)
    closed: bool = False

    def put(self, ev: Optional[loop.LoopEvent]) -> None:
        if not self.closed:  # nobody reads it any more: drop, the database has it
            self.queue.put_nowait(ev)

    async def events(self, every: Optional[float] = None) -> AsyncIterator[loop.LoopEvent]:
        """`every`: a `ping` after that many seconds of silence."""
        try:
            while True:
                try:
                    async with asyncio.timeout(every):
                        ev = await self.queue.get()
                except TimeoutError:
                    yield loop.LoopEvent("ping")
                    continue
                if ev is None:
                    return
                yield ev
        finally:
            self.closed = True


@dataclass
class Live:
    """A turn being written, with all it said: a page that comes back reads it
    from its first word, cards and tools included, then goes on following it.
    Used on the event loop only, so nothing is said between the two."""

    # Messages shown in the conversation before its question.
    baseline: int
    log: list[loop.LoopEvent] = field(default_factory=list)
    followers: list[Follower] = field(default_factory=list)
    ended: bool = False
    # With ARPENT_REDIS_URL: the copy the other API processes follow (`relay.py`).
    copy: Optional[relay.Writer] = None

    def say(self, ev: loop.LoopEvent) -> None:
        self.log.append(ev)
        if self.copy is not None:
            self.copy.say(ev)
        # One that left is forgotten here: each reconnection adds another.
        self.followers = [f for f in self.followers if not f.closed]
        for f in self.followers:
            f.put(ev)

    def end(self) -> None:
        self.ended = True
        if self.copy is not None:
            self.copy.end()
        for f in self.followers:
            f.put(None)

    def follow(self) -> Follower:
        """What it says from now on; `said()` is what came before."""
        follower = Follower()
        self.followers.append(follower)
        if self.ended:
            follower.put(None)
        return follower

    def said(self) -> list[loop.LoopEvent]:
        """Everything so far, each run of words as one event."""
        return relay.merged(self.log)


def _shown(chat_id: str) -> int:
    with appdb.session() as db:
        return db.scalar(select(func.count()).select_from(ChatMessage).where(
            ChatMessage.chat_id == chat_id, SHOWN)) or 0


@dataclass
class Turns:
    """The turns running in this API process (held on `app.state`)."""

    timeout: float = CHAT_TIMEOUT_S
    budget: float = CHAT_BUDGET_S
    tasks: set[asyncio.Task[None]] = field(default_factory=set)
    by_run: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    live: dict[str, Live] = field(default_factory=dict)  # by run, until it ends
    poll: Optional[float] = None  # `runs.STOP_POLL_S`

    def cancel(self, run_id: str) -> None:
        """Cancel the turn answering `run_id`, if this process runs it."""
        task = self.by_run.get(run_id)
        if task is not None:
            task.cancel()

    async def close(self, timeout: float = CLOSE_S) -> None:
        """The API is stopping: each answer keeps what it said and is closed as
        interrupted. Uvicorn dies of the signal it caught before `asyncio` cancels
        anything: left to that, the runs stayed « en cours » with nobody behind."""
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)

    def start(self, helper: service.Assistant, run_id: str, user_id: str, chat_id: str,
              text: str, model: Optional[str], document_ids: list[str],
              form: Optional[dict[str, Any]] = None) -> Follower:
        """`form`: the criteria of a message sent from the search form."""
        baseline = _shown(chat_id)
        # Kept in Redis as long as the turn may last, then as long as it takes to
        # find out that its process died (`runs.sweep`).
        live = self.live[run_id] = Live(baseline=baseline, copy=relay.writer(
            run_id, baseline, self.timeout + runs.DEAD_S))
        follower = live.follow()
        task = asyncio.create_task(self._run(helper, run_id, user_id, chat_id, text, model,
                                             document_ids, live, form))
        self.tasks.add(task)  # a task nobody references can be collected mid-run
        self.by_run[run_id] = task
        task.add_done_callback(self.tasks.discard)
        task.add_done_callback(lambda _: self.by_run.pop(run_id, None))
        task.add_done_callback(lambda _: self.live.pop(run_id))
        # The streams end with the turn, even one that broke before saying so.
        task.add_done_callback(lambda _: live.end())
        return follower

    async def _run(self, helper: service.Assistant, run_id: str, user_id: str, chat_id: str,
                   text: str, model: Optional[str], document_ids: list[str],
                   live: Live, form: Optional[dict[str, Any]] = None) -> None:
        error: Optional[str] = None
        current = asyncio.current_task()
        watcher = asyncio.create_task(runs.watch(run_id, current, self.poll)) if current else None
        with appdb.session() as db:
            try:
                chat = db.scalar(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id))
                if chat is None:  # deleted between the request and the task
                    error = "conversation introuvable"
                    live.say(loop.LoopEvent("error", {"message": error}))
                else:
                    docs = _own_documents(db, user_id, document_ids)
                    async with asyncio.timeout(self.timeout):
                        async for ev in service.answer(helper, db, chat, text, model,
                                                       documents=docs, budget=self.budget,
                                                       form=form, interactive=True):
                            if ev.type == "error":
                                error = str(ev.data.get("message") or "échec")
                            live.say(ev)
            except TimeoutError:
                error = f"délai dépassé ({self.timeout:.0f} s)"
                live.say(loop.LoopEvent("error", {"message": error}))
            except asyncio.CancelledError:
                if current is None or not runs.stopped(run_id):
                    error = runs.INTERRUPTED  # the API is shutting down
                    raise
                current.uncancel()
                live.say(loop.LoopEvent("stopped"))
            except Exception as e:  # noqa: BLE001 — the run must end, whatever broke
                log.warning("turn %s failed: %s", run_id, type(e).__name__)
                error = f"échec : {type(e).__name__}"
                live.say(loop.LoopEvent("error", {"message": error}))
            finally:
                if watcher is not None:
                    watcher.cancel()
                runs.finish(db, run_id, error)
                # Last: the page refetches when the stream ends, and must not
                # find the conversation still marked as being answered.
                live.end()


def _own_documents(db: Session, user_id: str, ids: list[str]) -> tuple[Document, ...]:
    if not ids:
        return ()
    rows = {d.id: d for d in db.scalars(select(Document).where(
        Document.id.in_(ids), Document.user_id == user_id))}
    return tuple(rows[i] for i in ids if i in rows)
