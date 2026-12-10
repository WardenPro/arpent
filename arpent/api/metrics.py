"""`/metrics` in the Prometheus text format (lot 11), off unless ARPENT_METRICS=1.

Hand-written rather than prometheus_client: a counter and a histogram per
route are all the dashboard needs, and one dependency fewer is one audit
fewer. Requests are labelled by route *template* (`/api/v1/chats/{chat_id}`),
never by raw path, so the series stay few whatever the URLs look like; a
path no route matched is `other`.

The endpoint answers before the session check: Prometheus has no cookie.
It is meant for the private network only — the Caddyfile refuses /metrics
from outside (THREAT_MODEL T18).
"""
from __future__ import annotations

import os
import time
from collections import defaultdict

from starlette.types import ASGIApp, Message, Receive, Scope, Send

BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)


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


class Metrics:
    """Outermost middleware: times every request, serves /metrics itself."""

    def __init__(self, app: ASGIApp, registry: Registry | None = None) -> None:
        self.app, self.registry = app, registry or Registry()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] == "/metrics":
            await _text(send, self.registry.render())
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


async def _text(send: Send, body: str) -> None:
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"text/plain; version=0.0.4; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body.encode()})
