"""Test-wide isolation.

`store._DEFAULT_PATH` is resolved from the environment at import time, so a
fixture would be too late: the suite would index its fake listings into the
developer's real ~/.arpent/listings.db. conftest is imported before any
test module, which is the only hook early enough.
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from pathlib import Path

import duckdb
import pytest

from . import h3_shim, hypothesis_profiles  # noqa: F401 — registers the `nightly` profile

# The developer's (or the cloud container's) real BrightData and tuning
# variables must not leak into the suite: tests assert documented defaults
# (`test_defaults_match_the_documented_ones`, the budget ceiling…) and a
# BRD_MAX_USD_PER_DAY exported in the shell turned ten of them red with no
# code change. Tests that need a value set it with monkeypatch.
# The names from before the rename (LBC_*) are read as ARPENT_*: same rule.
_KEEP = {"ARPENT_CACHE_DB", "ARPENT_DUCKDB_EXTENSION_REPO", "ARPENT_TEST_POSTGRES_URL",
         "ARPENT_TEST_REDIS_URL"}
_KEEP |= {"LBC_" + n.removeprefix("ARPENT_") for n in _KEEP}
for _name in [n for n in os.environ if n.startswith(("BRD_", "ARPENT_", "LBC_")) and n not in _KEEP]:
    del os.environ[_name]

# Nor the developer's `.env`, which the entry points (arpent-api, arpent-mcp) load.
os.environ["ARPENT_DOTENV"] = "0"
# Nor the network: providers.yaml is not completed from the providers' model
# lists (`assistant/catalog.py`); tests that want it call catalog.complete.
os.environ["ARPENT_MODEL_INFO"] = "0"

_TMP = Path(tempfile.mkdtemp(prefix="arpent-tests-"))
os.environ["ARPENT_CACHE_DB"] = str(_TMP / "listings.db")
# Nor the developer's DVF database: every write to listings.db now reads it to
# find an ad's INSEE code (arpent/insee.py). Tests that need DVF build their own
# and point opendata.DVF_DB_PATH at it.
os.environ["DVF_DB_PATH"] = str(_TMP / "dvf.duckdb")
# Disk cache off by default: tests that want it build their own TTLCache
# with an explicit disk_ttl_seconds, and cross-test bleed would be invisible.
os.environ["CACHE_DISK_TTL_SECONDS"] = "0"


@pytest.fixture(autouse=True)
def _root_logging():
    """The entry points call `logs.setup()`, which replaces the root handlers;
    a handler left bound to a closed capture stream breaks later tests."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.fixture(autouse=True)
def _app_db(tmp_path, monkeypatch):
    """A fresh app database per test, never ~/.arpent/app.db.

    Created lazily (db.engine migrates on first use), so the tests that never
    touch accounts pay nothing for it. Rate limiters are reset too: their
    counters are process-wide and one test's failed logins would throttle
    the next test's.
    """
    from arpent.api import ratelimit
    from arpent.appdb import db
    from arpent.assistant import agents

    monkeypatch.setenv("ARPENT_APP_DB_URL", f"sqlite:///{tmp_path / 'app.db'}")
    monkeypatch.setenv("ARPENT_DOCUMENTS_DIR", str(tmp_path / "documents"))
    # BrightData credentials typed on the site: one vault per test, so a
    # test that saves a token never turns on paid backends for the next one.
    monkeypatch.setenv("ARPENT_SECRETS_FILE", str(tmp_path / "brightdata.secret"))
    yield
    db.dispose_all()
    for limiter in (ratelimit.LOGIN, ratelimit.REGISTER, ratelimit.CHAT, ratelimit.BRD_TEST):
        limiter._hits.clear()
    agents._synced.clear()  # each test's database must get its provided agents
    agents._available = None  # the tools on offer depend on ARPENT_CARS


# The `integration` CI job points this at a Redis service (a throwaway one: the
# tests delete every `arpent:*` key). Everywhere else the shared store is
# fakeredis, which runs the same Lua scripts in this process.
REDIS = os.getenv("ARPENT_TEST_REDIS_URL")
# Nothing listens there: what a Redis that is down looks like, to both.
REDIS_DOWN = "redis://127.0.0.1:1/0"


