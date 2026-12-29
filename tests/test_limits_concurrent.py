"""Requests that arrive at the same instant cannot pass a limit together.

A limit that asked « blocked? », then verified the password (argon2, tens of
milliseconds), then counted the failure, let through every request that
arrived before the first count: twenty guesses at once were twenty guesses.
Several workers only make that easier. The attempt is now counted *before* the
password is verified, in one operation that also decides (`RateLimiter.take`):
at most `limit` verifications are in flight or failed, per key and per window.

No sleep here: every verification that is let in is held at a gate until all
the requests are settled, so what passed the limit together is counted, not
guessed from timings. In the memory of the process, in fakeredis and, where
ARPENT_TEST_REDIS_URL names one, in a real Redis.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from starlette.testclient import TestClient

from arpent.api import main, ratelimit
from arpent.appdb import accounts

from .test_api_accounts import PASSWORD, actions, logged_in, make_user

NEW = "a brand new passphrase"

HTTPS = "https://testserver"  # the session cookie is Secure
WAIT_S = 60  # never reached: only so that a bug fails the test instead of hanging it


class Gate:
    """Holds whatever is let in until the test opens it, and counts it."""

    def __init__(self) -> None:
        self.inside = 0
        self.settled = threading.Semaphore(0)
        self.open = threading.Event()
        self._lock = threading.Lock()

    def holding(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def held(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                self.inside += 1
            self.settled.release()
            assert self.open.wait(WAIT_S)
            return real(*args, **kwargs)

        return held


def at_once(n: int, gate: Gate, request: Callable[[], int]) -> tuple[int, list[int]]:
    """`n` requests started together. Returns how many were inside the gate at
    the same time, once every request was either there or answered, then their
    status codes."""
    start = threading.Barrier(n)
    statuses: list[int] = []

    def one() -> None:
        start.wait(WAIT_S)
        status = request()
        statuses.append(status)
        # Answered while the gate was shut: it never went through it.
        if not gate.open.is_set():
            gate.settled.release()

    threads = [threading.Thread(target=one) for _ in range(n)]
    for t in threads:
        t.start()
    for _ in range(n):
        assert gate.settled.acquire(timeout=WAIT_S)
    together = gate.inside
    gate.open.set()
    for t in threads:
        t.join(WAIT_S)
    assert len(statuses) == n
    return together, sorted(statuses)


def test_guesses_sent_at_once_are_verified_five_at_most(counted_in, monkeypatch):
    make_user("a@b.fr")
    app = main.create_app()
    gate = Gate()
    monkeypatch.setattr(accounts, "authenticate", gate.holding(accounts.authenticate))

    def guess() -> int:
        return TestClient(app, base_url=HTTPS).post("/api/v1/auth/login", json={
            "email": "a@b.fr", "password": "wrong password"}).status_code

    together, statuses = at_once(20, gate, guess)
    assert together == ratelimit.LOGIN.limit == 5  # twenty, before the attempt was counted first
    assert statuses == [401] * 5 + [429] * 15
    assert guess() == 429
    assert actions().count("login_failed") == 5 and actions().count("login_throttled") == 16


def test_current_passwords_guessed_at_once_are_verified_five_at_most(counted_in, monkeypatch):
    session = logged_in("a@b.fr")
    gate = Gate()
    monkeypatch.setattr(accounts, "change_password", gate.holding(accounts.change_password))
    body = {"current_password": "not the password", "new_password": NEW}

    def guess() -> int:
        c = TestClient(session.app, base_url=HTTPS, cookies=dict(session.cookies))
        return c.post("/api/v1/me/password", json=body,
                      headers={"X-CSRF-Token": session.headers["X-CSRF-Token"]}).status_code

    together, statuses = at_once(20, gate, guess)
    assert together == 5
    assert statuses == [403] * 5 + [429] * 15
    assert actions().count("password_change_failed") == 5


def test_people_signing_in_at_once_from_one_address_are_five_at_a_time(counted_in, monkeypatch):
    """What counting first costs: an office behind one address. While five
    sign-ins are being verified (about 0.2 s of argon2 each), a sixth from the
    same address is refused, right password or not; before, all passed. The
    first that succeeds clears the address, so trying again works."""
    for i in range(8):
        make_user(f"p{i}@b.fr")
    app = main.create_app()
    gate = Gate()
    monkeypatch.setattr(accounts, "authenticate", gate.holding(accounts.authenticate))
    people = iter(range(8))
    lock = threading.Lock()

    def sign_in() -> int:
        with lock:
            email = f"p{next(people)}@b.fr"
        return TestClient(app, base_url=HTTPS).post("/api/v1/auth/login", json={
            "email": email, "password": PASSWORD}).status_code

    together, statuses = at_once(8, gate, sign_in)
    assert together == 5
    assert statuses == [200] * 5 + [429] * 3
    again = TestClient(app, base_url=HTTPS).post("/api/v1/auth/login", json={
        "email": "p0@b.fr", "password": PASSWORD})
    assert again.status_code == 200


def test_a_sign_in_clears_what_was_counted_and_a_failure_does_not(counted_in):
    make_user("a@b.fr")
    c = TestClient(main.create_app(), base_url=HTTPS)

    def sign_in(password: str) -> int:
        return c.post("/api/v1/auth/login", json={"email": "a@b.fr", "password": password}).status_code

    assert [sign_in("wrong password") for _ in range(4)] == [401] * 4
    assert sign_in(PASSWORD) == 200  # the fifth attempt, and the right one
    assert [sign_in("wrong password") for _ in range(5)] == [401] * 5  # five again, not one
    assert sign_in(PASSWORD) == 429


def test_a_right_current_password_is_never_counted_as_a_guess(counted_in):
    session = logged_in("a@b.fr")

    def change(current: str, new: str) -> int:
        return session.post("/api/v1/me/password", json={
            "current_password": current, "new_password": new}).status_code

    # The current password is right each time: a new one that is refused, or
    # accepted, takes no place among the five guesses.
    assert [change(PASSWORD, "short") for _ in range(6)] == [400] * 6
    assert change(PASSWORD, NEW) == 204
    assert change(NEW, PASSWORD) == 204
    assert [change("not the password", NEW) for _ in range(5)] == [403] * 5
    assert change(PASSWORD, NEW) == 429  # five guesses: closed, even to the right one
