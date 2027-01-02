"""An answer being written, followed from another API process.

A chat turn is a task of the process that received the question, and what it
said so far is kept in that process (`turns.Live`). With one process a page
that comes back always finds it. With several (`arpent-api --workers N`, which
needs ARPENT_REDIS_URL), the reload lands on any of them: the others used to
answer 204 and the page fell back to reading the conversation every few
seconds, without the words as they come.

So the process that writes an answer also copies it, event by event, into a
Redis stream (`Writer`), and any other process reads it from its first event
(`open`, then `Remote.events`). Nothing here is a source of truth: the
conversation is in the app database, as before. Hence:

- the turn never waits for Redis: it hands its events to a task of its own,
  and a Redis that fails stops the copy, not the answer (the other processes
  go back to 204, the page to reading the conversation);
- a reader that loses Redis, or whose writer died, ends its stream: the page
  comes back by itself (`useChatStream.ts`) and is told where the answer is;
- the stream expires by itself, shortly after the answer ends or, if its
  process died, once the longest turn would have ended.

Needs Redis 6.2 or later (exclusive stream ranges).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from itertools import groupby
from typing import Any, Optional

from .. import redis_store
from .loop import LoopEvent

log = logging.getLogger(__name__)

# How often a process that follows another one's answer looks for what is new.
POLL_S = 0.25
# How long an ended answer stays readable: the readers already there see its
# end at their next look, and nobody new comes (the run is no longer pending).
ENDED_KEEP_S = 30


def key(run_id: str) -> str:
    return f"{redis_store.PREFIX}turn:{run_id}"


def merged(events: Iterable[LoopEvent]) -> list[LoopEvent]:
    """The same events, each run of words as one."""
    out: list[LoopEvent] = []
    for words, evs in groupby(events, key=lambda e: e.type == "token"):
        if words:
            out.append(LoopEvent("token", {"text": "".join(e.data["text"] for e in evs)}))
        else:
            out.extend(evs)
    return out


_writing: set[asyncio.Task[None]] = set()  # a task nobody references can be collected mid-run


@dataclass
class Writer:
    """Copies what one turn says into its Redis stream. Used on the event loop."""

    run_id: str
    baseline: int
    keep_s: float  # the longest the turn may last
    queue: asyncio.Queue[Optional[LoopEvent]] = field(default_factory=asyncio.Queue)
    closed: bool = False  # ended, or given up: nothing more is taken

    def start(self) -> Writer:
        task = asyncio.create_task(self._drain())
        _writing.add(task)
        task.add_done_callback(_writing.discard)
        return self

    def say(self, ev: LoopEvent) -> None:
        if not self.closed:
            self.queue.put_nowait(ev)

    def end(self) -> None:
        if not self.closed:
            self.closed = True
            self.queue.put_nowait(None)

    def _push(self, r: Any, entries: list[dict[str, str]], ended: bool) -> None:
        name = key(self.run_id)
        pipe = r.pipeline()
        for entry in entries:
            pipe.xadd(name, entry)
        pipe.expire(name, ENDED_KEEP_S if ended else int(self.keep_s))
        pipe.execute()

    async def _drain(self) -> None:
        # The head goes first and at once: a reader never finds a stream without
        # it, and finds one as soon as the turn has started.
        entries = [{"head": json.dumps({"baseline": self.baseline})}]
        # equivalent mutant: None is as falsy as False, and only the truth of it is read
        ended = False
        while True:
            try:
                await asyncio.to_thread(redis_store.run, partial(self._push, entries=entries,
                                                                 ended=ended))
            except redis_store.Unavailable as e:
                self.closed = True
                log.warning("turn %s: no longer copied to Redis (%s), other processes "
                            "cannot follow it live", self.run_id, e)
                return
            if ended:
                return
            batch = [await self.queue.get()]
            while not self.queue.empty():
                batch.append(self.queue.get_nowait())
            ended = None in batch
            # equivalent mutant: ensure_ascii=None is as falsy as False
            entries = [{"event": json.dumps({"type": e.type, "data": e.data}, ensure_ascii=False)}
                       for e in merged(e for e in batch if e is not None)]
            if ended:
                entries.append({"end": "1"})


def writer(run_id: str, baseline: int, keep_s: float) -> Optional[Writer]:
    """The copy of a turn that starts, or None without Redis."""
    return Writer(run_id, baseline, keep_s).start() if redis_store.enabled() else None


def _event(fields: dict[str, str]) -> Optional[LoopEvent]:
    if "event" not in fields:
        return None
    ev = json.loads(fields["event"])
    return LoopEvent(ev["type"], ev["data"])


@dataclass
class Remote:
    """A turn another process is writing, read from Redis."""

    run_id: str
    baseline: int
    log: list[LoopEvent]
    last: str  # the id of the last entry read
    ended: bool
    alive: Callable[[], bool]  # is the run still being answered? (the app database)

    def said(self) -> list[LoopEvent]:
        """Everything read so far, each run of words as one event."""
        return merged(self.log)

    def _more(self) -> list[tuple[str, dict[str, str]]]:
        rows: list[tuple[str, dict[str, str]]] = redis_store.run(
            lambda r: r.xrange(key(self.run_id), min=f"({self.last}"))
        return rows

    async def events(self, every: Optional[float] = None) -> AsyncIterator[LoopEvent]:
        """What it says from now on, until it ends. `every`: after that many
        seconds of silence, a `ping`, and a look at the run itself: a writer that
        died, or lost Redis, never writes its end."""
        quiet_since = time.monotonic()
        while not self.ended:
            try:
                rows = await asyncio.to_thread(self._more)
            except redis_store.Unavailable as e:
                log.warning("turn %s: Redis did not answer (%s), stream ended", self.run_id, e)
                return
            for entry_id, fields in rows:
                self.last = entry_id
                if "end" in fields:
                    self.ended = True
                    # equivalent mutant: `return` too, nothing is left to do after the end
                    break
                if (ev := _event(fields)) is not None:
                    yield ev
            if rows:
                quiet_since = time.monotonic()
            # equivalent mutant: `>`, two readings of the clock are never exactly `every` apart
            elif every is not None and time.monotonic() - quiet_since >= every:
                if not await asyncio.to_thread(self.alive):
                    return
                yield LoopEvent("ping")
                quiet_since = time.monotonic()
            if not self.ended:
                await asyncio.sleep(POLL_S)


def open(run_id: str, alive: Callable[[], bool]) -> Optional[Remote]:  # noqa: A001 — relay.open reads well
    """The turn answering `run_id`, when another process copies it to Redis;
    None when there is nothing to follow there (no Redis, no copy, Redis down)."""
    if not redis_store.enabled():
        return None
    try:
        rows = redis_store.run(lambda r: r.xrange(key(run_id)))
    except redis_store.Unavailable as e:
        log.warning("turn %s: Redis did not answer (%s), not followed live", run_id, e)
        return None
    if not rows or "head" not in rows[0][1]:
        return None
    head = json.loads(rows[0][1]["head"])
    events = [ev for _, fields in rows if (ev := _event(fields)) is not None]
    return Remote(run_id, int(head["baseline"]), events, rows[-1][0],
                  any("end" in fields for _, fields in rows), alive)
