"""The optional shared store (`arpent/redis_store.py`): off unless named, and
never telling its URL, which carries the password."""
from __future__ import annotations

import pytest

from arpent import redis_store

from .conftest import REDIS_DOWN

SECRET = "hunter2-s3cret"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_off_unless_the_variable_names_a_redis(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(redis_store.ENV, raising=False)
    else:
        monkeypatch.setenv(redis_store.ENV, value)
    assert redis_store.url() is None
    assert not redis_store.enabled()
    assert redis_store.problem() is None
    with pytest.raises(redis_store.Unavailable, match="^NotConfigured$"):
        redis_store.client()
    with pytest.raises(redis_store.Unavailable, match="^NotConfigured$"):
        redis_store.run(lambda r: r.ping())


def test_the_variable_is_read_without_its_spaces(monkeypatch):
    monkeypatch.setenv(redis_store.ENV, "  redis://cache:6379/0 \n")
    assert redis_store.url() == "redis://cache:6379/0"
    assert redis_store.enabled()
    assert redis_store.ENV == "ARPENT_REDIS_URL"


def test_a_client_waits_one_second_at_most_and_answers_in_text():
    client = redis_store._connect(f"redis://:{SECRET}@cache.internal:6379/3")
    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == 1.0 == redis_store.TIMEOUT_S
    assert kwargs["socket_connect_timeout"] == 1.0
    assert kwargs["decode_responses"] is True
    assert kwargs["health_check_interval"] == 30
    assert (kwargs["host"], kwargs["db"], kwargs["password"]) == ("cache.internal", 3, SECRET)


def test_one_client_per_process_until_disposed(shared_store):
    first = redis_store.client()
    assert redis_store.client() is first
    assert redis_store.run(lambda r: r.ping()) is True
    assert redis_store.run(lambda r: r) is first
    redis_store.dispose_all()
    assert redis_store.client() is not first


def test_disposing_survives_a_client_that_fails_to_close(monkeypatch):
    class Broken:
        def close(self) -> None:
            raise OSError("already gone")

    monkeypatch.setenv(redis_store.ENV, "redis://x/0")
    monkeypatch.setattr(redis_store, "_connect", lambda address: Broken())
    assert isinstance(redis_store.client(), Broken)
    redis_store.dispose_all()
    assert redis_store._clients == {}


def test_a_working_redis_is_no_problem(shared_store):
    assert redis_store.problem() is None


def test_a_redis_that_is_down_is_told_without_its_url(monkeypatch):
    monkeypatch.setenv(redis_store.ENV, REDIS_DOWN.replace("//", f"//:{SECRET}@"))
    with pytest.raises(redis_store.Unavailable, match="^ConnectionError$") as failed:
        redis_store.run(lambda r: r.ping())
    # The redis exception names the address: it must not ride along in a traceback.
    assert failed.value.__suppress_context__
    said = redis_store.problem()
    assert said == ("ARPENT_REDIS_URL est défini mais Redis ne répond pas (ConnectionError) : "
                    "vérifiez l'adresse, le mot de passe et que le service tourne")
    assert SECRET not in said and "127.0.0.1" not in said


@pytest.mark.parametrize("address", [
    f"http://:{SECRET}@cache:6379/0",       # not a Redis scheme
    f"redis://:{SECRET}@cache:port/0",      # a port that is not a number
])
def test_a_url_that_does_not_parse_is_told_without_its_text(monkeypatch, address):
    monkeypatch.setenv(redis_store.ENV, address)
    with pytest.raises(redis_store.Unavailable, match="^ValueError$") as failed:
        redis_store.client()
    assert failed.value.__suppress_context__
    said = redis_store.problem()
    assert said is not None and "ne répond pas (ValueError)" in said
    assert SECRET not in said and "cache" not in said


def test_a_missing_client_package_says_what_to_install(monkeypatch):
    def no_package(address: str):
        raise ModuleNotFoundError("No module named 'redis'")

    monkeypatch.setenv(redis_store.ENV, f"redis://:{SECRET}@cache:6379/0")
    monkeypatch.setattr(redis_store, "_connect", no_package)
    assert redis_store.problem() == (
        "ARPENT_REDIS_URL est défini mais le client Python « redis » n'est pas installé : "
        'pip install "arpent[redis]"')
