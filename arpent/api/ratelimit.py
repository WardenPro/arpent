"""A small sliding-window limiter for login and registration (threat T6).

In memory and per process: right for one `arpent-api` serving a handful of
people. Several workers would each count alone and loosen every limit by
their number, so `arpent-api` refuses to start with WEB_CONCURRENCY > 1
(`__main__.single_worker_problem`) rather than let that happen silently.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, t: float) -> deque[float]:
        hits = self._hits[key]
        while hits and t - hits[0] > self.window_s:
            hits.popleft()
        return hits

    def blocked(self, *keys: str) -> bool:
        t = time.monotonic()
        with self._lock:
            return any(len(self._prune(k, t)) >= self.limit for k in keys)

    def hit(self, *keys: str) -> None:
        t = time.monotonic()
        with self._lock:
            for k in keys:
                self._prune(k, t).append(t)

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._hits.pop(k, None)


# Failed logins per client IP and per targeted e-mail.
LOGIN = RateLimiter(limit=5, window_s=15 * 60)
# Invite checks and registrations per IP: invite tokens are unguessable, this
# only stops a script from hammering the endpoint.
REGISTER = RateLimiter(limit=20, window_s=15 * 60)
# Assistant messages per user: each one can cost real LLM tokens.
CHAT = RateLimiter(limit=30, window_s=10 * 60)
# BrightData connection tests per admin: each one is a real, billed request.
BRD_TEST = RateLimiter(limit=10, window_s=10 * 60)
