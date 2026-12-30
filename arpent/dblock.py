"""Keeps the two SQLite libraries of a process off listings.db at the same time.

Python's `sqlite3` and DuckDB's SQLite scanner each carry their own SQLite.
POSIX locks belong to a process, so neither library sees the locks of the other:
when one opens or closes the file while the other has it open, it rebuilds the
shared-memory index under it (the process dies of SIGBUS) and drops its locks,
and another process can then write over it (a corrupted file).

So every use of listings.db holds a side here, from before the file is opened
until it is closed. Users of one side run together; users of the two never do.
A process apart needs nothing: between processes the locks work.
"""
from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any, TypeVar

PYTHON, DUCKDB = 0, 1

T = TypeVar("T")

_changed = threading.Condition()
# For each side: how many holds each thread has, and how many threads wait.
_held: tuple[dict[int, int], dict[int, int]] = ({}, {})
_waiting = [0, 0]
# The side that goes first when both wait.
_turn = PYTHON


def acquire(side: int) -> int:
    """Enter `side`, waiting for the other to be free; returns what `release` takes.

    A thread already in may enter again. One that asks for the other side would
    wait for itself, and is refused.
    """
    me, other = threading.get_ident(), 1 - side
    with _changed:
        if me not in _held[side]:
            if me in _held[other]:
                raise RuntimeError("one thread cannot read listings.db with both SQLite libraries")
            _waiting[side] += 1
            try:
                # Whoever waits closes the door behind the side inside, so
                # neither side starves the other.
                while _held[other] or (_waiting[other] and (_held[side] or _turn != side)):
                    _changed.wait()
            finally:
                _waiting[side] -= 1
                _changed.notify_all()
        _held[side][me] = _held[side].get(me, 0) + 1
    return me


def release(side: int, thread: int) -> None:
    """Give back one hold of `thread`, which need not be the calling one."""
    global _turn
    with _changed:
        _held[side][thread] -= 1
        if not _held[side][thread]:
            del _held[side][thread]
        if not _held[side]:
            _turn = 1 - side
            _changed.notify_all()


@contextmanager
def using(side: int) -> Iterator[None]:
    thread = acquire(side)
    try:
        yield
    finally:
        release(side, thread)


def python_side(
    opening: Callable[..., AbstractContextManager[T]],
) -> Callable[..., AbstractContextManager[T]]:
    """A context manager that opens listings.db with `sqlite3`, held on that side."""
    @functools.wraps(opening)
    @contextmanager
    def held(*args: Any, **kwargs: Any) -> Iterator[T]:
        with using(PYTHON), opening(*args, **kwargs) as opened:
            yield opened

    return held
