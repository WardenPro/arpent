"""`/metrics` in the Prometheus text format (lot 11), off unless ARPENT_METRICS=1.

Hand-written rather than prometheus_client: a counter and a histogram per
route are all the dashboard needs, and one dependency fewer is one audit
fewer. Requests are labelled by route *template* (`/api/v1/chats/{chat_id}`),
never by raw path, so the series stay few whatever the URLs look like; a
path no route matched is `other`.

The endpoint answers before the session check: Prometheus has no cookie.
It is meant for the private network only — the Caddyfile refuses /metrics
from outside (THREAT_MODEL T18).

Several API processes (`arpent-api --workers N`, with ARPENT_REDIS_URL): a
scrape lands on one of them, and counters read from a process picked at random
go up and down. Each process therefore adds what it counted to one Redis hash,
at most `FLUSH_S` after a request, and `/metrics` renders that hash: the site's
counters, whoever answers. Only `arpent_process_start_time_seconds` stays the
answering process's own. A Redis that does not answer keeps the counts in the
process for the next time and answers the scrape 503: Prometheus then shows the
target down, which is true, rather than figures that would look like a reset.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import defaultdict
from collections.abc import Mapping
from functools import partial
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .. import redis_store

log = logging.getLogger(__name__)

BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
# The Redis hash every process adds its counts to, and how long a count may
# wait in its process before it is added.
SHARED = f"{redis_store.PREFIX}metrics"
FLUSH_S = 5.0


def enabled() -> bool:
    return os.getenv("ARPENT_METRICS", "0") == "1"


class Registry:
    def __init__(self) -> None:
        self.requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self.buckets: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0] * len(BUCKETS))
        self.sums: dict[tuple[str, str], float] = defaultdict(float)
        self.counts: dict[tuple[str, str], int] = defaultdict(int)
        self.started = time.time()

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        self.requests[(method, route, status)] += 1
        key = (method, route)
        self.sums[key] += seconds
        self.counts[key] += 1
        row = self.buckets[key]
        for i, bound in enumerate(BUCKETS):
            if seconds <= bound:
                row[i] += 1

    def take(self) -> dict[str, float]:
        """Every count under a name of its own, and the registry back to zero:
        what this process adds to the shared hash."""
        out: dict[str, float] = {}
        for (method, route, status), n in self.requests.items():
            out[json.dumps(["requests", method, route, status])] = n
        for (method, route), row in self.buckets.items():
            for i, n in enumerate(row):
                out[json.dumps(["bucket", method, route, i])] = n
        for (method, route), seconds in self.sums.items():
            out[json.dumps(["sum", method, route])] = seconds
        for (method, route), n in self.counts.items():
            out[json.dumps(["count", method, route])] = n
        for counted in (self.requests, self.buckets, self.sums, self.counts):
            counted.clear()
        return out

    def absorb(self, counts: Mapping[str, float | str]) -> None:
        """Add counts named as `take` names them: the shared hash (whose values
        Redis returns as text), or what could not be sent to it."""
        for name, value in counts.items():
            kind, method, route, *rest = json.loads(name)
            if kind == "requests":
                self.requests[(method, route, rest[0])] += int(value)
            elif kind == "bucket":
                self.buckets[(method, route)][rest[0]] += int(value)
            elif kind == "sum":
                self.sums[(method, route)] += float(value)
            else:
                self.counts[(method, route)] += int(value)

    def render(self) -> str:
        out = ["# HELP arpent_http_requests_total Requests answered, by route and status.",
               "# TYPE arpent_http_requests_total counter"]
        for (method, route, status), n in sorted(self.requests.items()):
            out.append(f'arpent_http_requests_total{{method="{method}",route="{route}",status="{status}"}} {n}')
        out += ["# HELP arpent_http_request_seconds Time to the end of the response.",
                "# TYPE arpent_http_request_seconds histogram"]
        for (method, route), row in sorted(self.buckets.items()):
            labels = f'method="{method}",route="{route}"'
            for bound, n in zip(BUCKETS, row, strict=True):
                out.append(f'arpent_http_request_seconds_bucket{{{labels},le="{bound}"}} {n}')
            out.append(f'arpent_http_request_seconds_bucket{{{labels},le="+Inf"}} {self.counts[(method, route)]}')
            out.append(f"arpent_http_request_seconds_sum{{{labels}}} {self.sums[(method, route)]:.6f}")
            out.append(f"arpent_http_request_seconds_count{{{labels}}} {self.counts[(method, route)]}")
        out += ["# HELP arpent_process_start_time_seconds Start of this process (Unix time).",
                "# TYPE arpent_process_start_time_seconds gauge",
                f"arpent_process_start_time_seconds {self.started:.0f}"]
        return "\n".join(out) + "\n"


def _add(r: Any, counts: Mapping[str, float]) -> None:
    pipe = r.pipeline()
    for name, n in counts.items():
        if isinstance(n, float):
            pipe.hincrbyfloat(SHARED, name, n)
        else:
            pipe.hincrby(SHARED, name, n)
    pipe.execute()


class Metrics:
    """Outermost middleware: times every request, serves /metrics itself."""

    def __init__(self, app: ASGIApp, registry: Registry | None = None) -> None:
        self.app, self.registry = app, registry or Registry()
        # The flush to come, and the loop it waits on: a timer left on a loop
        # that closed (a test client opens one per request) will never fire.
        self._timer: asyncio.TimerHandle | None = None
        # equivalent mutant: not read before a timer exists, and set with it
        self._loop: asyncio.AbstractEventLoop | None = None
        self._flushing: set[asyncio.Task[bool]] = set()  # kept: a task nobody references can be collected

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] == "/metrics":
            body = await self._shared() if redis_store.enabled() else self.registry.render()
            if body is None:
                await _text(send, "# the shared counters (Redis) did not answer\n", 503)
            else:
                await _text(send, body)
            return
        status = 500  # what an exception escaping the app ends up as
        started = time.perf_counter()

        async def watch(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            route = getattr(scope.get("route"), "path", None) or "other"
            self.registry.observe(scope["method"], route, status, time.perf_counter() - started)
            loop = asyncio.get_running_loop()
            if redis_store.enabled() and (self._timer is None or self._loop is not loop):
                self._loop, self._timer = loop, loop.call_later(FLUSH_S, self._later)

    def _later(self) -> None:
        self._timer = None
        task = asyncio.create_task(self._flush())
        self._flushing.add(task)
        task.add_done_callback(self._flushing.discard)

    async def _flush(self) -> bool:
        """Add what this process counted to the shared hash. False when Redis did
        not take it: the counts go back to the registry, for the next time."""
        counts = self.registry.take()
        if not counts:
            return True
        try:
            await asyncio.to_thread(redis_store.run, partial(_add, counts=counts))
        except redis_store.Unavailable as e:
            self.registry.absorb(counts)
            log.warning("metrics: Redis did not answer (%s), counts kept in the process", e)
            return False
        return True

    async def _shared(self) -> str | None:
        """The counters of every process, this one's latest included; None when
        Redis does not answer."""
        if not await self._flush():
            return None
        try:
            counts = await asyncio.to_thread(redis_store.run, lambda r: r.hgetall(SHARED))
        except redis_store.Unavailable as e:
            log.warning("metrics: Redis did not answer (%s), scrape refused", e)
            return None
        site = Registry()
        site.started = self.registry.started
        site.absorb(counts)
        return site.render()


async def _text(send: Send, body: str, status: int = 200) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; version=0.0.4; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body.encode()})
