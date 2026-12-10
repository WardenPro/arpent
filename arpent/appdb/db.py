"""Engine, sessions and migrations of the app database."""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .. import paths

MIGRATIONS = Path(__file__).parent / "migrations"

_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def database_url() -> str:
    default = paths.data_home() / "app.db"
    return os.getenv("ARPENT_APP_DB_URL") or f"sqlite:///{default}"


def _sqlite_pragmas(dbapi_conn: object, _record: object) -> None:
    cur = dbapi_conn.cursor()  # type: ignore[attr-defined]
    # Off by default in SQLite: without it ON DELETE CASCADE does nothing and
    # deleting a user would leave their favourites behind.
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.close()


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def upgrade(url: str | None = None, revision: str = "head") -> None:
    command.upgrade(alembic_config(url or database_url()), revision)


def engine(url: str | None = None) -> Engine:
    """The engine for `url`, created — and migrated to head — on first use.

    Migrating here rather than in a startup hook means every entry point (the
    API, the CLI, a test client that never runs the lifespan) sees the same
    schema, and a fresh install needs no separate « migrate » step.
    """
    url = url or database_url()
    with _lock:
        if url not in _engines:
            if url.startswith("sqlite:///"):
                Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
            upgrade(url)
            eng = create_engine(url, pool_pre_ping=True)
            if eng.dialect.name == "sqlite":
                event.listen(eng, "connect", _sqlite_pragmas)
            _engines[url] = eng
        return _engines[url]


def session() -> Session:
    return sessionmaker(engine(), expire_on_commit=False)()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed by the handler."""
    db = session()
    try:
        yield db
    finally:
        db.close()


def dispose_all() -> None:
    """Tests: forget every engine (each test gets its own database file)."""
    with _lock:
        for eng in _engines.values():
            eng.dispose()
        _engines.clear()