class SharedStore:
    """The Redis of one test, switched on for the code under test."""

    def __init__(self, monkeypatch, url, direct):
        self._monkeypatch, self.url = monkeypatch, url
        self.direct = direct  # a client of the test's own, to look inside
        self.up()

    def up(self) -> None:
        from arpent import redis_store

        redis_store.dispose_all()
        self._monkeypatch.setenv(redis_store.ENV, self.url)

    def down(self) -> None:
        """Redis stops answering: connections are refused."""
        from arpent import redis_store

        redis_store.dispose_all()
        self._monkeypatch.setenv(redis_store.ENV, REDIS_DOWN)


@pytest.fixture(autouse=True)
def _own_extraction_slots(tmp_path, monkeypatch):
    """The machine-wide limit on PDF extractions (documents/store.py) is held by
    lock files in the temporary directory: each test gets its own, so two copies
    of the suite running side by side never wait for each other."""
    from arpent.documents import store

    monkeypatch.setattr(store, "_slot_dir", lambda: tmp_path)


@pytest.fixture(autouse=True)
def _no_shared_store():
    """No test leaves a Redis client, real or fake, to the next one. (The
    developer's ARPENT_REDIS_URL never reaches the suite: see `_KEEP`.)"""
    yield
    from arpent import redis_store

    redis_store.dispose_all()


_REAL_REDIS = pytest.param("realredis", marks=pytest.mark.skipif(
    not REDIS, reason="no ARPENT_TEST_REDIS_URL"))


def _shared_store(kind: str, monkeypatch):
    import redis

    from arpent import redis_store

    real = redis_store._connect
    if kind == "realredis":
        url, direct = REDIS, real(REDIS)
    else:
        import fakeredis

        url, server = "redis://fake.invalid/0", fakeredis.FakeServer()

        def connect(address: str) -> redis.Redis:
            if address != url:
                return real(address)
            return fakeredis.FakeRedis(server=server, decode_responses=True)

        monkeypatch.setattr(redis_store, "_connect", connect)
        direct = connect(url)

    def wipe() -> None:
        for key in direct.scan_iter(match=redis_store.PREFIX + "*"):
            direct.delete(key)

    wipe()
    yield SharedStore(monkeypatch, url, direct)
    wipe()
    direct.close()


@pytest.fixture(params=["fakeredis", _REAL_REDIS])
def shared_store(request, monkeypatch):
    """`ARPENT_REDIS_URL` set, on an empty Redis: once in this process
    (fakeredis), once more on a real server where the environment names one."""
    yield from _shared_store(request.param, monkeypatch)


@pytest.fixture(params=["memory", "fakeredis", _REAL_REDIS])
def counted_in(request, monkeypatch):
    """Every place the rate limits are counted in: the memory of the process
    (no ARPENT_REDIS_URL), then Redis as `shared_store` gives it. Yields the
    store, None in memory."""
    if request.param == "memory":
        yield None
    else:
        yield from _shared_store(request.param, monkeypatch)


@pytest.fixture
def refuse_transactions(shared_store, monkeypatch):
    """Call it and the Redis of the test refuses what is queued in a MULTI, as a
    real one does at its memory ceiling (`fill_redis`, which fakeredis has not):
    for the reads and removals that must go on there."""
    import redis

    from arpent import redis_store

    def refuse() -> None:
        client = redis_store.client()
        real = client.pipeline

        def pipeline(transaction: bool = True, shard_hint: str | None = None):
            if transaction:
                raise redis.OutOfMemoryError("command not allowed when used memory > 'maxmemory'")
            return real(transaction=False)

        monkeypatch.setattr(client, "pipeline", pipeline)

    return refuse


@pytest.fixture
def fill_redis(shared_store):
    """Call it and the real Redis is above its memory ceiling, refusing to store
    more instead of evicting (`noeviction`, as deploy/compose.yml sets it).
    fakeredis has no ceiling: that variant is skipped."""
    import redis

    if shared_store.url != REDIS:
        pytest.skip("a memory ceiling needs a real Redis (ARPENT_TEST_REDIS_URL)")
    direct = shared_store.direct
    try:
        before = direct.config_get("maxmemory", "maxmemory-policy")
    except redis.ResponseError:
        pytest.skip("this Redis does not let its configuration be read")

    def fill() -> None:
        direct.config_set("maxmemory-policy", "noeviction")
        # One byte: whatever it holds, it is over. (Filling it for real stops at
        # a ceiling that its own buffers cross back and forth.)
        direct.config_set("maxmemory", 1)
        with pytest.raises(redis.OutOfMemoryError):
            direct.set("arpent:filler", "x")

    try:
        yield fill
    finally:
        direct.config_set("maxmemory", before["maxmemory"])
        direct.config_set("maxmemory-policy", before["maxmemory-policy"])


