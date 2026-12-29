"""A small sliding-window limiter for login and registration (threat T6).

Where the hits are counted decides how many processes may serve:

- **In the memory of the process** (the default): right for one `arpent-api`
  serving a handful of people. Several workers would each count alone and
  loosen every limit by their number, so `arpent-api` refuses to start with
  more than one worker (`__main__.workers_problem`) rather than let that
  happen silently.
- **In Redis**, once `ARPENT_REDIS_URL` is set (`redis_store.py`): every
  process, on every machine, counts in the same place, and five failed logins
  are five whoever answered them. The clock is Redis's own, so theirs need
  not agree.

Either way an attempt is counted and judged in one step (`take`), before the
work the limit protects: requests that arrive together cannot all pass a limit
that none of them has reached yet.

A Redis that does not answer **refuses** (`Unavailable`, a 503 for the visitor):
a limit that guards the passwords and the bill must not be lifted by an outage,
and falling back to the process's memory would do exactly that, by the number
of workers and with nothing said. Same spirit as `budget.check`, which pauses
the paid requests when their ledger cannot be read. What is refused meanwhile
is only what is limited (signing in, registering, a new message to the
assistant, a BrightData test); open sessions and every page go on.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Optional

from .. import redis_store

log = logging.getLogger(__name__)

# A window is a sorted set of hits scored by their time on Redis's own clock
# (TIME, in ms). ARGV: the window in ms, the limit, a name for this hit.
#
# Counting and deciding are one script, so one step for every process: of the
# requests that arrive at the same instant, `limit` pass and no more. Asking
# first and counting later (as this module once did, with the password check
# in between) lets through everything that arrives before the first count.
#
# All the keys are read before any is written: a hit is counted on each of them
# or on none. A refusal counts nothing, so hammering a closed door does not
# keep it closed. The hit takes a name of its own (two in the same millisecond
# are two) and the key expires with its last hit: nothing is left behind by an
# address seen once.
_TAKE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = tonumber(ARGV[1])
local since = string.format('%.0f', now - window)
for _, key in ipairs(KEYS) do
  if redis.call('ZCOUNT', key, since, '+inf') >= tonumber(ARGV[2]) then
    return 0
  end
end
for _, key in ipairs(KEYS) do
  redis.call('ZREMRANGEBYSCORE', key, '-inf', '(' .. since)
  redis.call('ZADD', key, now, ARGV[3])
  redis.call('PEXPIRE', key, window)
end
return 1
"""


class Unavailable(RuntimeError):
    """The shared counters cannot be reached: the request is refused (503,
    `main.limits_unavailable`), never let through uncounted."""


# In memory, a key whose window has emptied is dropped when the table has
# doubled since the last look (and holds this many at least): addresses and
# e-mails seen once must not pile up for the life of the process.
SWEEP_AT = 1024


class RateLimiter:
    """`limit` attempts per key within `window_s`. `name` tells the limiters
    apart in Redis; the keys themselves are stored hashed (they are addresses
    and e-mails)."""

    def __init__(self, name: str, limit: int, window_s: float) -> None:
        self.name = name
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[tuple[float, str]]] = {}
        self._sweep_at = SWEEP_AT
        self._lock = threading.Lock()

    def _window(self, key: str, t: float) -> deque[tuple[float, str]]:
        hits = self._hits.setdefault(key, deque())
        while hits and t - hits[0][0] > self.window_s:
            hits.popleft()
        return hits

    def _sweep(self, t: float) -> None:
        if len(self._hits) < self._sweep_at:
            return
        for key in [k for k, hits in self._hits.items()
                    if not hits or t - hits[-1][0] > self.window_s]:
            del self._hits[key]
        self._sweep_at = max(SWEEP_AT, 2 * len(self._hits))

    def _shared(self, keys: tuple[str, ...]) -> list[str]:
        return [f"{redis_store.PREFIX}limit:{self.name}:"
                + hashlib.sha256(k.encode()).hexdigest()[:32] for k in keys]

    def take(self, *keys: str) -> Optional[str]:
        """Count one attempt on every key, unless one of them is at its limit:
        then nothing is counted and None comes back (the caller answers 429).
        One atomic step, to call *before* the work the limit protects.

        What comes back otherwise names the attempt (and is truthy):
        `give_back` takes it to uncount this attempt, where it turns out not
        to be one the limit is about."""
        # equivalent mutant: any length (None: 32 bytes) does, the name only has to be unique
        attempt = secrets.token_hex(8)
        if redis_store.enabled():
            names = self._shared(keys)
            window_ms = int(self.window_s * 1000)
            try:
                taken = redis_store.run(lambda r: r.eval(
                    _TAKE, len(names), *names, window_ms, self.limit, attempt))
            except redis_store.Unavailable as e:
                log.error("rate limit %s: Redis did not answer (%s), request refused", self.name, e)
                raise Unavailable(self.name) from None
            return attempt if int(taken) == 1 else None
        t = time.monotonic()
        with self._lock:
            self._sweep(t)
            windows = [self._window(k, t) for k in keys]
            if any(len(hits) >= self.limit for hits in windows):
                return None
            for hits in windows:
                hits.append((t, attempt))
        return attempt

    def give_back(self, attempt: str, *keys: str) -> None:
        """Uncount the attempt `take` named, and that one only: what others
        failed meanwhile stays counted."""
        if redis_store.enabled():
            names = self._shared(keys)

            def uncount(r: Any) -> None:
                # Not a transaction: a Redis at its memory ceiling refuses whatever
                # is queued in a MULTI, and each removal stands on its own.
                # equivalent mutant: None is as falsy as False
                pipe = r.pipeline(transaction=False)
                for name in names:
                    pipe.zrem(name, attempt)
                pipe.execute()

            self._forget(uncount, "attempt not given back")
            return
        with self._lock:
            for k in keys:
                if k in self._hits:
                    self._hits[k] = deque(hit for hit in self._hits[k] if hit[1] != attempt)

    def reset(self, *keys: str) -> None:
        if redis_store.enabled():
            names = self._shared(keys)
            self._forget(lambda r: r.delete(*names), "window not cleared")
            return
        with self._lock:
            for k in keys:
                self._hits.pop(k, None)

    def _forget(self, command: Callable[[Any], Any], otherwise: str) -> None:
        try:
            redis_store.run(command)
        except redis_store.Unavailable as e:
            # Called once the person is let in: refusing now would undo what
            # succeeded. Too much stays counted, never too little, and the
            # window ends by itself.
            log.warning("rate limit %s: Redis did not answer (%s), %s", self.name, e, otherwise)


# Failed logins per client IP and per targeted e-mail.
LOGIN = RateLimiter("login", limit=5, window_s=15 * 60)
# Invite checks and registrations per IP: invite tokens are unguessable, this
# only stops a script from hammering the endpoint.
REGISTER = RateLimiter("register", limit=20, window_s=15 * 60)
# Assistant messages per user: each one can cost real LLM tokens.
CHAT = RateLimiter("chat", limit=30, window_s=10 * 60)
# BrightData connection tests per admin: each one is a real, billed request.
BRD_TEST = RateLimiter("brd_test", limit=10, window_s=10 * 60)
