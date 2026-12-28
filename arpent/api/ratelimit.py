"""A small sliding-window limiter for login and registration (threat T6).

Where the hits are counted decides how many processes may serve:

- **In the memory of the process** (the default): right for one `arpent-api`
  serving a handful of people. Several workers would each count alone and
  loosen every limit by their number, so `arpent-api` refuses to start with
  more than one worker (`__main__.workers_problem`) rather than let that
  happen silently.
- **In Redis**, once `ARPENT_REDIS_URL` is set (`redis_store.py`): every
  process, on every machine, counts in the same place, and five failed logins
  are five whoever answered them. Each operation is one script, so two
  processes never read a half-written window; the clock is Redis's own, so
  theirs need not agree.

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
from collections import defaultdict, deque

from .. import redis_store

log = logging.getLogger(__name__)

# Both scripts read Redis's clock (TIME, in ms) and keep a window as a sorted
# set of hits scored by their time. ARGV[1] is the window in ms.
#
# A hit drops what left the window, adds itself under a name of its own
# (ARGV[2]: two hits in the same millisecond are two hits) and lets the key
# expire with its last hit: nothing is left behind by an address seen once.
_HIT = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = tonumber(ARGV[1])
for i, key in ipairs(KEYS) do
  redis.call('ZREMRANGEBYSCORE', key, '-inf', string.format('(%.0f', now - window))
  redis.call('ZADD', key, now, ARGV[2] .. ':' .. i)
  redis.call('PEXPIRE', key, window)
end
return #KEYS
"""
# ARGV[2] is the limit. Read-only: asking never changes a window.
_BLOCKED = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local since = string.format('%.0f', now - tonumber(ARGV[1]))
for _, key in ipairs(KEYS) do
  if redis.call('ZCOUNT', key, since, '+inf') >= tonumber(ARGV[2]) then
    return 1
  end
end
return 0
"""


class Unavailable(RuntimeError):
    """The shared counters cannot be reached: the request is refused (503,
    `main.limits_unavailable`), never let through uncounted."""


class RateLimiter:
    """`limit` hits per key within `window_s`. `name` tells the limiters apart
    in Redis; the keys themselves are stored hashed (they are addresses and
    e-mails)."""

    def __init__(self, name: str, limit: int, window_s: float) -> None:
        self.name = name
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, t: float) -> deque[float]:
        hits = self._hits[key]
        while hits and t - hits[0] > self.window_s:
            hits.popleft()
        return hits

    def _shared(self, keys: tuple[str, ...]) -> list[str]:
        return [f"{redis_store.PREFIX}limit:{self.name}:"
                + hashlib.sha256(k.encode()).hexdigest()[:32] for k in keys]

    def _ask(self, script: str, keys: tuple[str, ...], *args: object) -> int:
        names = self._shared(keys)
        window_ms = int(self.window_s * 1000)
        try:
            return int(redis_store.run(
                lambda r: r.eval(script, len(names), *names, window_ms, *args)))
        except redis_store.Unavailable as e:
            log.error("rate limit %s: Redis did not answer (%s), request refused", self.name, e)
            raise Unavailable(self.name) from None

    def blocked(self, *keys: str) -> bool:
        if redis_store.enabled():
            return self._ask(_BLOCKED, keys, self.limit) == 1
        t = time.monotonic()
        with self._lock:
            return any(len(self._prune(k, t)) >= self.limit for k in keys)

    def hit(self, *keys: str) -> None:
        if redis_store.enabled():
            self._ask(_HIT, keys, secrets.token_hex(8))
            return
        t = time.monotonic()
        with self._lock:
            for k in keys:
                self._prune(k, t).append(t)

    def reset(self, *keys: str) -> None:
        if redis_store.enabled():
            names = self._shared(keys)
            try:
                redis_store.run(lambda r: r.delete(*names))
            except redis_store.Unavailable as e:
                # Called once the person is let in: refusing now would undo a
                # sign-in that succeeded. The window simply ends by itself.
                log.warning("rate limit %s: Redis did not answer (%s), window not cleared",
                            self.name, e)
            return
        with self._lock:
            for k in keys:
                self._hits.pop(k, None)


# Failed logins per client IP and per targeted e-mail.
LOGIN = RateLimiter("login", limit=5, window_s=15 * 60)
# Invite checks and registrations per IP: invite tokens are unguessable, this
# only stops a script from hammering the endpoint.
REGISTER = RateLimiter("register", limit=20, window_s=15 * 60)
# Assistant messages per user: each one can cost real LLM tokens.
CHAT = RateLimiter("chat", limit=30, window_s=10 * 60)
# BrightData connection tests per admin: each one is a real, billed request.
BRD_TEST = RateLimiter("brd_test", limit=10, window_s=10 * 60)
