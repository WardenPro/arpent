"""Real `arpent-api` processes sharing a real Redis: the limit on failed logins
is reached at the same total as with one process, not at that total each.

Only where ARPENT_TEST_REDIS_URL names a Redis (the `integration` CI job):
`tests/test_ratelimit.py` holds the same property everywhere, two limiters
standing for two processes. The refusal to start several workers without
Redis needs none, and runs everywhere.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
import pytest

from arpent import redis_store
from arpent.api import ratelimit

from .conftest import REDIS


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextmanager
def api(tmp_path, *, workers: int = 1):
    """One `arpent-api`, as `python -m arpent.api` starts it; yields its URL."""
    port = _free_port()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ARPENT_DOTENV": "0",
           "ARPENT_APP_DB_URL": f"sqlite:///{tmp_path / 'app.db'}",
           "ARPENT_CACHE_DB": str(tmp_path / "listings.db"),
           redis_store.ENV: REDIS}
    log = open(tmp_path / f"api-{port}.log", "w")
    process = subprocess.Popen([sys.executable, "-m", "arpent.api", "--port", str(port),
                                "--workers", str(workers)], env=env, stdout=log, stderr=log)
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{url}/healthz", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if process.poll() is not None or time.monotonic() > deadline:
                raise AssertionError(f"arpent-api did not start: {(tmp_path / log.name).read_text()}")
            time.sleep(0.2)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(20)
        except subprocess.TimeoutExpired:
            process.kill()
        log.close()


def fail_login(url: str) -> int:
    """One failed login on a connection of its own: with several workers, any
    of them may take it."""
    return httpx.post(f"{url}/api/v1/auth/login", timeout=20,
                      json={"email": "ghost@b.fr", "password": "wrong password"}).status_code


@pytest.fixture
def empty_redis(shared_store):
    """The real Redis, emptied of the site's keys before and after."""
    if shared_store.url != REDIS:
        pytest.skip("real processes need a real Redis (ARPENT_TEST_REDIS_URL)")
    return shared_store


def test_two_api_processes_refuse_at_the_total_of_one(tmp_path, empty_redis):
    limit = ratelimit.LOGIN.limit
    with api(tmp_path) as one, api(tmp_path) as other:
        turns = [one, other] * limit
        answers = [fail_login(url) for url in turns[:limit]]
        assert answers == [401] * limit  # five in all, three on one and two on the other
        # The next is refused by both: neither had five failures of its own.
        assert [fail_login(other), fail_login(one)] == [429, 429]
    (key,) = ratelimit.LOGIN._shared(("email:ghost@b.fr",))
    assert empty_redis.direct.zcard(key) == limit


def test_two_workers_refuse_at_the_total_of_one(tmp_path, empty_redis):
    limit = ratelimit.LOGIN.limit
    with api(tmp_path, workers=2) as url:
        answers = [fail_login(url) for _ in range(limit * 3)]
    # Counted per worker, some of the ten after the fifth would have passed.
    assert answers == [401] * limit + [429] * (limit * 2)


def test_guesses_sent_at_once_to_two_processes_are_verified_five_at_most(tmp_path, empty_redis):
    """Forty wrong passwords at the same instant, half on each process: the
    attempt is counted before the password is verified, so five verifications
    in all, not as many as arrived before the first one failed."""
    limit, guesses = ratelimit.LOGIN.limit, 40
    with api(tmp_path) as one, api(tmp_path) as other:
        start = threading.Barrier(guesses)

        def guess(url: str) -> int:
            start.wait(60)
            return fail_login(url)

        with ThreadPoolExecutor(guesses) as pool:
            answers = list(pool.map(guess, [one, other] * (guesses // 2)))
    assert (answers.count(401), answers.count(429)) == (limit, guesses - limit)
    (key,) = ratelimit.LOGIN._shared(("email:ghost@b.fr",))
    assert empty_redis.direct.zcard(key) == limit


def test_several_workers_do_not_start_without_redis(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ARPENT_DOTENV": "0",
           "ARPENT_APP_DB_URL": f"sqlite:///{tmp_path / 'app.db'}"}
    done = subprocess.run([sys.executable, "-m", "arpent.api", "--port", str(_free_port()),
                           "--workers", "2"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    assert "2 workers demandés sans ARPENT_REDIS_URL" in done.stderr
    assert not (tmp_path / "app.db").exists()  # refused before anything was opened