@pytest.fixture
def cars_on(monkeypatch):
    """Used cars switched on (arpent/cars.py), as `ARPENT_CARS=1` does. Off by default,
    here as on a real server: a test about cars asks for this one."""
    monkeypatch.setenv("ARPENT_CARS", "1")


@pytest.fixture(autouse=True)
def _h3(monkeypatch):
    """The h3 SQL functions, from the extension or from the Python package.

    Autouse and unconditional: it is a no-op wherever the community extension
    downloads, and the alternative is that the whole map suite errors out on
    any machine where it does not (see tests/h3_shim.py).

    Being autouse is also why `pytest_collection_modifyitems` below exists: the
    skip this can raise lands on *every* test, not just the ones that touch the
    grid, so it needs a backstop that notices.
    """
    h3_shim.install(monkeypatch)


# The longest a thread waits for a read or a close of `arpent.duck` to end. A
# test ends them in milliseconds: the margin is for a loaded machine.
DUCK_WAIT_S = 15.0


class BoundedCondition(threading.Condition):
    """`duck._lock` for the tests: a wait nothing ends is a failure, not a hang.

    A read never counted out keeps `duck.close()` waiting for ever, the one of
    a fixture's teardown included. No per-test limit ends that: pytest cancels
    faulthandler's timer as soon as a test fails, so the mutation run stopped
    at its own limit, the mutant untested (scripts/mutate_diff.py).
    """

    stuck = False  # once one wait has run out, the next ones do not wait

    def wait(self, timeout: float | None = None) -> bool:
        if timeout is not None:
            return super().wait(timeout)
        if not self.stuck and super().wait(DUCK_WAIT_S):
            return True
        self.stuck = True
        raise AssertionError("duck: waited for a read or a close that never ends")


@pytest.fixture(autouse=True)
def _dvf_connection(monkeypatch):
    """No DVF connection outlives its test.

    The process keeps one connection on the DVF file (`duck.connect`), and
    every reference read now leaves it open behind it. Left to the next test,
    it would come back as that test's `monkeypatch` undid a `duck._con = None`,
    no longer known as ours, and be read in place of the next test's file.

    `monkeypatch` is asked for so that this closes before it undoes anything.

    What `duck` keeps of the files it read (commune names, town labels and the
    connection that watches them) is dropped too: each test reads its own.
    """
    from arpent import duck

    monkeypatch.setattr(duck, "_lock", BoundedCondition())
    yield
    try:
        duck.close()
    finally:
        # What a failed test left counted is not the next test's to wait for.
        duck._running.clear()
        duck._closing = 0
        if duck._watched is not None:
            duck._watched[1].close()
        duck._watched, duck._labels, duck._names = None, (None, {}), None


def pytest_sessionfinish(session, exitstatus):
    """Fail a run in which nothing actually ran.

    This suite is autouse-wired to a shim that can `importorskip`, so a single
    missing optional package skips all ~440 tests and the run still exits 0 —
    `pytest -q` prints "441 skipped" and CI reports a green tick. That happened:
    `duckdb.create_function` needs numpy, numpy was not a declared test
    dependency, and the suite silently stopped testing anything.

    A run that verified nothing is not a passing run, so it says so.
    """
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is None or session.testsfailed or exitstatus != 0:
        return
    passed = len(reporter.stats.get("passed", []))
    skipped = len(reporter.stats.get("skipped", []))
    if skipped and not passed:
        reporter.write_line("")
        reporter.write_line(
            f"ERROR: all {skipped} tests were skipped — nothing was verified. "
            f"Install the test extras (`pip install -e '.[dev]'`) so the h3 "
            f"substitutes in tests/h3_shim.py can load.",
            red=True, bold=True,
        )
        session.exitstatus = 1


def require_h3() -> None:
    """Skip the caller unless DuckDB can load the h3 extension.

    The map and the grid builder are genuinely untestable without it, and h3
    lives in the community repository — so a machine with restricted egress
    cannot get it. Skipping says "not exercised here"; letting the HTTP 403
    surface as an error says "the code is broken", which is a lie that costs a
    debugging session every time.
    """
    from arpent.duckdb_ext import ExtensionUnavailable, load_extension

    con = duckdb.connect()
    try:
        load_extension(con, "h3", community=True)
    except ExtensionUnavailable as e:
        pytest.skip(f"DuckDB h3 extension unavailable: {e.attempts[-1]}")
    finally:
        con.close()
