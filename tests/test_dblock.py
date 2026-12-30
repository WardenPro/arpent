"""The two SQLite libraries of a process take turns on listings.db (dblock.py)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from arpent import dblock

# A thread that must not enter is given this long to prove it waits.
_STILL_WAITING_S = 0.2
_ENTERS_WITHIN_S = 10.0


class _Holder:
    """A thread that enters a side and stays until told to leave."""

    def __init__(self, side: int, order: list[str] | None = None, name: str = "") -> None:
        self.inside, self._leave = threading.Event(), threading.Event()

        def run() -> None:
            with dblock.using(side):
                if order is not None:
                    order.append(name)
                self.inside.set()
                self._leave.wait(_ENTERS_WITHIN_S)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def entered(self) -> bool:
        return self.inside.wait(_ENTERS_WITHIN_S)

    def waits(self) -> bool:
        return not self.inside.wait(_STILL_WAITING_S)

    def leave(self) -> None:
        self._leave.set()
        self._thread.join(_ENTERS_WITHIN_S)
        assert not self._thread.is_alive()


@pytest.mark.parametrize(("first", "second"), [(dblock.PYTHON, dblock.DUCKDB),
                                               (dblock.DUCKDB, dblock.PYTHON)])
def test_one_side_waits_for_the_other(first: int, second: int) -> None:
    held = _Holder(first)
    assert held.entered()
    other = _Holder(second)
    assert other.waits()
    held.leave()
    assert other.entered()
    other.leave()


@pytest.mark.parametrize("side", [dblock.PYTHON, dblock.DUCKDB])
def test_a_side_is_shared(side: int) -> None:
    one, two = _Holder(side), _Holder(side)
    assert one.entered() and two.entered()
    one.leave()
    two.leave()


def test_a_waiting_side_is_not_overtaken() -> None:
    order: list[str] = []
    held = _Holder(dblock.DUCKDB, order, "first")
    assert held.entered()
    waiting = _Holder(dblock.PYTHON, order, "python")
    assert waiting.waits()
    late = _Holder(dblock.DUCKDB, order, "late")
    assert late.waits()
    held.leave()
    assert waiting.entered()
    assert late.waits()
    # The turn changed hands: the newcomers of the side inside now wait too.
    behind = _Holder(dblock.PYTHON, order, "behind")
    assert behind.waits()
    waiting.leave()
    assert late.entered()
    assert behind.waits()
    late.leave()
    assert behind.entered()
    behind.leave()
    assert order == ["first", "python", "late", "behind"]


def test_every_waiter_is_counted() -> None:
    held = _Holder(dblock.DUCKDB)
    assert held.entered()
    waiters = [_Holder(dblock.PYTHON), _Holder(dblock.PYTHON)]
    assert all(waiter.waits() for waiter in waiters)
    held.leave()
    for waiter in waiters:
        assert waiter.entered()
        waiter.leave()
    # A count left wrong by two waiters would keep the next pair from running together.
    one, two = _Holder(dblock.DUCKDB), _Holder(dblock.DUCKDB)
    assert one.entered() and two.entered()
    one.leave()
    two.leave()


def test_a_thread_enters_its_own_side_again_and_not_the_other() -> None:
    with dblock.using(dblock.DUCKDB):
        waiting = _Holder(dblock.PYTHON)
        assert waiting.waits()
        with dblock.using(dblock.DUCKDB):  # past the waiter: it would wait for itself
            pass
        assert waiting.waits()
        with pytest.raises(RuntimeError, match="^one thread cannot read listings.db with both SQLite libraries$"):
            dblock.acquire(dblock.PYTHON)
    assert waiting.entered()
    waiting.leave()


def test_a_hold_can_be_given_back_by_another_thread() -> None:
    mine = dblock.acquire(dblock.DUCKDB)
    threading.Thread(target=dblock.release, args=(dblock.DUCKDB, mine)).start()
    other = _Holder(dblock.PYTHON)
    assert other.entered()
    other.leave()


# The project's own store and map on one file, as the MCP server and the worker
# run them, plus the site's read-only reads while another process writes. Without
# `dblock` this dies of SIGBUS or leaves « database disk image is malformed »
# within seconds.
_BOTH_LIBRARIES = """
import faulthandler, subprocess, sys, threading
faulthandler.enable()
from arpent import duck, store
from arpent.schemas import Listing, Money

def ads(tag, n):
    return [(Listing(site="leboncoin", id=f"{tag}-{n}-{k}", url="u", title="Maison " * 20,
                     price=Money(amount=1000 + n)), {"kind": "for_sale"}) for k in range(20)]

def write(tag):
    for n in range(150):
        store.upsert_listings(ads(tag, n))

if sys.argv[1] == "writer":  # the other process: Python's library alone
    write("other")
    sys.exit()

import duckdb, pytest
duckdb.connect(sys.argv[2]).close()
from tests import h3_shim
h3_shim.install(pytest.MonkeyPatch())
for n in range(100):
    store.upsert_listings(ads("seed", n))
other = subprocess.Popen([sys.executable, "-c", sys.argv[3], "writer"])
failed = []

def repeat(step):
    try:
        step()
    except BaseException as e:
        failed.append(repr(e))

def the_map():
    for _ in range(150):
        duck.query("SELECT count(*), max(title) FROM lbc.listings")

def the_site():
    for _ in range(300):
        with store.reading() as conn:
            conn.execute("SELECT count(*) FROM listings").fetchone()

threads = [threading.Thread(target=repeat, args=(step,))
           for step in (lambda: write("here"), the_map, the_site)]
for t in threads:
    t.start()
for t in threads:
    t.join()
assert other.wait(timeout=60) == 0, "the other writer failed"
assert not failed, failed[:3]
"""


def test_the_store_and_the_map_share_listings_db_without_harm(tmp_path: Path) -> None:
    db = tmp_path / "listings.db"
    env = os.environ | {"ARPENT_CACHE_DB": str(db), "DVF_DB_PATH": str(tmp_path / "dvf.duckdb")}
    # A fixed script, run by this interpreter.
    ran = subprocess.run(  # nosec B603
        [sys.executable, "-c", _BOTH_LIBRARIES, "main", str(tmp_path / "dvf.duckdb"),
         _BOTH_LIBRARIES],
        cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True, timeout=150)
    assert ran.returncode == 0, ran.stderr[-3000:]
    check = sqlite3.connect(db)
    try:
        assert [r[0] for r in check.execute("PRAGMA integrity_check")] == ["ok"]
        # 100 batches of 20 to start, then 150 from each of the two writers.
        assert check.execute("SELECT count(*) FROM listings").fetchone()[0] == 400 * 20
    finally:
        check.close()
