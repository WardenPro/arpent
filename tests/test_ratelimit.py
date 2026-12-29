"""The rate limiter, in the memory of the process and in Redis (ARPENT_REDIS_URL).

What matters everywhere: an attempt is counted and judged in one step, so
requests that arrive together cannot all pass. And with Redis: two processes
count as one, and a Redis that does not answer refuses rather than lets through.
Two `RateLimiter` of the same name stand for two processes here: nothing but
Redis links them. `tests/test_api_workers.py` does it with real processes,
`tests/test_limits_concurrent.py` through the routes.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from arpent import redis_store
from arpent.api import main, ratelimit
from arpent.api.ratelimit import RateLimiter

from .conftest import REDIS_DOWN


def counted(limiter: RateLimiter, store, key: str) -> int:
    """How many attempts the window of `key` holds, read without taking one."""
    if store is None:
        return len(limiter._hits.get(key, ()))
    return int(store.direct.zcard(limiter._shared((key,))[0]))


# --- One step: counted, then judged ----------------------------------------------------------

def test_an_attempt_is_counted_until_the_limit_then_refused_and_not_counted(counted_in):
    limiter = RateLimiter("t", limit=3, window_s=60)
    names = [limiter.take("k") for _ in range(5)]
    assert all(names[:3]) and names[3:] == [None, None]
    assert len(set(names[:3])) == 3  # each attempt has a name of its own
    assert counted(limiter, counted_in, "k") == 3  # a refusal does not keep the door closed


@pytest.mark.parametrize("limit", [1, 5, 30])
def test_of_the_attempts_made_at_once_only_the_limit_pass(counted_in, limit):
    limiter = RateLimiter("t", limit=limit, window_s=60)
    start = threading.Barrier(40)

    def attempt(_: int):
        start.wait(60)
        return limiter.take("ip:1", "email:a@b.fr")

    with ThreadPoolExecutor(40) as pool:
        names = list(pool.map(attempt, range(40)))
    assert sum(1 for n in names if n) == limit
    assert counted(limiter, counted_in, "ip:1") == counted(limiter, counted_in, "email:a@b.fr") == limit


def test_any_key_at_its_limit_refuses_and_nothing_is_counted_on_the_others(counted_in):
    limiter = RateLimiter("t", limit=2, window_s=60)
    assert limiter.take("ip:1", "email:a@b.fr")
    assert limiter.take("ip:2", "email:a@b.fr")  # another address, the same account
    assert limiter.take("ip:9", "email:a@b.fr") is None  # the second key alone is enough
    assert limiter.take("email:a@b.fr", "ip:9") is None  # in whatever order
    assert counted(limiter, counted_in, "ip:9") == 0  # all the keys, or none
    assert counted(limiter, counted_in, "email:a@b.fr") == 2
    assert limiter.take("ip:1", "ip:2")  # one each until then
    assert limiter.take("ip:1") is None and limiter.take("ip:2") is None


def test_a_limit_is_per_key_and_per_limiter(counted_in):
    logins, chats = RateLimiter("login", limit=1, window_s=60), RateLimiter("chat", limit=1, window_s=60)
    assert logins.take("ip:1")
    assert logins.take("ip:1") is None
    assert logins.take("ip:2")
    assert chats.take("ip:1")


def test_the_limit_is_read_at_each_attempt(counted_in):
    limiter = RateLimiter("t", limit=5, window_s=60)
    assert limiter.take("k") and limiter.take("k")
    limiter.limit = 2  # as the demo server and the tests do
    assert limiter.take("k") is None
    limiter.limit = 3
    assert limiter.take("k")
    assert limiter.take("k") is None


def test_giving_back_uncounts_that_attempt_and_no_other(counted_in):
    limiter = RateLimiter("t", limit=2, window_s=60)
    mine = limiter.take("ip:1", "email:a@b.fr")
    theirs = limiter.take("ip:1", "email:a@b.fr")
    assert mine and theirs and limiter.take("ip:1") is None
    limiter.give_back(mine, "ip:1", "email:a@b.fr")
    assert counted(limiter, counted_in, "ip:1") == counted(limiter, counted_in, "email:a@b.fr") == 1
    limiter.give_back(mine, "ip:1", "email:a@b.fr")  # twice is once
    limiter.give_back("never taken", "ip:1", "unknown")
    assert counted(limiter, counted_in, "ip:1") == 1
    assert limiter.take("ip:1", "email:a@b.fr")  # the place is free again
    assert limiter.take("ip:1") is None
    limiter.give_back(theirs, "ip:1")  # on the keys named only
    assert (counted(limiter, counted_in, "ip:1"), counted(limiter, counted_in, "email:a@b.fr")) == (1, 2)


def test_reset_clears_the_keys_named_and_no_other(counted_in):
    limiter = RateLimiter("t", limit=1, window_s=60)
    assert limiter.take("ip:1", "email:a@b.fr", "email:c@d.fr")
    limiter.reset("ip:1", "email:a@b.fr", "never seen")
    assert limiter.take("ip:1", "email:a@b.fr")
    assert limiter.take("email:c@d.fr") is None


def test_an_attempt_leaves_the_window_when_it_ends(counted_in, monkeypatch):
    # No sleep: with a window shorter than a slow machine's pauses, an attempt
    # left it before the next line. Time passes by hand instead: on the clock in
    # memory, and in Redis (which reads its own) by making every hit older.
    now = [50.0]
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(monotonic=lambda: now[0]))
    limiter = RateLimiter("t", limit=2, window_s=60)

    def passes(seconds: int) -> None:
        now[0] += seconds
        if counted_in is not None:
            (name,) = limiter._shared(("k",))
            for hit in counted_in.direct.zrange(name, 0, -1):
                counted_in.direct.zincrby(name, -seconds * 1000, hit)

    assert limiter.take("k")
    passes(40)
    assert limiter.take("k")
    assert limiter.take("k") is None
    passes(30)  # the first is 70 s old, the second 30 s
    assert limiter.take("k")  # drops the first for good, keeps the second
    assert counted(limiter, counted_in, "k") == 2
    assert limiter.take("k") is None


# --- In the memory of the process ------------------------------------------------------------

def test_in_memory_each_process_counts_alone():
    one, other = RateLimiter("t", limit=2, window_s=60), RateLimiter("t", limit=2, window_s=60)
    assert one.take("ip:1") and one.take("ip:1")
    assert one.take("ip:1") is None
    assert other.take("ip:1")  # why several workers are refused without Redis


def test_in_memory_an_attempt_counts_for_the_whole_window_and_no_longer(monkeypatch):
    now = [50.0]
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(monotonic=lambda: now[0]))
    limiter = RateLimiter("t", limit=1, window_s=10)
    assert limiter.take("k")
    now[0] = 60.0  # the window to the instant
    assert limiter.take("k") is None
    now[0] = 60.5
    assert limiter.take("k")


def test_in_memory_keys_seen_once_do_not_pile_up(monkeypatch):
    """Looked at when the table has doubled; no sleep, the clock is the test's."""
    now = [1000.0]
    monkeypatch.setattr(ratelimit, "time", SimpleNamespace(monotonic=lambda: now[0]))
    assert ratelimit.SWEEP_AT == 1024 and RateLimiter("t", limit=1, window_s=1)._sweep_at == 1024
    monkeypatch.setattr(ratelimit, "SWEEP_AT", 4)
    limiter = RateLimiter("t", limit=2, window_s=10)
    assert limiter.take("seen once") and limiter.take("seen twice")
    now[0] += 6
    assert limiter.take("seen twice")  # one attempt about to leave, one that stays
    given_back = limiter.take("given back")
    limiter.give_back(given_back, "given back")
    now[0] += 6  # 12 s after the first attempts, 6 s after the others
    assert limiter.take("fresh")
    assert len(limiter._hits) == 4  # the fourth key just came in: nothing was looked at yet
    assert limiter.take("next")  # four were there: the emptied windows go, the live ones stay
    assert sorted(limiter._hits) == ["fresh", "next", "seen twice"]
    assert limiter._sweep_at == 4  # twice what was left, the floor at least
    assert limiter.take("seen twice")  # its attempt of 6 s ago was kept: two of two now
    assert limiter.take("seen twice") is None

    monkeypatch.setattr(ratelimit, "SWEEP_AT", 1)
    growing = RateLimiter("t", limit=2, window_s=10)
    for key in "abc":
        assert growing.take(key)
    assert sorted(growing._hits) == ["a", "b", "c"] and growing._sweep_at == 4  # 1, then 2, then 4
    now[0] += 10  # exactly the window: still inside it
    assert growing.take("d")
    assert growing._sweep_at == 4 and len(growing._hits) == 4  # three were there, under four
    assert growing.take("e")
    assert sorted(growing._hits) == ["a", "b", "c", "d", "e"] and growing._sweep_at == 8


