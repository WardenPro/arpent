"""The optional shared store: a Redis, named by ARPENT_REDIS_URL.

Optional as Postgres is (`ARPENT_APP_DB_URL`): unset, nothing here is used, the
`redis` package is not even imported, and each process keeps its state in its
own memory, as it always did. Set, the state that several API processes must
agree on lives there: the rate limits (`api/ratelimit.py`), the shared tier of
the response cache (`cache.py`), the answers being written (`assistant/relay.py`)
and the request counters (`api/metrics.py`).

Two rules hold for every caller:

- **The URL is a secret.** It carries the password, comes from the environment
  only, and is never logged nor put in an error: a failure is told by the *kind*
  of the exception (`Unavailable("ConnectionError")`), whose own message may
  quote the address or a piece of a URL that did not parse.
- **A Redis that does not answer is told, not hidden.** Every command goes
  through `run`, which raises `Unavailable`. What to do then is the caller's
  decision and is written where it is taken: a limit refuses (it never loosens
  in silence), a cache does without.

One plain Redis (or a primary with replicas): the limiter's scripts name
several keys at once, which a Redis Cluster does not allow.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Optional, TypeVar

ENV = "ARPENT_REDIS_URL"
# Every key of the site starts with this: one Redis can serve something else too.
PREFIX = "arpent:"
# To connect, and to wait for one answer. Short on purpose: a login must not hang
# on a Redis that is gone, it is refused at once (`ratelimit.Unavailable`).
TIMEOUT_S = 1.0

T = TypeVar("T")


class Unavailable(RuntimeError):
    """Redis is configured and did not do what was asked. The message is the
    kind of failure, never the URL."""


def url() -> Optional[str]:
    return os.getenv(ENV, "").strip() or None


def enabled() -> bool:
    return url() is not None


_clients: dict[str, Any] = {}
_lock = threading.Lock()


def _connect(address: str) -> Any:
    """A client for this URL; it connects at its first command. Its pool is safe
    to share between the threads of a process."""
    import redis

    return redis.Redis.from_url(address, decode_responses=True, socket_timeout=TIMEOUT_S,
                                socket_connect_timeout=TIMEOUT_S, health_check_interval=30)


def client() -> Any:
    """The process's client. `Unavailable` when no URL is set, when the `redis`
    package is missing (`pip install "arpent[redis]"`) or when the URL does not
    parse."""
    address = url()
    if address is None:
        raise Unavailable("NotConfigured")
    with _lock:
        found = _clients.get(address)
        if found is None:
            try:
                found = _clients[address] = _connect(address)
            except Exception as e:  # noqa: BLE001 — told by its kind only, see the module docstring
                raise Unavailable(type(e).__name__) from None
        return found


def run(command: Callable[[Any], T]) -> T:
    """`command(client)`, any failure turned into `Unavailable`."""
    found = client()
    try:
        return command(found)
    except Exception as e:  # noqa: BLE001 — told by its kind only, see the module docstring
        raise Unavailable(type(e).__name__) from None


def problem() -> Optional[str]:
    """Why the configured Redis cannot be used, in words for the person who
    starts the site; None when it answers, or when none is configured."""
    if not enabled():
        return None
    try:
        run(lambda r: r.ping())
    except Unavailable as e:
        if str(e) == "ModuleNotFoundError":
            return (f"{ENV} est défini mais le client Python « redis » n'est pas installé : "
                    'pip install "arpent[redis]"')
        return (f"{ENV} est défini mais Redis ne répond pas ({e}) : vérifiez l'adresse, "
                "le mot de passe et que le service tourne")
    return None


def dispose_all() -> None:
    """Close every client. For tests, and for a process about to fork."""
    with _lock:
        for found in _clients.values():
            # Closing a connection that is already dead may fail, and does not matter.
            with suppress(Exception):
                found.close()
        _clients.clear()
