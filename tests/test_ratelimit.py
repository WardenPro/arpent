"""The rate limiter, in the memory of the process and in Redis (ARPENT_REDIS_URL).

What matters with Redis: two processes count as one, an operation is whole or
not done, and a Redis that does not answer refuses rather than lets through.
Two `RateLimiter` of the same name stand for two processes here: nothing but
Redis links them. `tests/test_api_workers.py` does it with real processes.
"""
from __future__ import annotations

import logging
import time

import pytest
from starlette.testclient import TestClient

from arpent import redis_store
from arpent.api import main, ratelimit
from arpent.api.ratelimit import RateLimiter

from .conftest import REDIS_DOWN


def test_in_memory_each_process_counts_alone():
    one, other = RateLimiter("t", limit=2, window_s=60), RateLimiter("t", limit=2, window_s=60)
    one.hit("ip:1")
    one.hit("ip:1")
    assert one.blocked("ip:1")
    assert not other.blocked("ip:1")  # why several workers are refused without Redis


def test_two_processes_share_one_count(shared_store):
    one, other = RateLimiter("t", limit=3, window_s=60), RateLimiter("t", limit=3, window_s=60)
    one.hit("ip:1")
    other.hit("ip:1")
    assert not one.blocked("ip:1") and not other.blocked("ip:1")  # two of three
    one.hit("ip:1")
    assert one.blocked("ip:1") and other.blocked("ip:1")  # at the limit, not above it
    assert one._hits == {} and other._hits == {}  # nothing was counted in memory


def test_a_limit_is_per_key_and_per_limiter(shared_store):
    logins, chats = RateLimiter("login", limit=1, window_s=60), RateLimiter("chat", limit=1, window_s=60)
    logins.hit("ip:1")
    assert logins.blocked("ip:1")
    assert not logins.blocked("ip:2")
    assert not chats.blocked("ip:1")


def test_any_blocked_key_blocks_and_a_hit_counts_on_each(shared_store):
    limiter = RateLimiter("t", limit=2, window_s=60)
    limiter.hit("ip:1", "email:a@b.fr")
    limiter.hit("ip:2", "email:a@b.fr")  # another address, the same account
    assert limiter.blocked("email:a@b.fr")
    assert limiter.blocked("ip:9", "email:a@b.fr")  # the second key alone is enough
    assert limiter.blocked("email:a@b.fr", "ip:9")
    assert not limiter.blocked("ip:1", "ip:2")  # one hit each
    assert not limiter.blocked()


def test_the_limit_is_read_at_each_question(shared_store):
    limiter = RateLimiter("t", limit=5, window_s=60)
    limiter.hit("k")
    limiter.hit("k")
    assert not limiter.blocked("k")
    limiter.limit = 2  # as the demo server and the tests do
    assert limiter.blocked("k")
    limiter.limit = 3
    assert not limiter.blocked("k")


def test_hits_in_the_same_instant_all_count(shared_store):
    limiter = RateLimiter("t", limit=50, window_s=60)
    for _ in range(50):
        limiter.hit("k")
    (name,) = limiter._shared(("k",))
    assert shared_store.direct.zcard(name) == 50
    assert limiter.blocked("k")


def test_reset_clears_the_keys_named_and_no_other(shared_store):
    limiter = RateLimiter("t", limit=1, window_s=60)
    limiter.hit("ip:1", "email:a@b.fr", "email:c@d.fr")
    limiter.reset("ip:1", "email:a@b.fr")
    assert not limiter.blocked("ip:1", "email:a@b.fr")
    assert limiter.blocked("email:c@d.fr")


def test_a_hit_leaves_the_window_when_it_ends(shared_store):
    limiter = RateLimiter("t", limit=2, window_s=0.3)
    limiter.hit("k")
    time.sleep(0.2)
    limiter.hit("k")
    assert limiter.blocked("k")
    time.sleep(0.15)  # the first hit is 0.35 s old, the second 0.15 s
    assert not limiter.blocked("k")
    limiter.hit("k")  # drops the first for good, keeps the second
    (name,) = limiter._shared(("k",))
    assert shared_store.direct.zcard(name) == 2
    assert limiter.blocked("k")


def test_a_key_expires_with_its_last_hit(shared_store):
    limiter = RateLimiter("t", limit=2, window_s=60)
    limiter.hit("k")
    (name,) = limiter._shared(("k",))
    assert 59_000 < shared_store.direct.pttl(name) <= 60_000
    short = RateLimiter("t", limit=2, window_s=0.2)
    short.hit("gone")
    time.sleep(0.3)
    assert shared_store.direct.exists(*short._shared(("gone",))) == 0


def test_redis_holds_no_address_and_no_email(shared_store):
    limiter = RateLimiter("login", limit=5, window_s=60)
    limiter.hit("ip:203.0.113.7", "email:someone@example.org")
    keys = list(shared_store.direct.scan_iter())
    assert len(keys) == 2
    assert all(k.startswith("arpent:limit:login:") and len(k) == len("arpent:limit:login:") + 32
               for k in keys)
    stored = " ".join(keys + [m for k in keys for m in shared_store.direct.zrange(k, 0, -1)])
    assert "203.0.113.7" not in stored and "someone" not in stored


def test_a_redis_that_is_down_refuses_and_says_so_without_its_url(shared_store, monkeypatch, caplog):
    limiter = RateLimiter("login", limit=5, window_s=60)
    limiter.hit("k")
    shared_store.down()
    monkeypatch.setenv(redis_store.ENV, REDIS_DOWN.replace("//", "//:s3cret-pass@"))
    with caplog.at_level(logging.WARNING):
        with pytest.raises(ratelimit.Unavailable) as blocked:
            limiter.blocked("k")
        with pytest.raises(ratelimit.Unavailable) as hit:
            limiter.hit("k")
        limiter.reset("k")  # the person is already in: said, not refused
    assert blocked.value.__suppress_context__ and hit.value.__suppress_context__
    said = caplog.text + str(blocked.value) + str(hit.value)
    assert "s3cret-pass" not in said and "127.0.0.1" not in said
    levels = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert levels == [
        ("ERROR", "rate limit login: Redis did not answer (ConnectionError), request refused"),
        ("ERROR", "rate limit login: Redis did not answer (ConnectionError), request refused"),
        ("WARNING", "rate limit login: Redis did not answer (ConnectionError), window not cleared"),
    ]
    assert limiter._hits == {}  # and nothing fell back to the memory of the process
    shared_store.up()
    assert not limiter.blocked("k")  # back, with the hit made before the outage
    limiter.limit = 1
    assert limiter.blocked("k")


def test_a_full_redis_never_loosens_a_limit(shared_store, fill_redis):
    """`noeviction`: at its memory ceiling Redis refuses to store, it drops no
    window. A hit is then counted all the same (the script first removes what
    left the window, and Redis lets a script that has written finish) or
    refused, whatever the version: never let through uncounted."""
    limiter = RateLimiter("login", limit=3, window_s=60)
    limiter.hit("k")
    limiter.hit("k")
    (key,) = limiter._shared(("k",))
    fill_redis()
    assert not limiter.blocked("k")  # reading still works, and the two hits are still there
    try:
        limiter.hit("k")
        limiter.hit("new")
    except ratelimit.Unavailable:
        pytest.skip("this Redis refuses a hit at its ceiling: refused, not loosened")
    assert shared_store.direct.zcard(key) == 3
    assert limiter.blocked("k")
    limiter.limit = 1
    assert limiter.blocked("new")  # a key first seen at the ceiling is counted too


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
