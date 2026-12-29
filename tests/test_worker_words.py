"""The worker indexes the words of the ads no write of the store indexed."""
from __future__ import annotations

import logging
import sqlite3

from arpent import store
from arpent.worker import __main__ as worker_main

from .test_wordindex import _found, _old_file


def test_the_worker_indexes_what_no_write_of_the_store_did(monkeypatch, tmp_path, caplog):
    path = tmp_path / "listings.db"
    monkeypatch.setattr(store, "_DEFAULT_PATH", path)
    _old_file(path, [("a", "Vue mer", None), ("b", "Jardin", None)])
    with caplog.at_level(logging.INFO, logger="arpent.worker"):
        assert worker_main.index_tick() == 2
        assert worker_main.index_tick() == 0
    assert _found(path, '"jardin"') == (["b"], [])
    assert [r.getMessage() for r in caplog.records] == ["words: 2 ad(s) indexed"]


def test_the_worker_indexes_before_the_alerts_and_survives_a_failure(monkeypatch):
    order = []

    def locked():
        order.append("words")
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(worker_main, "index_tick", locked)
    monkeypatch.setattr(worker_main, "tick", lambda: order.append("alerts"))
    worker_main.main(["--once"])
    assert order == ["words", "alerts"]
