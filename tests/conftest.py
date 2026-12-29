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
_KEEP = {"ARPENT_CACHE_DB", "ARPENT_DUCKDB_EXTENSION_REPO", "ARPENT_TEST_POSTGRES_URL"}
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