# --- In Redis --------------------------------------------------------------------------------

def test_two_processes_share_one_count(shared_store):
    one, other = RateLimiter("t", limit=3, window_s=60), RateLimiter("t", limit=3, window_s=60)
    assert one.take("ip:1") and other.take("ip:1") and one.take("ip:1")
    assert one.take("ip:1") is None and other.take("ip:1") is None  # three in all, not each
    assert one._hits == {} and other._hits == {}  # nothing was counted in memory
    mine = other.take("ip:2")
    one.give_back(mine, "ip:2")  # given back by whichever process ends the request
    assert counted(one, shared_store, "ip:2") == 0


def test_a_key_expires_with_its_last_attempt(shared_store):
    limiter = RateLimiter("t", limit=2, window_s=60)
    limiter.take("k")
    (name,) = limiter._shared(("k",))
    assert 59_000 < shared_store.direct.pttl(name) <= 60_000
    short = RateLimiter("t", limit=2, window_s=0.2)
    short.take("gone")
    time.sleep(0.3)
    assert shared_store.direct.exists(*short._shared(("gone",))) == 0


def test_a_place_is_given_back_where_transactions_are_refused(shared_store, refuse_transactions):
    limiter = RateLimiter("t", limit=2, window_s=60)
    mine = limiter.take("k", "other")
    refuse_transactions()
    limiter.give_back(mine, "k", "other")
    assert (counted(limiter, shared_store, "k"), counted(limiter, shared_store, "other")) == (0, 0)


def test_redis_holds_no_address_and_no_email(shared_store):
    limiter = RateLimiter("login", limit=5, window_s=60)
    limiter.take("ip:203.0.113.7", "email:someone@example.org")
    keys = list(shared_store.direct.scan_iter())
    assert len(keys) == 2
    assert all(k.startswith("arpent:limit:login:") and len(k) == len("arpent:limit:login:") + 32
               for k in keys)
    stored = " ".join(keys + [m for k in keys for m in shared_store.direct.zrange(k, 0, -1)])
    assert "203.0.113.7" not in stored and "someone" not in stored


def test_a_redis_that_is_down_refuses_and_says_so_without_its_url(shared_store, monkeypatch, caplog):
    limiter = RateLimiter("login", limit=5, window_s=60)
    mine = limiter.take("k")
    shared_store.down()
    monkeypatch.setenv(redis_store.ENV, REDIS_DOWN.replace("//", "//:s3cret-pass@"))
    with caplog.at_level(logging.WARNING):
        with pytest.raises(ratelimit.Unavailable) as refused:
            limiter.take("k")
        # The person is already in: said, not refused.
        limiter.reset("k")
        limiter.give_back(mine, "k")
    assert str(refused.value) == "login"  # which limit, never why: the URL stays out
    assert refused.value.__suppress_context__
    said = caplog.text + str(refused.value)
    assert "s3cret-pass" not in said and "127.0.0.1" not in said
    levels = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert levels == [
        ("ERROR", "rate limit login: Redis did not answer (ConnectionError), request refused"),
        ("WARNING", "rate limit login: Redis did not answer (ConnectionError), window not cleared"),
        ("WARNING", "rate limit login: Redis did not answer (ConnectionError), attempt not given back"),
    ]
    assert limiter._hits == {}  # and nothing fell back to the memory of the process
    shared_store.up()
    assert counted(limiter, shared_store, "k") == 1  # back, with what was counted before the outage
    limiter.limit = 1
    assert limiter.take("k") is None


def test_a_full_redis_never_loosens_a_limit(shared_store, fill_redis):
    """`noeviction`: at its memory ceiling Redis refuses to store, it drops no
    window. An attempt is then counted all the same (the script first removes
    what left the window, and Redis lets a script that has written finish) or
    refused, whatever the version: never let through uncounted."""
    limiter = RateLimiter("login", limit=3, window_s=60)
    first = limiter.take("k")
    limiter.take("k")
    fill_redis()
    try:
        assert limiter.take("k")
        assert limiter.take("new")
    except ratelimit.Unavailable:
        pytest.skip("this Redis refuses an attempt at its ceiling: refused, not loosened")
    assert counted(limiter, shared_store, "k") == 3
    assert limiter.take("k") is None  # the refusal itself only reads
    limiter.limit = 1
    assert limiter.take("new") is None  # a key first seen at the ceiling was counted too
    limiter.give_back(first, "k")  # and a place is given back at the ceiling as well
    assert counted(limiter, shared_store, "k") == 2


def test_the_sites_limiters_have_names_of_their_own():
    limiters = (ratelimit.LOGIN, ratelimit.REGISTER, ratelimit.CHAT, ratelimit.BRD_TEST)
    assert sorted(x.name for x in limiters) == ["brd_test", "chat", "login", "register"]


# --- Through the API -------------------------------------------------------------------------

def _fail_login(client: TestClient, email: str = "ghost@b.fr") -> int:
    return client.post("/api/v1/auth/login", json={"email": email, "password": "wrong password"}).status_code


def test_failed_logins_are_counted_in_redis_for_every_process(shared_store):
    first, second = TestClient(main.create_app()), TestClient(main.create_app())
    assert [_fail_login(first), _fail_login(second), _fail_login(first),
            _fail_login(second), _fail_login(first)] == [401] * 5
    # The sixth is refused wherever it lands: five in all, not five each.
    assert _fail_login(second) == 429
    assert _fail_login(first) == 429
    assert ratelimit.LOGIN._hits == {}
    assert shared_store.direct.zcard(ratelimit.LOGIN._shared(("email:ghost@b.fr",))[0]) == 5


def test_a_login_is_refused_while_redis_is_down_and_works_again_after(shared_store):
    client = TestClient(main.create_app())
    assert _fail_login(client) == 401
    shared_store.down()
    r = client.post("/api/v1/auth/login", json={"email": "ghost@b.fr", "password": "wrong password"})
    assert r.status_code == 503
    assert r.json() == {"detail": "service momentanément indisponible, réessayez dans un instant"}
    assert r.headers["retry-after"] == "5"
    assert client.get("/healthz").status_code == 200  # the rest of the site goes on
    shared_store.up()
    assert _fail_login(client) == 401
